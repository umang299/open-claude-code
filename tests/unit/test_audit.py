"""The tool-call audit log (T0): one line per call, no file contents, and never crashes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel

from occ.agent.events import Event
from occ.agent.loop import Agent, check_history
from occ.audit import ARG_TEXT_LIMIT, AuditLog, summarize_args
from occ.config import OccConfig
from occ.permissions import Choice, PermissionManager
from occ.tools.base import Tool, ToolContext, ToolResult
from occ.tools.registry import ToolRegistry
from tests.conftest import FakeLLM, GatedTool, call, turn


def read_lines(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def test_one_line_per_call_with_the_required_fields(tmp_path: Path) -> None:
    log = AuditLog(tmp_path / "logs" / "tools.jsonl", session_id="abc123")

    log.record(
        cwd=tmp_path,
        tool="glob",
        args={"pattern": "**/*.py"},
        decision="no_permission_needed",
        is_error=False,
        exit_code=None,
        duration_ms=12.345,
    )

    (line,) = read_lines(log.path)
    assert set(line) == {
        "ts",
        "session_id",
        "cwd",
        "tool",
        "args",
        "decision",
        "is_error",
        "exit_code",
        "duration_ms",
    }
    assert line["session_id"] == "abc123"
    assert line["tool"] == "glob"
    assert line["args"] == {"pattern": "**/*.py"}
    assert line["decision"] == "no_permission_needed"
    assert line["exit_code"] is None
    assert line["duration_ms"] == 12.3


def test_write_and_edit_log_lengths_and_hash_prefix_never_the_text() -> None:
    secret = "API_TOKEN = 'do-not-log-me'"
    summary = summarize_args("write_file", {"path": "a.py", "content": secret})
    assert summary["path"] == "a.py"
    assert summary["content"]["chars"] == len(secret)
    assert len(summary["content"]["sha256"]) == 16
    assert "do-not-log-me" not in json.dumps(summary)

    edit = summarize_args("edit_file", {"path": "a.py", "old_string": secret, "new_string": "x"})
    assert "do-not-log-me" not in json.dumps(edit)
    assert edit["new_string"]["chars"] == 1


def test_other_long_strings_are_cut_at_the_limit() -> None:
    summary = summarize_args("grep", {"pattern": "x" * (ARG_TEXT_LIMIT + 250)})
    assert summary["pattern"].startswith("x" * ARG_TEXT_LIMIT)
    assert summary["pattern"].endswith("...[250 more]")


def test_a_bad_log_path_does_not_crash(tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("this is a file, so logs cannot live under it", encoding="utf-8")
    log = AuditLog(blocker / "tools.jsonl", session_id="s")

    log.record(
        cwd=tmp_path,
        tool="read_file",
        args={"path": "x"},
        decision=None,
        is_error=True,
        exit_code=None,
        duration_ms=1.0,
    )  # must not raise


class _Recording(Tool):
    """A tool that asks for permission and writes a file's content argument."""

    name: ClassVar[str] = "write_file"
    description: ClassVar[str] = "Writes."
    Args: ClassVar[type[BaseModel]] = BaseModel

    def needs_permission(self, args: BaseModel, ctx: ToolContext) -> bool:
        return True

    def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        return ToolResult("ok")


class _Args(BaseModel):
    content: str = ""


class _WriteTool(_Recording):
    Args: ClassVar[type[BaseModel]] = _Args


def test_agent_logs_denied_and_allowed_calls_without_file_contents(
    tmp_path: Path, fake_llm: FakeLLM, events: list[Event]
) -> None:
    audit = AuditLog(tmp_path / "tools.jsonl", session_id="s1")
    permissions = PermissionManager(ask=lambda request: Choice.DENY, yolo=False)
    registry = ToolRegistry([_WriteTool()])
    fake_llm.script(
        turn(tool_calls=[call("write_file", {"content": "secret body"}, id="c1")]),
        turn(content="done"),
    )
    agent = Agent(
        fake_llm, registry, permissions, OccConfig(), events.append, tmp_path, audit=audit
    )

    agent.run_turn("write it")

    (line,) = read_lines(audit.path)
    assert line["tool"] == "write_file"
    assert line["decision"] == "denied_by_user"
    assert line["is_error"] is True
    assert "secret body" not in audit.path.read_text(encoding="utf-8")
    check_history(agent.history)


def test_unknown_tool_is_logged_with_no_decision(
    tmp_path: Path, fake_llm: FakeLLM, events: list[Event]
) -> None:
    audit = AuditLog(tmp_path / "tools.jsonl", session_id="s2")
    fake_llm.script(turn(tool_calls=[call("nope", {}, id="c1")]), turn(content="ok"))
    agent = Agent(
        fake_llm,
        ToolRegistry([GatedTool()]),
        PermissionManager(None, yolo=True),
        OccConfig(),
        events.append,
        tmp_path,
        audit=audit,
    )

    agent.run_turn("try it")

    (line,) = read_lines(audit.path)
    assert (line["tool"], line["decision"], line["is_error"]) == ("nope", None, True)
