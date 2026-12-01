"""The consecutive-failure guard (T0.4): errors in a row stop the turn; denials do not count."""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel

from occ.agent.events import Event, Notice, TurnFinished
from occ.agent.loop import DENIED_TEXT, NOT_RUN_TEXT, Agent, check_history
from occ.config import OccConfig
from occ.permissions import Choice, PermissionManager
from occ.tools.base import Tool, ToolContext, ToolResult
from occ.tools.registry import ToolRegistry
from tests.conftest import EchoTool, FakeLLM, GatedTool, call, turn


class FailArgs(BaseModel):
    text: str


class FailTool(Tool):
    """Always returns an ERROR result, like a call with a wrong path would."""

    name: ClassVar[str] = "fail"
    description: ClassVar[str] = "Always fails."
    Args: ClassVar[type[BaseModel]] = FailArgs

    def needs_permission(self, args: BaseModel, ctx: ToolContext) -> bool:
        return False

    def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        return ToolResult(f"ERROR: nope {args.text}", True)


def make(
    fake: FakeLLM,
    events: list[Event],
    tmp_path: Path,
    tools: list[Tool],
    ask: object = None,
    yolo: bool = True,
) -> Agent:
    permissions = PermissionManager(ask=ask, yolo=yolo)  # type: ignore[arg-type]
    return Agent(fake, ToolRegistry(tools), permissions, OccConfig(), events.append, tmp_path)


def fail_turn(text: str, id_: str) -> object:
    return turn(tool_calls=[call("fail", {"text": text}, id=id_)])


def finished(events: list[Event]) -> TurnFinished:
    return [e for e in events if isinstance(e, TurnFinished)][-1]


def test_four_errors_in_a_row_stop_the_turn_with_the_notice(
    tmp_path: Path, fake_llm: FakeLLM, events: list[Event]
) -> None:
    fake_llm.script(*[fail_turn(str(i), f"c{i}") for i in range(4)], turn(content="never"))
    agent = make(fake_llm, events, tmp_path, [FailTool()])

    outcome = agent.run_turn("go")

    assert outcome.stop_reason == "too_many_failures"
    assert finished(events).stop_reason == "too_many_failures"
    notices = [e.message for e in events if isinstance(e, Notice)]
    assert (
        "Stopped after 4 failed tool calls in a row. "
        "Try rephrasing, or give more specific instructions." in notices
    )
    assert len(fake_llm.requests) == 4  # the fifth reply was never asked for
    check_history(agent.history)


def test_three_errors_then_success_then_three_errors_do_not_stop(
    tmp_path: Path, fake_llm: FakeLLM, events: list[Event]
) -> None:
    fake_llm.script(
        *[fail_turn(str(i), f"a{i}") for i in range(3)],
        turn(tool_calls=[call("echo", {"text": "ok"}, id="ok")]),
        *[fail_turn(str(i), f"b{i}") for i in range(3)],
        turn(content="final answer"),
    )
    agent = make(fake_llm, events, tmp_path, [FailTool(), EchoTool()])

    outcome = agent.run_turn("go")

    assert outcome.stop_reason == "answered"
    check_history(agent.history)


def test_denials_do_not_count_as_failures(
    tmp_path: Path, fake_llm: FakeLLM, events: list[Event]
) -> None:
    fake_llm.script(
        *[turn(tool_calls=[call("gated", {"text": str(i)}, id=f"d{i}")]) for i in range(5)],
        turn(content="I will ask instead."),
    )
    agent = make(fake_llm, events, tmp_path, [GatedTool()], ask=lambda r: Choice.DENY, yolo=False)

    outcome = agent.run_turn("go")

    assert outcome.stop_reason == "answered"
    denials = [m for m in agent.history if m["role"] == "tool" and m["content"] == DENIED_TEXT]
    assert len(denials) == 5
    check_history(agent.history)


def test_a_batch_that_hits_the_limit_answers_the_rest_as_not_run(
    tmp_path: Path, fake_llm: FakeLLM, events: list[Event]
) -> None:
    calls = [call("fail", {"text": str(i)}, id=f"x{i}") for i in range(6)]
    fake_llm.script(turn(tool_calls=calls))
    agent = make(fake_llm, events, tmp_path, [FailTool()])

    outcome = agent.run_turn("go")

    assert outcome.stop_reason == "too_many_failures"
    answers = [m["content"] for m in agent.history if m["role"] == "tool"]
    assert len(answers) == 6
    assert answers[4:] == [NOT_RUN_TEXT, NOT_RUN_TEXT]
    check_history(agent.history)


def test_the_counter_restarts_on_each_new_turn(
    tmp_path: Path, fake_llm: FakeLLM, events: list[Event]
) -> None:
    fake_llm.script(
        *[fail_turn(str(i), f"t1-{i}") for i in range(3)],
        turn(content="first turn ends"),
        *[fail_turn(str(i), f"t2-{i}") for i in range(3)],
        turn(content="second turn ends"),
    )
    agent = make(fake_llm, events, tmp_path, [FailTool()])

    assert agent.run_turn("one").stop_reason == "answered"
    assert agent.run_turn("two").stop_reason == "answered"
    check_history(agent.history)
