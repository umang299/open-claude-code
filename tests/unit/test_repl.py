"""Slash-command parsing and the REPL's command handling (no terminal needed)."""

from __future__ import annotations

import pytest
from rich.console import Console

from occ.agent.loop import Agent
from occ.ui.repl import Repl, parse_input
from tests.conftest import FakeLLM, turn


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("/think", ("think", "")),
        ("/clear", ("clear", "")),
        ("  /HELP  ", ("help", "")),
        ("/exit", ("exit", "")),
        ("/nonsense now", ("nonsense", "now")),
        ("What is 2+2?", (None, "What is 2+2?")),
        ("", (None, "")),
    ],
)
def test_parse_input_splits_slash_commands_from_messages(
    line: str, expected: tuple[str | None, str]
) -> None:
    assert parse_input(line) == expected


def make_repl(
    make_agent: object, lines: list[str], fake_llm: FakeLLM | None = None
) -> tuple[Repl, Agent, Console]:
    """A REPL over a fake agent. `lines` are the inputs it will read, in order."""
    agent = make_agent()  # type: ignore[operator]
    console = Console(record=True, width=120, file=_NullFile())
    feed = iter(lines)

    def read_line() -> str:
        try:
            return next(feed)
        except StopIteration:
            raise EOFError from None

    repl = Repl(agent=agent, console=console, read_line=read_line, banner="occ test")
    return repl, agent, console


class _NullFile:
    def write(self, text: str) -> int:
        return len(text)

    def flush(self) -> None:
        return None

    def isatty(self) -> bool:
        return False


def test_think_toggles_thinking_and_says_the_new_state(
    make_agent: object, fake_llm: FakeLLM
) -> None:
    repl, agent, console = make_repl(make_agent, ["/think", "/think"])
    before = agent.thinking

    repl.run()

    assert agent.thinking is before  # toggled twice: back to the start
    text = console.export_text(clear=False)
    assert "thinking is now off." in text
    assert "thinking is now on." in text


def test_unknown_slash_command_gets_a_hint_and_is_not_sent_to_the_model(
    make_agent: object, fake_llm: FakeLLM
) -> None:
    repl, agent, console = make_repl(make_agent, ["/nonsense"])

    repl.run()

    assert "unknown command /nonsense" in console.export_text(clear=False)
    assert fake_llm.requests == []


def test_clear_resets_the_conversation(make_agent: object, fake_llm: FakeLLM) -> None:
    fake_llm.script(turn(content="hello back"))
    repl, agent, _ = make_repl(make_agent, ["hello", "/clear"])

    repl.run()

    assert [m["role"] for m in agent.history] == ["system"]


def test_exit_stops_the_loop_before_later_lines(make_agent: object, fake_llm: FakeLLM) -> None:
    repl, _, _ = make_repl(make_agent, ["/exit", "hello that should not run"])

    repl.run()

    assert fake_llm.requests == []


def test_plain_word_exit_also_quits(make_agent: object, fake_llm: FakeLLM) -> None:
    repl, _, _ = make_repl(make_agent, ["exit", "hello"])

    repl.run()

    assert fake_llm.requests == []


def test_a_message_runs_a_turn_and_keeps_the_context_for_the_next(
    make_agent: object, fake_llm: FakeLLM
) -> None:
    fake_llm.script(turn(content="2 files."), turn(content="the first one."))
    repl, agent, _ = make_repl(make_agent, ["how many?", "which one?"])

    repl.run()

    second_request = fake_llm.requests[1]["messages"]
    assert [m["content"] for m in second_request if m["role"] == "user"] == [
        "how many?",
        "which one?",
    ]


def test_ctrl_c_at_the_prompt_clears_the_line_and_the_repl_continues(
    make_agent: object, fake_llm: FakeLLM
) -> None:
    fake_llm.script(turn(content="still here"))
    agent = make_agent()  # type: ignore[operator]
    console = Console(record=True, width=120, file=_NullFile())
    responses: list[object] = [KeyboardInterrupt(), "hello", EOFError()]

    def read_line() -> str:
        item = responses.pop(0)
        if isinstance(item, BaseException):
            raise item
        assert isinstance(item, str)
        return item

    Repl(agent=agent, console=console, read_line=read_line, banner="b").run()

    assert len(fake_llm.requests) == 1  # the interrupted line was not sent
