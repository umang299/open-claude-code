"""Phase 2 close-out: local-address warnings (C2), the Git Bash fallback (C3), the permission
prompt asking again (C4), and the Smart App Control explanation (C1.5)."""

from __future__ import annotations

import io
from datetime import date
from pathlib import Path

import pytest
from rich.console import Console

from occ.__main__ import main
from occ.agent.prompts import SHELL_LINE, build_system_prompt
from occ.appcontrol import explain_import_error
from occ.config import OccConfig, ShellConfig
from occ.permissions import (
    LOCAL_ADDRESS_WARNING,
    Choice,
    PermissionManager,
    PermissionRequest,
    find_warning,
)
from occ.tools.base import Scope, ToolContext
from occ.tools.registry import ToolRegistry, default_tools
from occ.tools.shell import (
    RunCommandArgs,
    RunCommandTool,
    _child_env,
    fall_back_if_bash_missing,
)
from occ.ui.render import ask_permission

# --- C2: local and private addresses --------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "curl -s http://127.0.0.1:8080/health",
        "curl http://localhost:8080/v1/models",
        "wget http://0.0.0.0/",
        "curl http://[::1]:8080/",
        "ping ::1",
        "curl http://169.254.169.254/latest/meta-data/",
        "ssh user@10.0.0.5",
        "curl 192.168.1.1",
        "curl http://172.16.0.1/",
        "curl http://172.31.255.1/",
        "Invoke-WebRequest HTTP://LOCALHOST/",
        "curl 127.1.2.3.",
    ],
)
def test_local_addresses_are_flagged(command: str) -> None:
    assert LOCAL_ADDRESS_WARNING in (find_warning(command) or ""), command


@pytest.mark.parametrize(
    "command",
    [
        "curl https://example.com",
        "curl http://172.15.0.1/",
        "curl http://172.32.0.1/",
        "curl http://8.8.8.8/",
        "echo 110.1.2.3",
        "echo version 10.0.26200.1",
        "Get-ChildItem",
    ],
)
def test_public_addresses_and_ordinary_commands_are_not_flagged(command: str) -> None:
    assert find_warning(command) is None, command


def test_both_warnings_are_given_when_both_apply() -> None:
    warning = find_warning("rm -rf x; curl localhost")
    assert warning is not None
    assert "risky pattern" in warning and LOCAL_ADDRESS_WARNING in warning


def test_a_local_address_past_the_200_character_summary_is_still_caught(tmp_path: Path) -> None:
    command = "echo " + "x" * 300 + "; curl http://127.0.0.1:8080/health"
    tool = RunCommandTool("bash")
    args = RunCommandArgs(command=command)
    assert "127.0.0.1" not in tool.describe_call(args)
    requests: list[PermissionRequest] = []

    def ask(request: PermissionRequest) -> Choice:
        requests.append(request)
        return Choice.DENY

    ctx = ToolContext(cwd=tmp_path, config=OccConfig())
    PermissionManager(ask=ask, yolo=False).check(tool, args, ctx)

    assert requests[0].warning is not None and LOCAL_ADDRESS_WARNING in requests[0].warning
    assert requests[0].scopes == frozenset()  # never remembered


def test_a_simple_command_to_a_local_address_cannot_be_remembered(tmp_path: Path) -> None:
    ctx = ToolContext(cwd=tmp_path, config=OccConfig())
    args = RunCommandArgs(command="curl http://localhost:8080")
    assert RunCommandTool("bash").remember_scopes(args, ctx) == frozenset()


def test_the_prompt_says_not_to_work_around_a_refusal() -> None:
    text = build_system_prompt(Path("C:/w"), date(2026, 1, 2), ["run_command"])
    assert "do not try to do the same thing another way" in text


def test_the_shell_never_gets_the_server_api_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("OCC_API_KEY", "secret-value")
    monkeypatch.setenv("OTHER_VAR", "kept")
    env = _child_env(ToolContext(cwd=tmp_path, config=OccConfig()))
    assert "secret-value" not in env.values()
    assert "kept" in env.values()


# --- C3: Git Bash missing -------------------------------------------------------------------


def test_a_missing_bash_falls_back_to_powershell_with_a_notice(tmp_path: Path) -> None:
    missing = str(tmp_path / "nope" / "bash.exe")
    shell = ShellConfig(kind="bash", bash_executable=missing)

    notice = fall_back_if_bash_missing(shell)

    assert shell.kind == "powershell"
    assert notice is not None
    assert notice.startswith(f"Git Bash not found at {missing}; using PowerShell.")
    assert 'set shell.kind = "powershell" in .occ/config.toml' in notice
    registry = ToolRegistry(default_tools(shell.kind))
    run = registry.get("run_command")
    assert isinstance(run, RunCommandTool) and run.kind == "powershell"
    prompt = build_system_prompt(
        tmp_path, date(2026, 1, 2), registry.names(), shell_kind=shell.kind
    )
    assert SHELL_LINE["powershell"] in prompt


def test_an_existing_bash_is_kept(tmp_path: Path) -> None:
    fake = tmp_path / "bash.exe"
    fake.write_bytes(b"")
    shell = ShellConfig(kind="bash", bash_executable=str(fake))
    assert fall_back_if_bash_missing(shell) is None
    assert shell.kind == "bash"


def test_powershell_config_never_falls_back(tmp_path: Path) -> None:
    shell = ShellConfig(kind="powershell", bash_executable=str(tmp_path / "none"))
    assert fall_back_if_bash_missing(shell) is None


# --- C4: unknown answers at the permission prompt -------------------------------------------


def answer_with(*answers: str | type[BaseException], scopes: frozenset[Scope]) -> tuple:
    queue = list(answers)

    def read(_prompt: str) -> str:
        item = queue.pop(0)
        if isinstance(item, str):
            return item
        raise item

    console = Console(record=True, width=100, file=io.StringIO())
    request = PermissionRequest(
        tool_name="run_command",
        summary="ls",
        key="run_command:ls",
        warning=None,
        scopes=scopes,
    )
    return ask_permission(console, request, read), console.export_text()


def test_an_unknown_answer_asks_again_then_y_allows_once() -> None:
    choice, text = answer_with("a", "y", scopes=frozenset({Scope.SESSION, Scope.PROJECT}))
    assert choice is Choice.ONCE
    assert "Please answer y, s, p or n" in text


def test_the_reminder_lists_only_the_offered_options() -> None:
    choice, text = answer_with("x", "s", "n", scopes=frozenset())
    assert choice is Choice.DENY
    assert "Please answer y or n" in text
    assert text.count("Please answer") == 2  # 's' is not offered, so it asks again


@pytest.mark.parametrize("stop", [EOFError, KeyboardInterrupt])
def test_closed_input_and_ctrl_c_deny(stop: type[BaseException]) -> None:
    choice, _ = answer_with(stop, scopes=frozenset({Scope.SESSION}))
    assert choice is Choice.DENY


# --- C1.5: Smart App Control ----------------------------------------------------------------

BLOCKED = ImportError(
    "DLL load failed while importing x: An Application Control policy has blocked"
)


def test_a_blocked_import_is_explained_and_others_are_not() -> None:
    advice = explain_import_error(BLOCKED)
    assert advice is not None and "python -m occ" in advice and "Smart App Control" in advice
    assert explain_import_error(ImportError("no module named x")) is None
    assert explain_import_error(ValueError("Application Control policy")) is None


def test_main_prints_the_explanation_instead_of_a_traceback(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import occ.cli

    def blocked_app() -> None:
        raise BLOCKED

    monkeypatch.setattr(occ.cli, "app", blocked_app)
    with pytest.raises(SystemExit) as stop:
        main()
    assert stop.value.code == 1
    assert "Smart App Control" in capsys.readouterr().err
