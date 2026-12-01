"""run_command against real PowerShell. Skipped on anything other than Windows."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest

from occ.config import OccConfig
from occ.tools.base import ToolContext
from occ.tools.shell import RunCommandArgs, RunCommandTool

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(sys.platform != "win32", reason="run_command is Windows-only"),
]


def run(command: str, cwd: Path, timeout_s: int | None = None) -> tuple[str, bool, ToolContext]:
    """Run one command through the tool. Returns (output, is_error, context)."""
    ctx = ToolContext(cwd=cwd, config=OccConfig())
    result = RunCommandTool().run(RunCommandArgs(command=command, timeout_s=timeout_s), ctx)
    return result.output, result.is_error, ctx


def exit_code_of(output: str) -> str:
    """The value after 'exit_code: ' in the tool's header."""
    first_line = output.splitlines()[0]
    assert first_line.startswith("exit_code: ")
    return first_line.removeprefix("exit_code: ")


def body_of(output: str) -> str:
    """Everything after the '---' separator line."""
    return output.split("\n---\n", 1)[1]


def python_command(code: str) -> str:
    """A PowerShell call to this interpreter, so tests do not depend on PATH."""
    return f"& '{sys.executable}' -c \"{code}\""


def test_write_output_returns_text_and_exit_zero(tmp_path: Path) -> None:
    output, is_error, _ = run("Write-Output hello", tmp_path)

    assert exit_code_of(output) == "0"
    assert body_of(output).strip() == "hello"
    assert is_error is False


def test_python_exit_code_three_is_reported_as_error(tmp_path: Path) -> None:
    output, is_error, _ = run(python_command("import sys; sys.exit(3)"), tmp_path)

    assert exit_code_of(output) == "3"
    assert is_error is True


def test_missing_path_gives_nonzero_exit_and_error_text(tmp_path: Path) -> None:
    output, is_error, _ = run(r"Get-Item C:\does-not-exist-occ-test", tmp_path)

    assert exit_code_of(output) != "0"
    assert is_error is True
    assert "Cannot find path" in body_of(output)


def test_working_directory_persists_between_calls(tmp_path: Path) -> None:
    child = tmp_path / "child"
    child.mkdir()
    _, _, ctx = run("Set-Location ..", child)

    assert ctx.cwd == tmp_path  # the cwd was read back from the wrapper

    output, _, _ = run("(Get-Location).Path", ctx.cwd)
    assert body_of(output).strip() == str(tmp_path)


def test_quotes_inside_a_command_come_back_exactly(tmp_path: Path) -> None:
    output, _, _ = run("Write-Output 'a \"b\" c'", tmp_path)

    assert body_of(output).strip() == 'a "b" c'


def test_two_line_command_comes_back_exactly(tmp_path: Path) -> None:
    output, _, _ = run("Write-Output 'first'\nWrite-Output 'second'", tmp_path)

    assert body_of(output).splitlines() == ["first", "second"]


def test_utf8_text_comes_back_intact(tmp_path: Path) -> None:
    output, _, _ = run('Write-Output "héllo ✓"', tmp_path)

    assert "héllo ✓" in body_of(output)


def test_timeout_stops_the_command_and_returns_marker(tmp_path: Path) -> None:
    started = time.monotonic()

    output, is_error, _ = run("Start-Sleep 30", tmp_path, timeout_s=1)

    assert time.monotonic() - started < 6
    assert is_error is True
    assert "[stopped after 1 s timeout]" in output


def test_timeout_kills_the_whole_process_tree(tmp_path: Path) -> None:
    code = "import os,time; print(os.getpid(), flush=True); time.sleep(30)"

    started = time.monotonic()
    output, _, _ = run(python_command(code), tmp_path, timeout_s=1)

    assert time.monotonic() - started < 6
    child_pid = body_of(output).split()[0]
    listing = subprocess.run(
        ["tasklist", "/FI", f"PID eq {child_pid}"],
        capture_output=True,
        text=True,
        check=False,
    ).stdout
    assert child_pid not in listing, "the python child survived the timeout"


def test_read_host_returns_quickly_instead_of_hanging(tmp_path: Path) -> None:
    started = time.monotonic()

    output, _, _ = run('Read-Host "name"', tmp_path, timeout_s=30)

    assert time.monotonic() - started < 20
    assert "[stopped after" not in output


def test_long_output_is_truncated_with_marker(tmp_path: Path) -> None:
    output, _, _ = run("Write-Output ('x' * 50000)", tmp_path)

    assert "characters omitted" in output
    assert len(output) < 5000


def test_permission_key_is_first_word_lowercased() -> None:
    tool = RunCommandTool()

    key = tool.permission_key(
        RunCommandArgs(command="Get-ChildItem -Recurse"),
        ToolContext(cwd=Path.cwd(), config=OccConfig()),
    )

    assert key == "run_command:get-childitem"


def test_permission_key_skips_leading_parenthesis() -> None:
    tool = RunCommandTool()

    key = tool.permission_key(
        RunCommandArgs(command="(Get-Item x).Name"), ToolContext(cwd=Path.cwd(), config=OccConfig())
    )

    assert key == "run_command:get-item"


def _process_exists(pid: int) -> bool:
    """True if Windows still lists a process with this id."""
    listing = subprocess.run(
        ["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, check=False
    ).stdout
    return str(pid) in listing


def test_ctrl_c_during_a_running_command_interrupts_within_seconds(tmp_path: Path) -> None:
    """Phase 1 demo D5: Ctrl+C was only seen when the command ended. Now it is seen in about 0.1 s.

    A real Start-Sleep runs through the tool. A timer interrupts the main thread after 1 s, as
    Ctrl+C would. The interrupt must arrive within 3 s, and the PowerShell process must be gone.
    """
    import _thread
    import threading

    pid_file = tmp_path / "pid.txt"
    ctx = ToolContext(cwd=tmp_path, config=OccConfig())
    command = f"$PID | Out-File -Encoding ascii '{pid_file}'; Start-Sleep 10"
    timer = threading.Timer(1.0, _thread.interrupt_main)
    timer.start()
    started = time.monotonic()
    try:
        with pytest.raises(KeyboardInterrupt):
            RunCommandTool().run(RunCommandArgs(command=command), ctx)
    finally:
        timer.cancel()

    assert time.monotonic() - started < 3.0
    pid = int(pid_file.read_text(encoding="ascii").strip())
    assert not _process_exists(pid)
