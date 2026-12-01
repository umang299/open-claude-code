"""The agent loop (plan section 6.4 and T7). Each scenario ends with check_history."""

from __future__ import annotations

import copy
from collections.abc import Callable

from occ.agent.events import Event, Notice, TurnFinished
from occ.agent.loop import (
    DENIED_TEXT,
    INTERRUPTED_TEXT,
    NOT_RUN_TEXT,
    Agent,
    check_history,
)
from occ.llm.client import LLMError
from occ.permissions import Choice
from tests.conftest import (
    CrashingTool,
    EchoTool,
    FakeLLM,
    GatedTool,
    InterruptTool,
    call,
    turn,
)

Factory = Callable[..., Agent]


def roles(agent: Agent) -> list[str]:
    return [m["role"] for m in agent.history]


def tool_messages(agent: Agent) -> list[dict[str, object]]:
    return [m for m in agent.history if m["role"] == "tool"]


def finished(events: list[Event]) -> TurnFinished:
    last = [e for e in events if isinstance(e, TurnFinished)]
    assert last, "no TurnFinished event"
    return last[-1]


def test_plain_answer_without_tools_is_system_user_assistant_and_answered(
    make_agent: Factory, fake_llm: FakeLLM, events: list[Event]
) -> None:
    fake_llm.script(turn(content="Paris."))
    agent = make_agent()

    outcome = agent.run_turn("What is the capital of France?")

    assert roles(agent) == ["system", "user", "assistant"]
    assert outcome.stop_reason == "answered"
    assert outcome.final_text == "Paris."
    assert finished(events).stop_reason == "answered"
    check_history(agent.history)


def test_one_tool_call_then_answer(
    make_agent: Factory, fake_llm: FakeLLM, events: list[Event]
) -> None:
    fake_llm.script(
        turn(content="Let me check.", tool_calls=[call("echo", {"text": "hi"}, id="c1")]),
        turn(content="It printed hi."),
    )
    agent = make_agent()

    outcome = agent.run_turn("say hi")

    assert outcome.final_text == "It printed hi."
    assert roles(agent) == ["system", "user", "assistant", "tool", "assistant"]
    assert agent.history[3]["tool_call_id"] == agent.history[2]["tool_calls"][0]["id"]
    assert agent.history[3]["content"] == "echoed: hi"
    check_history(agent.history)


def test_two_tool_calls_in_one_reply_give_two_tool_messages_in_order(
    make_agent: Factory, fake_llm: FakeLLM
) -> None:
    fake_llm.script(
        turn(
            tool_calls=[
                call("echo", {"text": "first"}, id="c1"),
                call("echo", {"text": "second"}, id="c2"),
            ]
        ),
        turn(content="both done"),
    )
    agent = make_agent()

    agent.run_turn("two things")

    answers = tool_messages(agent)
    assert [m["tool_call_id"] for m in answers] == ["c1", "c2"]
    assert [m["content"] for m in answers] == ["echoed: first", "echoed: second"]
    check_history(agent.history)


def test_unknown_tool_name_gives_an_error_and_the_loop_continues(
    make_agent: Factory, fake_llm: FakeLLM
) -> None:
    fake_llm.script(
        turn(tool_calls=[call("nope", {}, id="c1")]),
        turn(content="That tool does not exist."),
    )
    agent = make_agent()

    outcome = agent.run_turn("do it")

    assert tool_messages(agent)[0]["content"] == (
        'ERROR: unknown tool "nope". Available tools: echo'
    )
    assert outcome.final_text == "That tool does not exist."
    check_history(agent.history)


def test_invalid_json_arguments_give_an_error_result(
    make_agent: Factory, fake_llm: FakeLLM
) -> None:
    fake_llm.script(
        turn(tool_calls=[call("echo", raw='{"text": ', id="c1")]),
        turn(content="I could not parse that."),
    )
    agent = make_agent()

    agent.run_turn("go")

    assert str(tool_messages(agent)[0]["content"]).startswith(
        "ERROR: arguments were not valid JSON: "
    )
    check_history(agent.history)


def test_missing_required_argument_gives_a_pydantic_error_result(
    make_agent: Factory, fake_llm: FakeLLM
) -> None:
    fake_llm.script(
        turn(tool_calls=[call("echo", {}, id="c1")]),
        turn(content="I need the text."),
    )
    agent = make_agent()

    agent.run_turn("go")

    assert tool_messages(agent)[0]["content"] == "ERROR: invalid arguments: text: Field required"
    check_history(agent.history)


def test_permission_denied_gives_the_denial_text_and_the_next_turn_answers(
    make_agent: Factory, fake_llm: FakeLLM
) -> None:
    fake_llm.script(
        turn(tool_calls=[call("gated", {"text": "x"}, id="c1")]),
        turn(content="I could not run it."),
    )
    agent = make_agent(tools=[GatedTool()], yolo=False, ask=lambda _request: Choice.DENY)

    outcome = agent.run_turn("run gated")

    assert tool_messages(agent)[0]["content"] == DENIED_TEXT
    assert outcome.stop_reason == "answered"
    check_history(agent.history)


def test_step_limit_stops_the_turn(make_agent: Factory, fake_llm: FakeLLM) -> None:
    fake_llm.script(
        turn(tool_calls=[call("echo", {"text": "1"})]),
        turn(tool_calls=[call("echo", {"text": "2"})]),
        turn(tool_calls=[call("echo", {"text": "3"})]),
    )
    agent = make_agent(max_steps=3)

    outcome = agent.run_turn("keep going")

    assert outcome.stop_reason == "step_limit"
    assert len(fake_llm.requests) == 3
    check_history(agent.history)


def test_the_same_call_three_times_in_a_row_stops_with_repeated_call(
    make_agent: Factory, fake_llm: FakeLLM
) -> None:
    same = {"text": "again"}
    fake_llm.script(*(turn(tool_calls=[call("echo", same)]) for _ in range(3)))
    agent = make_agent()

    outcome = agent.run_turn("loop")

    assert outcome.stop_reason == "repeated_call"
    assert len(fake_llm.requests) == 3
    check_history(agent.history)


def test_ctrl_c_inside_a_tool_answers_the_rest_as_not_run(
    make_agent: Factory, fake_llm: FakeLLM, events: list[Event]
) -> None:
    fake_llm.script(
        turn(
            tool_calls=[
                call("interrupt", {"text": "a"}, id="c1"),
                call("echo", {"text": "b"}, id="c2"),
            ]
        ),
    )
    agent = make_agent(tools=[InterruptTool(), EchoTool()])

    outcome = agent.run_turn("interrupt me")

    assert outcome.stop_reason == "interrupted"
    answers = tool_messages(agent)
    assert answers[0]["content"] == INTERRUPTED_TEXT
    assert answers[1]["content"] == NOT_RUN_TEXT
    assert finished(events).stop_reason == "interrupted"
    check_history(agent.history)


def test_llm_error_on_step_two_gives_error_notice_and_valid_history(
    make_agent: Factory, fake_llm: FakeLLM, events: list[Event]
) -> None:
    fake_llm.script(
        turn(tool_calls=[call("echo", {"text": "a"})]),
        LLMError("the request exceeds the context size"),
    )
    agent = make_agent()

    outcome = agent.run_turn("too long")

    assert outcome.stop_reason == "error"
    notices = [e for e in events if isinstance(e, Notice)]
    assert notices[-1].level == "error"
    assert notices[-1].message == "the request exceeds the context size"
    check_history(agent.history)


def test_reasoning_is_kept_on_tool_call_messages_and_not_on_the_final_answer(
    make_agent: Factory, fake_llm: FakeLLM
) -> None:
    fake_llm.script(
        turn(reasoning="I should echo this.", tool_calls=[call("echo", {"text": "x"})]),
        turn(reasoning="The answer is clear.", content="Done."),
    )
    agent = make_agent()

    agent.run_turn("echo x")

    assert agent.history[2]["reasoning_content"] == "I should echo this."
    assert "reasoning_content" not in agent.history[-1]
    check_history(agent.history)


def test_history_is_append_only_across_turns_and_the_model_sees_the_earlier_turn(
    make_agent: Factory, fake_llm: FakeLLM
) -> None:
    fake_llm.script(turn(content="first answer"), turn(content="second answer"))
    agent = make_agent()
    agent.run_turn("one")

    snapshot = copy.deepcopy(agent.history)
    agent.run_turn("two")

    assert agent.history[: len(snapshot)] == snapshot
    assert fake_llm.requests[1]["messages"][: len(snapshot)] == snapshot
    check_history(agent.history)


def test_event_order_for_a_tool_call_then_an_answer(
    make_agent: Factory, fake_llm: FakeLLM, events: list[Event]
) -> None:
    fake_llm.script(
        turn(content="Let me check.", tool_calls=[call("echo", {"text": "hi"})]),
        turn(content="It said hi."),
    )
    agent = make_agent()

    agent.run_turn("say hi")

    kinds = [type(e).__name__ for e in events]
    assert kinds == [
        "StepStarted",
        "TextDelta",
        "ToolCallStarted",
        "ToolCallFinished",
        "StepStarted",
        "TextDelta",
        "TurnFinished",
    ]
    check_history(agent.history)


def test_reset_returns_the_history_to_the_system_message_only(
    make_agent: Factory, fake_llm: FakeLLM
) -> None:
    fake_llm.script(turn(content="hello back"))
    agent = make_agent()
    agent.run_turn("hello")

    agent.reset()

    assert roles(agent) == ["system"]
    check_history(agent.history)


def test_no_terminal_denial_emits_the_yolo_notice(
    make_agent: Factory, fake_llm: FakeLLM, events: list[Event]
) -> None:
    fake_llm.script(
        turn(tool_calls=[call("gated", {"text": "x"}, id="c1")]),
        turn(content="I could not run it."),
    )
    agent = make_agent(tools=[GatedTool()], yolo=False, ask=None)

    agent.run_turn("run gated")

    assert tool_messages(agent)[0]["content"] == DENIED_TEXT
    assert any(isinstance(e, Notice) and "--yolo" in e.message for e in events)
    check_history(agent.history)


def test_a_tool_crash_becomes_an_error_result_not_an_exception(
    make_agent: Factory, fake_llm: FakeLLM
) -> None:
    fake_llm.script(
        turn(tool_calls=[call("crash", {"text": "x"}, id="c1")]),
        turn(content="The tool broke."),
    )
    agent = make_agent(tools=[CrashingTool()])

    outcome = agent.run_turn("crash it")

    assert tool_messages(agent)[0]["content"] == "ERROR: tool failed: disk on fire"
    assert outcome.stop_reason == "answered"
    check_history(agent.history)
