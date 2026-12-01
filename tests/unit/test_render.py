"""The renderer turns events into the expected terminal text."""

from __future__ import annotations

import io

from rich.console import Console

from occ.agent.events import (
    Notice,
    ReasoningDelta,
    TextDelta,
    ToolCallFinished,
    ToolCallStarted,
    TurnFinished,
)
from occ.llm.types import Usage
from occ.tools.base import Scope
from occ.ui.render import Renderer


def make_renderer(n_ctx: int = 16384) -> tuple[Renderer, Console, Console]:
    out = Console(record=True, width=120, file=io.StringIO())
    err = Console(record=True, width=120, file=io.StringIO())
    return Renderer(out=out, err=err, n_ctx=n_ctx), out, err


def test_answer_text_goes_to_out_and_activity_goes_to_err() -> None:
    renderer, out, err = make_renderer()

    renderer.handle(ToolCallStarted("c1", "run_command", "Get-ChildItem"))
    renderer.handle(ToolCallFinished("c1", "run_command", "exit_code: 0\n---\nfile.py", False))
    renderer.handle(TextDelta("There is one file."))
    renderer.handle(TurnFinished("There is one file.", "answered", None))

    assert "There is one file." in out.export_text(clear=False)
    assert "▶ run_command" in err.export_text(clear=False)
    assert "Get-ChildItem" in err.export_text(clear=False)
    assert "Get-ChildItem" not in out.export_text(clear=False)


def test_successful_tool_call_shows_a_check_and_the_first_lines_only() -> None:
    renderer, _, err = make_renderer()
    output = "\n".join(f"line {i}" for i in range(1, 9))  # 8 lines

    renderer.handle(ToolCallFinished("c1", "run_command", output, False))

    text = err.export_text(clear=False)
    assert "✓" in text
    assert "line 5" in text
    assert "line 6" not in text
    assert "(3 more lines)" in text


def test_failed_tool_call_shows_a_cross() -> None:
    renderer, _, err = make_renderer()

    renderer.handle(ToolCallFinished("c1", "run_command", "exit_code: 1", True))

    assert "✗" in err.export_text(clear=False)


def test_notices_show_their_text() -> None:
    renderer, _, err = make_renderer()

    renderer.handle(Notice("careful", "warning"))
    renderer.handle(Notice("something broke", "error"))

    text = err.export_text(clear=False)
    assert "careful" in text
    assert "something broke" in text


def test_token_line_shows_prompt_plus_completion_over_n_ctx() -> None:
    renderer, _, err = make_renderer(n_ctx=16384)

    renderer.handle(TurnFinished("x", "answered", Usage(prompt_tokens=1200, completion_tokens=212)))

    assert "tokens: 1,412 / 16,384" in err.export_text(clear=False)
    assert "/clear" not in err.export_text(clear=False)


def test_context_warning_appears_above_eighty_percent() -> None:
    renderer, _, err = make_renderer(n_ctx=16384)

    renderer.handle(
        TurnFinished("x", "answered", Usage(prompt_tokens=14000, completion_tokens=500))
    )

    assert "/clear" in err.export_text(clear=False)


def test_thinking_does_not_print_the_reasoning_text() -> None:
    renderer, out, err = make_renderer()

    renderer.handle(ReasoningDelta("secret reasoning words"))
    renderer.handle(TextDelta("final"))

    assert "secret reasoning words" not in out.export_text(clear=False)
    assert "secret reasoning words" not in err.export_text(clear=False)
    assert "final" in out.export_text(clear=False)


def test_square_brackets_in_model_text_are_not_read_as_markup() -> None:
    renderer, _, err = make_renderer()

    renderer.handle(ToolCallStarted("c1", "run_command", "Write-Output '[bold]'"))

    assert "[bold]" in err.export_text(clear=False)


def test_permission_options_keep_their_brackets(tmp_path: object) -> None:
    """'[y] once' must print with the brackets, not be eaten as Rich markup."""
    from occ.permissions import PermissionRequest
    from occ.ui.render import ask_permission

    console = Console(record=True, width=120, file=io.StringIO())
    request = PermissionRequest(
        tool_name="run_command",
        summary="Get-Date",
        key="run_command:get-date",
        warning=None,
        scopes=frozenset({Scope.SESSION, Scope.PROJECT}),
    )
    ask_permission(console, request, lambda _prompt: "n")

    text = console.export_text(clear=False)
    assert "[y] once" in text
    assert "[n] no" in text
    assert "[s] this session" in text
    assert "[p] always in this project" in text
