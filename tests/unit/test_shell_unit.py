"""run_command without starting processes: the wrapper, permission keys, the start-up check,
the schema the model sees, and how the shell is started."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from occ.config import OccConfig, ShellConfig
from occ.tools.base import ToolContext
from occ.tools.cmdparse import is_forbidden
from occ.tools.registry import ToolRegistry, default_tools
from occ.tools.shell import (
    BASH_WRAPPER,
    CWD_MARKER,
    RunCommandArgs,
    RunCommandTool,
    _finish_output,
    is_simple_command,
    shell_problem,
    wrap_bash,
)

TOOL = RunCommandTool()


def ctx(tmp_path: Path) -> ToolContext:
    return ToolContext(cwd=tmp_path, config=OccConfig(), project_root=tmp_path)


def test_the_wrapper_reports_the_exit_code_and_the_physical_directory() -> None:
    script = wrap_bash("echo hi")
    assert script.startswith("echo hi\n")
    assert "__occ_ec=$?" in script
    assert f"printf '\\n{CWD_MARKER}%s\\n' \"$(pwd -P)\"" in script
    assert "pwd -W" not in script
    assert script.rstrip().endswith("exit $__occ_ec")
    assert BASH_WRAPPER.count("{command}") == 1


def test_the_cwd_marker_is_removed_from_the_output() -> None:
    text, cwd = _finish_output(b"hello\n\n__OCC_CWD__=/tmp/x\n")
    assert (text, cwd) == ("hello", Path("/tmp/x"))
    text, cwd = _finish_output(b"no marker\n")
    assert (text, cwd) == ("no marker", None)


@pytest.mark.parametrize(
    ("command", "key"),
    [
        ("git status", "run_command:git"),
        ("ls -la", "run_command:ls"),
        ("./build.sh --fast", "run_command:./build.sh"),
        ("Make all", "run_command:Make"),  # Linux commands are case-sensitive
        ("  python3 x.py", "run_command:python3"),
    ],
)
def test_the_permission_key_is_the_first_word_as_written(
    command: str, key: str, tmp_path: Path
) -> None:
    assert TOOL.permission_key(RunCommandArgs(command=command), ctx(tmp_path)) == key


@pytest.mark.parametrize(
    "command", ["ls -la", "git log --oneline", "./run.sh", "/usr/bin/env-less x", "cat 'a b'"]
)
def test_simple_commands(command: str) -> None:
    assert is_simple_command(command)


@pytest.mark.parametrize(
    "command",
    [
        "ls; rm x",
        "ls | grep x",
        "ls && rm x",
        "echo $(id)",
        "echo `id`",
        "ls > out",
        "ls\nrm x",
        "$CMD x",
        "FOO=1 ls",
        '"ls" x',
        "~/bin/x",
        "",
    ],
)
def test_compound_or_unusual_commands_are_not_simple(command: str) -> None:
    assert not is_simple_command(command)


@pytest.mark.parametrize(
    "name", ["sudo", "/usr/bin/sudo", "env", "xargs", "bash", "sh", "eval", ".", "source"]
)
def test_commands_that_run_other_commands_are_forbidden(name: str) -> None:
    assert is_forbidden(name)


def test_a_forbidden_simple_command_cannot_be_remembered(tmp_path: Path) -> None:
    for command in ("sudo ls", "env ls", "xargs rm"):
        analysis = TOOL.analyse_command(RunCommandArgs(command=command), ctx(tmp_path))
        assert analysis is not None and analysis.keys is None, command
        assert TOOL.remember_scopes(RunCommandArgs(command=command), ctx(tmp_path)) == frozenset()


def test_a_missing_or_unrunnable_bash_is_reported(tmp_path: Path) -> None:
    assert shell_problem(ShellConfig(executable=str(tmp_path / "nope"))) is not None
    plain = tmp_path / "bash"
    plain.write_text("")
    plain.chmod(0o644)
    assert "not executable" in (shell_problem(ShellConfig(executable=str(plain))) or "")
    assert shell_problem(ShellConfig()) is None  # the default bash exists on this machine


def test_powershell_settings_are_gone() -> None:
    from occ.config import ConfigError, load_config

    with pytest.raises(ConfigError):
        load_config(None, None, {"shell": {"kind": "powershell"}})


def test_the_description_and_schema_say_linux_and_bash() -> None:
    schema = TOOL.schema()
    text = str(schema)
    assert "Linux" in TOOL.description and "bash" in TOOL.description
    assert schema["function"]["parameters"]["properties"]["command"]["description"] == (
        "The bash command to run"
    )
    assert "PowerShell" not in text and "Windows" not in text


def test_no_tool_schema_carries_a_docstring_description() -> None:
    """The Args docstring trap: pydantic copies a class docstring into the schema."""
    for schema in ToolRegistry(default_tools()).schemas():
        assert "description" not in schema["function"]["parameters"], schema["function"]["name"]


def test_the_shell_starts_in_its_own_session_without_windows_flags(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, Any] = {}

    class StopHere(Exception):
        pass

    def fake_popen(argv: list[str], **kwargs: Any) -> None:
        seen["argv"] = argv
        seen.update(kwargs)
        raise StopHere

    monkeypatch.setattr(subprocess, "Popen", fake_popen)
    with pytest.raises(StopHere):
        TOOL.run(RunCommandArgs(command="echo hi"), ctx(tmp_path))
    assert seen["start_new_session"] is True
    assert "creationflags" not in seen
    assert seen["stdin"] is subprocess.DEVNULL
    assert seen["argv"][1:3] == ["--noprofile", "--norc"]
