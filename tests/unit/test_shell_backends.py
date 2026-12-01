"""The shell behaviours that must match between PowerShell and Git Bash (T5).

Each test runs the same scenario through both backends. Real processes; Windows only.
"""

from __future__ import annotations

import _thread
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from occ.config import OccConfig
from occ.tools.base import ToolContext
from occ.tools.shell import RunCommandArgs, RunCommandTool
from occ.tools.shell_bash import BASH_WRAPPER, CWD_MARKER, wrap_bash

pytestmark = [
    pytest.mark.slow,
    pytest.mark.skipif(sys.platform != "win32", reason="both shells are Windows-only"),
]
BACKENDS = pytest.mark.parametrize("kind", ["powershell", "bash"])


def run(
    kind: str, command: str, cwd: Path, timeout_s: int | None = None
) -> tuple[str, bool, ToolContext]:
    ctx = ToolContext(cwd=cwd, config=OccConfig())
    result = RunCommandTool(kind).run(RunCommandArgs(command=command, timeout_s=timeout_s), ctx)
    return result.output, result.is_error, ctx


def exit_code_of(output: str) -> str:
    first = output.splitlines()[0]
    assert first.startswith("exit_code: "), output
    return first.removeprefix("exit_code: ")


@BACKENDS
def test_exit_code_is_reported_and_success_is_not_an_error(kind: str, tmp_path: Path) -> None:
    ok_out, ok_err, _ = run(kind, "echo fine", tmp_path)
    assert (exit_code_of(ok_out), ok_err) == ("0", False)
    bad_out, bad_err, _ = run(kind, "exit 3", tmp_path)
    assert (exit_code_of(bad_out), bad_err) == ("3", True)


@BACKENDS
def test_the_working_directory_persists_between_calls(kind: str, tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    _, _, ctx = run(kind, "cd sub", tmp_path)
    assert ctx.cwd == (tmp_path / "sub").resolve()
    output, _, ctx = run(kind, "echo here", ctx.cwd)
    assert "here" in output
    assert "__OCC_CWD__" not in output


@BACKENDS
def test_quotes_and_special_characters_pass_through(kind: str, tmp_path: Path) -> None:
    command = 'echo "double" and \'single\' and a "quoted \\"inner\\" value"'
    output, _, _ = run(kind, command, tmp_path)
    assert "double" in output and "single" in output


@BACKENDS
def test_utf8_output_survives(kind: str, tmp_path: Path) -> None:
    output, _, _ = run(kind, "echo 'héllo ünïcode ✓'", tmp_path)
    assert "héllo ünïcode ✓" in output


@BACKENDS
def test_stdin_is_closed_so_a_read_gets_end_of_input(kind: str, tmp_path: Path) -> None:
    command = "Read-Host 'x'; echo done" if kind == "powershell" else "read x; echo done"
    started = time.monotonic()
    output, _, _ = run(kind, command, tmp_path, timeout_s=20)
    assert time.monotonic() - started < 15
    assert "done" in output or "exit_code" in output


@BACKENDS
def test_a_timeout_stops_the_command_and_says_so(kind: str, tmp_path: Path) -> None:
    command = "Start-Sleep 30" if kind == "powershell" else "sleep 30"
    started = time.monotonic()
    output, is_error, _ = run(kind, command, tmp_path, timeout_s=1)
    assert time.monotonic() - started < 8
    assert is_error
    assert "[stopped after 1 s timeout]" in output


@BACKENDS
def test_long_output_is_truncated_with_a_marker(kind: str, tmp_path: Path) -> None:
    ctx = ToolContext(cwd=tmp_path, config=OccConfig())
    ctx.config.agent.tool_output_max_chars = 300
    command = (
        "1..400 | ForEach-Object { 'line ' + $_ }"
        if kind == "powershell"
        else "for i in $(seq 1 400); do echo line $i; done"
    )
    result = RunCommandTool(kind).run(RunCommandArgs(command=command), ctx)
    assert "characters omitted" in result.output
    assert len(result.output) < 1000


def test_the_bash_wrapper_reports_the_exit_code_and_the_directory() -> None:
    script = wrap_bash("echo hi")
    assert script.startswith("echo hi\n")
    assert "__occ_ec=$?" in script
    assert f"printf '\\n{CWD_MARKER}%s\\n'" in script
    assert "exit $__occ_ec" in script
    assert BASH_WRAPPER.count("{command}") == 1


def test_bash_script_file_is_deleted_after_the_run(tmp_path: Path) -> None:
    before = set(Path(__import__("tempfile").gettempdir()).glob("occ-*.sh"))
    run("bash", "echo cleanup", tmp_path)
    after = set(Path(__import__("tempfile").gettempdir()).glob("occ-*.sh"))
    assert after - before == set()


def test_the_description_names_the_shell(tmp_path: Path) -> None:
    assert "PowerShell" in RunCommandTool("powershell").description
    assert "bash" in RunCommandTool("bash").description


@pytest.mark.skipif(not Path(OccConfig().shell.bash_executable).exists(), reason="no Git Bash")
def test_git_bash_is_installed_where_the_config_says() -> None:
    result = subprocess.run(
        [OccConfig().shell.bash_executable, "--version"], capture_output=True, check=False
    )
    assert result.returncode == 0


def _sleepers(seconds: int) -> str:
    """The command lines of running sleep.exe processes that sleep this long."""
    command = (
        "Get-CimInstance Win32_Process -Filter \"Name='sleep.exe'\" | "
        "ForEach-Object { $_.CommandLine }"
    )
    listing = subprocess.run(
        ["powershell.exe", "-NoProfile", "-Command", command],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return "\n".join(line for line in listing.splitlines() if line.rstrip().endswith(str(seconds)))


def test_a_bash_timeout_leaves_no_process_running(tmp_path: Path) -> None:
    run("bash", "sleep 47", tmp_path, timeout_s=1)
    assert _sleepers(47) == ""


def test_ctrl_c_during_a_bash_command_interrupts_and_kills_it(tmp_path: Path) -> None:
    ctx = ToolContext(cwd=tmp_path, config=OccConfig())
    timer = threading.Timer(1.0, _thread.interrupt_main)
    timer.start()
    started = time.monotonic()
    try:
        with pytest.raises(KeyboardInterrupt):
            RunCommandTool("bash").run(RunCommandArgs(command="sleep 53"), ctx)
    finally:
        timer.cancel()
    assert time.monotonic() - started < 4.0
    assert _sleepers(53) == ""
