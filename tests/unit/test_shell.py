"""run_command against real bash: output, exit codes, the cwd, timeouts, Ctrl+C and the kill.

Every test here starts real processes, so the module is `slow` (run with OCC_SLOW=1). The pure
parts (the wrapper text, permission keys) are in test_shell_unit.py and always run.
"""

from __future__ import annotations

import _thread
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from occ.config import OccConfig
from occ.tools.base import ToolContext
from occ.tools.proctree import ProcessTree, members, terminate_all
from occ.tools.shell import RunCommandArgs, RunCommandTool

pytestmark = pytest.mark.slow


def run(command: str, cwd: Path, timeout_s: int | None = None) -> tuple[str, bool, ToolContext]:
    """Run one command through the tool. Returns (output, is_error, context)."""
    ctx = ToolContext(cwd=cwd, config=OccConfig())
    result = RunCommandTool().run(RunCommandArgs(command=command, timeout_s=timeout_s), ctx)
    return result.output, result.is_error, ctx


def exit_code_of(output: str) -> str:
    first = output.splitlines()[0]
    assert first.startswith("exit_code: "), output
    return first.removeprefix("exit_code: ")


def body_of(output: str) -> str:
    return output.split("\n---\n", 1)[1]


def alive(pid: int) -> bool:
    """True if the process exists and is not a zombie."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except OSError:
        return False
    return stat.rsplit(")", 1)[-1].split()[0] != "Z"


def wait_for_file(path: Path, timeout_s: float = 5.0) -> str:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        if path.exists() and path.read_text().strip():
            return path.read_text()
        time.sleep(0.05)
    raise AssertionError(f"{path} was not written")


# --- output and exit codes ------------------------------------------------------------------


def test_echo_returns_text_and_exit_zero(tmp_path: Path) -> None:
    output, is_error, _ = run("echo hello", tmp_path)
    assert exit_code_of(output) == "0"
    assert body_of(output).strip() == "hello"
    assert is_error is False


def test_a_nonzero_exit_code_is_reported_as_an_error(tmp_path: Path) -> None:
    output, is_error, _ = run(f"'{sys.executable}' -c 'import sys; sys.exit(3)'", tmp_path)
    assert exit_code_of(output) == "3"
    assert is_error is True


def test_exit_in_the_command_is_reported(tmp_path: Path) -> None:
    output, is_error, _ = run("exit 7", tmp_path)
    assert (exit_code_of(output), is_error) == ("7", True)


def test_stderr_is_merged_into_the_output(tmp_path: Path) -> None:
    output, is_error, _ = run("ls /does-not-exist-occ-test", tmp_path)
    assert is_error is True
    assert "No such file or directory" in body_of(output)


def test_quotes_and_newlines_come_back_exactly(tmp_path: Path) -> None:
    output, _, _ = run("echo 'a \"b\" c'\necho second", tmp_path)
    assert body_of(output).splitlines() == ['a "b" c', "second"]


def test_utf8_and_invalid_bytes_survive(tmp_path: Path) -> None:
    output, _, _ = run("echo 'héllo ✓'; printf '\\xff\\n'", tmp_path)
    assert "héllo ✓" in output
    assert "�" in output  # the invalid byte is replaced, not a crash


def test_long_output_is_truncated_with_a_marker(tmp_path: Path) -> None:
    ctx = ToolContext(cwd=tmp_path, config=OccConfig())
    ctx.config.agent.tool_output_max_chars = 300
    command = "for i in $(seq 1 400); do echo line $i; done"
    result = RunCommandTool().run(RunCommandArgs(command=command), ctx)
    assert "characters omitted" in result.output
    assert len(result.output) < 1000


def test_empty_output_says_so(tmp_path: Path) -> None:
    output, _, _ = run("true", tmp_path)
    assert body_of(output) == "(no output)"


# --- the working directory ------------------------------------------------------------------


def test_the_working_directory_persists_between_calls(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    _, _, ctx = run("cd sub", tmp_path)
    assert ctx.cwd == (tmp_path / "sub").resolve()
    output, _, _ = run("pwd", ctx.cwd)
    assert body_of(output).strip() == str(tmp_path / "sub")
    assert "__OCC_CWD__" not in output


def test_the_cwd_is_the_physical_path_after_a_symlink(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    _, _, ctx = run("cd link", tmp_path)
    assert ctx.cwd == (tmp_path / "real").resolve()


def test_a_failed_cd_keeps_the_old_directory(tmp_path: Path) -> None:
    output, is_error, ctx = run("cd no-such-dir", tmp_path)
    assert is_error
    assert ctx.cwd == tmp_path


# --- input, environment, terminal -----------------------------------------------------------


def test_stdin_is_closed_so_a_read_gets_end_of_input(tmp_path: Path) -> None:
    started = time.monotonic()
    output, _, _ = run("read x; echo done", tmp_path, timeout_s=20)
    assert time.monotonic() - started < 5
    assert "done" in output


def test_the_command_has_no_controlling_terminal(tmp_path: Path) -> None:
    # A password prompt through /dev/tty (sudo, ssh) must fail at once, not wait unseen.
    output, _, _ = run("(exec 3</dev/tty) && echo has-tty || echo no-tty", tmp_path, 10)
    assert "no-tty" in output


def test_the_api_key_is_not_in_the_command_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OCC_API_KEY", "secret-value-123")
    monkeypatch.setenv("OTHER_VAR", "kept-value")
    output, _, _ = run("env", tmp_path)
    assert "secret-value-123" not in output
    assert "kept-value" in output


def test_the_temporary_script_is_deleted_and_private(tmp_path: Path) -> None:
    before = set(Path(tempfile.gettempdir()).glob("occ-*.sh"))
    output, _, _ = run('stat -c %a "$0"', tmp_path)
    after = set(Path(tempfile.gettempdir()).glob("occ-*.sh"))
    assert body_of(output).strip() == "600"
    assert after - before == set()


# --- timeouts, Ctrl+C and the process tree --------------------------------------------------


def test_a_timeout_stops_the_command_and_says_so(tmp_path: Path) -> None:
    started = time.monotonic()
    output, is_error, _ = run("sleep 30", tmp_path, timeout_s=1)
    assert time.monotonic() - started < 6
    assert is_error
    assert "[stopped after 1 s timeout]" in output
    assert exit_code_of(output) == "timeout"


def test_a_timeout_kills_background_children_too(tmp_path: Path) -> None:
    pids = tmp_path / "pids"
    command = f"sleep 300 & echo $! > {pids}; sleep 300 & echo $! >> {pids}; wait"
    started = time.monotonic()
    run(command, tmp_path, timeout_s=1)
    assert time.monotonic() - started < 6
    for pid in map(int, pids.read_text().split()):
        assert not alive(pid), f"pid {pid} survived the timeout"


def test_a_timeout_kills_a_child_that_left_the_session(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    command = f"setsid sh -c 'echo $$ > {pid_file}; exec sleep 300' & sleep 300"
    run(command, tmp_path, timeout_s=1)
    pid = int(wait_for_file(pid_file))
    assert not alive(pid), "the setsid child survived the timeout"


def test_a_term_ignoring_child_is_killed_after_the_grace_period(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    code = "import os,signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(300)"
    command = f"'{sys.executable}' -c '{code}' & echo $! > {pid_file}; wait"
    started = time.monotonic()
    run(command, tmp_path, timeout_s=1)
    assert time.monotonic() - started < 8
    assert not alive(int(wait_for_file(pid_file)))


def test_ctrl_c_during_a_command_interrupts_quickly_and_kills_it(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    ctx = ToolContext(cwd=tmp_path, config=OccConfig())
    timer = threading.Timer(1.0, _thread.interrupt_main)
    timer.start()
    started = time.monotonic()
    try:
        with pytest.raises(KeyboardInterrupt):
            command = f"sleep 300 & echo $! > {pid_file}; wait"
            RunCommandTool().run(RunCommandArgs(command=command), ctx)
    finally:
        timer.cancel()
    assert time.monotonic() - started < 5.0
    assert not alive(int(wait_for_file(pid_file)))


def test_a_background_program_survives_when_the_command_ends_normally(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    command = f"nohup sleep 30 >/dev/null 2>&1 & echo $! > {pid_file}"
    output, is_error, _ = run(command, tmp_path)
    assert not is_error, output
    pid = int(wait_for_file(pid_file))
    try:
        assert alive(pid), "a deliberate background program was killed"
    finally:
        os.kill(pid, 9)


def test_terminate_all_kills_a_running_command(tmp_path: Path) -> None:
    """What occ does when it gets SIGTERM or SIGHUP, or exits."""
    import subprocess

    proc = subprocess.Popen(["sleep", "300"], start_new_session=True)
    tree = ProcessTree(proc)
    assert proc.pid in members(proc.pid) or alive(proc.pid)
    terminate_all()
    proc.wait(timeout=5)
    assert not alive(proc.pid)
    tree.close()
