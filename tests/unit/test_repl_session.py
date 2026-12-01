"""The real prompt_toolkit session, fed from a pipe: multi-turn context, /exit, history file."""

from __future__ import annotations

import io
from pathlib import Path

from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from occ.agent.loop import Agent
from occ.ui.repl import Repl, make_prompt_session
from tests.conftest import FakeLLM, turn


def run_session(agent: Agent, keystrokes: str, history_file: Path) -> None:
    """Feed keystrokes into a real PromptSession and run the REPL over them."""
    console = Console(file=io.StringIO(), width=100)
    with create_pipe_input() as pipe:
        pipe.send_text(keystrokes)
        session = make_prompt_session(history_file, input=pipe, output=DummyOutput())
        Repl(
            agent=agent,
            console=console,
            read_line=lambda: session.prompt("> "),
            banner="occ test",
        ).run()


def test_real_prompt_session_keeps_context_between_turns(
    make_agent: object, fake_llm: FakeLLM, tmp_path: Path
) -> None:
    fake_llm.script(turn(content="There are 9 files."), turn(content="The largest is big.py."))
    agent = make_agent()  # type: ignore[operator]

    run_session(agent, "how many files?\nwhich one is largest?\n/exit\n", tmp_path / "h.txt")

    assert len(fake_llm.requests) == 2
    second_user_messages = [
        m["content"] for m in fake_llm.requests[1]["messages"] if m["role"] == "user"
    ]
    assert second_user_messages == ["how many files?", "which one is largest?"]


def test_real_prompt_session_stops_at_exit_and_does_not_send_later_lines(
    make_agent: object, fake_llm: FakeLLM, tmp_path: Path
) -> None:
    agent = make_agent()  # type: ignore[operator]

    run_session(agent, "/exit\nsent after exit\n", tmp_path / "h.txt")

    assert fake_llm.requests == []


def test_make_prompt_session_creates_the_history_folder(tmp_path: Path) -> None:
    history = tmp_path / "sub" / "history.txt"
    with create_pipe_input() as pipe:
        make_prompt_session(history, input=pipe, output=DummyOutput())

    assert history.parent.is_dir()
