"""Saved rules, compound commands and /permissions (Phase 2, T6).

The command parser is checked with real PowerShell on Windows, and with bashlex everywhere. The
manager tests use the bash backend, so they do not depend on the platform.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from rich.console import Console

from occ.config import OccConfig
from occ.permissions import (
    Choice,
    PermissionManager,
    PermissionRequest,
    PermissionStore,
    is_saveable,
)
from occ.tools.base import ToolContext
from occ.tools.cmdparse import command_names
from occ.tools.files import WriteFileArgs, WriteFileTool
from occ.tools.shell import RunCommandArgs, RunCommandTool
from occ.ui.repl import Repl

WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="PowerShell parser: Windows")


def real_powershell(test: object) -> object:
    """Windows only, and slow: each call starts PowerShell."""
    return pytest.mark.slow(WINDOWS_ONLY(test))


class Recorder:
    """A fake prompt: returns scripted answers and records each request."""

    def __init__(self, *answers: Choice) -> None:
        self._answers = list(answers)
        self.requests: list[PermissionRequest] = []

    def __call__(self, request: PermissionRequest) -> Choice:
        self.requests.append(request)
        return self._answers.pop(0)


@pytest.fixture
def ctx(tmp_path: Path) -> ToolContext:
    return ToolContext(cwd=tmp_path, config=OccConfig(), project_root=tmp_path)


def bash_cmd(text: str) -> RunCommandArgs:
    return RunCommandArgs(command=text)


def bash_manager(ask: Recorder, store: PermissionStore | None = None) -> PermissionManager:
    return PermissionManager(ask=ask, yolo=False, store=store)


TOOL = RunCommandTool("bash")


# --- the store ------------------------------------------------------------------------------


def test_store_round_trip(tmp_path: Path) -> None:
    store = PermissionStore(tmp_path / ".occ" / "permissions.json")
    store.add("run_command:git")
    store.add("web_fetch:docs.python.org")

    reloaded = PermissionStore(tmp_path / ".occ" / "permissions.json")
    assert reloaded.load() == {"run_command:git", "web_fetch:docs.python.org"}
    assert (tmp_path / ".occ" / "permissions.json").read_text(encoding="utf-8").startswith("{")


def test_a_failed_write_leaves_the_old_file_whole(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / ".occ" / "permissions.json"
    store = PermissionStore(path)
    store.add("run_command:git")
    before = path.read_bytes()

    def broken_replace(src: object, dst: object) -> None:
        raise OSError("disk full (simulated)")

    monkeypatch.setattr(os, "replace", broken_replace)
    with pytest.raises(OSError):
        store.add("run_command:ls")

    assert path.read_bytes() == before  # the old content is intact
    assert not (path.parent / "permissions.json.tmp").exists()  # no partial file left


def test_a_corrupt_file_is_empty_and_reported_once(tmp_path: Path) -> None:
    path = tmp_path / "permissions.json"
    path.write_text("{ this is not json", encoding="utf-8")
    store = PermissionStore(path)

    assert store.load() == set()
    assert store.problem is not None and str(path) in store.problem


def test_only_run_command_and_web_fetch_keys_are_saveable(tmp_path: Path) -> None:
    assert is_saveable("run_command:git")
    assert is_saveable("web_fetch:example.com")
    assert not is_saveable("files:edit")
    assert not is_saveable("run_command:.occ-thing")  # never a .occ path

    path = tmp_path / "permissions.json"
    path.write_text(
        '{"version": 1, "allow": ["run_command:git", "files:edit", "bogus"]}',
        encoding="utf-8",
    )
    assert PermissionStore(path).load() == {"run_command:git"}
    with pytest.raises(ValueError):
        PermissionStore(path).add("files:edit")


# --- compound commands: the parser ----------------------------------------------------------


@real_powershell
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Get-ChildItem | Select-Object -First 3", ["Get-ChildItem", "Select-Object"]),
        ("$x = Get-Date; $x", ["Get-Date"]),
        ("& $cmd", None),
        ("Get-ChildItem > out.txt", None),
        ("if (", None),
    ],
)
def test_powershell_names_from_the_real_parser(text: str, expected: list[str] | None) -> None:
    assert command_names(text, "powershell") == expected


@real_powershell
def test_powershell_parser_never_runs_the_text(tmp_path: Path) -> None:
    victim = tmp_path / "keep-me.txt"
    victim.write_text("still here", encoding="utf-8")
    text = f"'; Remove-Item '{victim}'; '"

    command_names(text, "powershell")  # parsed only

    assert victim.read_text(encoding="utf-8") == "still here"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("ls -la | grep x; cd /tmp && echo $HOME", ["ls", "grep", "cd", "echo"]),
        ("FOO=1 python x.py", ["python"]),
        ("for i in 1 2; do echo $i; done", ["echo"]),
        ("echo $(whoami)", None),
        ("eval ls", None),
        ("ls > x", None),
        ("echo `date`", None),
        ("bash -c 'rm -rf x'", None),
        ("if then", None),
    ],
)
def test_bash_names_with_bashlex(text: str, expected: list[str] | None) -> None:
    assert command_names(text, "bash") == expected


def test_an_empty_command_cannot_be_analysed() -> None:
    assert command_names("   ", "bash") is None
    assert command_names("   ", "powershell") is None


# --- compound commands: the manager --------------------------------------------------------


def test_a_compound_line_is_allowed_when_every_command_is_allowed(ctx: ToolContext) -> None:
    ask = Recorder(Choice.SESSION, Choice.SESSION)
    manager = bash_manager(ask)
    manager.check(TOOL, bash_cmd("ls"), ctx)  # allows run_command:ls
    manager.check(TOOL, bash_cmd("grep x"), ctx)  # allows run_command:grep

    decision = manager.check(TOOL, bash_cmd("ls -la | grep x"), ctx)

    assert (decision.allowed, decision.reason) == (True, "compound_all_allowed")
    assert len(ask.requests) == 2  # no prompt for the compound line


def test_a_partly_allowed_compound_line_is_asked_and_names_what_is_missing(
    ctx: ToolContext,
) -> None:
    ask = Recorder(Choice.SESSION, Choice.ONCE)  # allow ls for the session, then answer once
    manager = bash_manager(ask)
    manager.check(TOOL, bash_cmd("ls"), ctx)

    decision = manager.check(TOOL, bash_cmd("ls | grep x"), ctx)

    assert (decision.allowed, decision.reason) == (True, "once")
    compound_request = ask.requests[-1]
    assert compound_request.note == "not allowed yet: grep"  # ls is allowed, so not listed
    assert compound_request.scopes == frozenset()  # no 'always' for a compound line


def test_an_unanalysable_line_is_asked_every_time_without_always(ctx: ToolContext) -> None:
    ask = Recorder(Choice.ONCE, Choice.ONCE)
    manager = bash_manager(ask)

    manager.check(TOOL, bash_cmd("echo $(whoami)"), ctx)
    manager.check(TOOL, bash_cmd("echo $(whoami)"), ctx)

    assert len(ask.requests) == 2
    assert all(request.scopes == frozenset() for request in ask.requests)
    assert ask.requests[0].note is not None and "cannot be analysed" in ask.requests[0].note


def test_a_forbidden_name_is_never_remembered(ctx: ToolContext) -> None:
    ask = Recorder(Choice.SESSION, Choice.ONCE)
    manager = bash_manager(ask)

    manager.check(TOOL, bash_cmd("bash -c 'echo hi'"), ctx)
    second = manager.check(TOOL, bash_cmd("bash -c 'echo hi'"), ctx)

    assert second.reason == "once"
    assert len(ask.requests) == 2
    assert ask.requests[0].scopes == frozenset()


def test_a_risky_compound_line_always_asks_with_its_warning(ctx: ToolContext) -> None:
    ask = Recorder(Choice.SESSION, Choice.SESSION, Choice.ONCE)
    manager = bash_manager(ask)
    manager.check(TOOL, bash_cmd("ls"), ctx)
    manager.check(TOOL, bash_cmd("grep x"), ctx)

    decision = manager.check(TOOL, bash_cmd("rm -rf build | grep x"), ctx)

    assert decision.reason == "once"
    assert ask.requests[-1].warning is not None
    assert ask.requests[-1].scopes == frozenset()


def test_a_saved_project_rule_persists_into_a_new_manager(tmp_path: Path, ctx: ToolContext) -> None:
    path = tmp_path / ".occ" / "permissions.json"
    first = bash_manager(Recorder(Choice.PROJECT), PermissionStore(path))
    assert first.check(TOOL, bash_cmd("git status"), ctx).reason == "project"

    ask = Recorder()
    second = bash_manager(ask, PermissionStore(path))
    decision = second.check(TOOL, bash_cmd("git status"), ctx)

    assert (decision.allowed, decision.reason) == (True, "project")
    assert ask.requests == []  # no prompt in the new session


def test_project_choice_on_a_protected_write_saves_nothing(
    tmp_path: Path, ctx: ToolContext
) -> None:
    store_path = tmp_path / ".occ" / "permissions.json"
    manager = bash_manager(Recorder(Choice.PROJECT), PermissionStore(store_path))

    decision = manager.check(
        WriteFileTool(), WriteFileArgs(path=".occ/permissions.json", content="{}"), ctx
    )

    assert decision.reason == "once"  # no 'always' was offered, so PROJECT falls back to once
    assert not store_path.exists()


def test_clear_forgets_session_and_project_keys(tmp_path: Path, ctx: ToolContext) -> None:
    path = tmp_path / ".occ" / "permissions.json"
    manager = bash_manager(Recorder(Choice.PROJECT, Choice.SESSION), PermissionStore(path))
    manager.check(TOOL, bash_cmd("git status"), ctx)
    manager.check(TOOL, bash_cmd("ls"), ctx)
    assert set(manager.allowed_keys()) == {"run_command:git", "run_command:ls"}

    manager.clear()

    assert manager.allowed_keys() == {}
    assert not path.exists()


# --- the /permissions command ---------------------------------------------------------------


def make_repl(manager: PermissionManager, answer: str = "y") -> tuple[Repl, Console]:
    console = Console(record=True, width=120, file=open(os.devnull, "w", encoding="utf-8"))
    repl = Repl(
        agent=SimpleNamespace(permissions=manager),  # type: ignore[arg-type]
        console=console,
        read_line=lambda: answer,
        banner="",
    )
    return repl, console


def test_permissions_lists_session_and_project_allowances(tmp_path: Path, ctx: ToolContext) -> None:
    store_path = tmp_path / ".occ" / "permissions.json"
    manager = bash_manager(Recorder(Choice.PROJECT, Choice.SESSION), PermissionStore(store_path))
    manager.check(TOOL, bash_cmd("git status"), ctx)
    manager.check(TOOL, bash_cmd("ls"), ctx)
    repl, console = make_repl(manager)

    repl.handle_line("/permissions")

    text = console.export_text()
    assert "run_command:git  (saved in this project)" in text
    assert "run_command:ls  (this session)" in text


def test_permissions_clear_needs_a_yes(tmp_path: Path, ctx: ToolContext) -> None:
    manager = bash_manager(Recorder(Choice.SESSION), None)
    manager.check(TOOL, bash_cmd("ls"), ctx)

    repl, console = make_repl(manager, answer="n")
    repl.handle_line("/permissions clear")
    assert "nothing was cleared." in console.export_text()
    assert manager.allowed_keys()

    repl, console = make_repl(manager, answer="y")
    repl.handle_line("/permissions clear")
    assert "permissions cleared." in console.export_text()
    assert manager.allowed_keys() == {}
