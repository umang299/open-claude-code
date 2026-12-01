"""Turns agent events into terminal output (Rich), and runs the permission prompt.

The renderer takes two consoles. In headless mode the answer text goes to `out` (stdout) and
everything else goes to `err` (stderr), so `occ -p "..." > answer.txt` captures only the answer.
In the REPL both are the same console.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable

from rich.console import Console
from rich.status import Status
from rich.syntax import Syntax

from occ.agent.events import (
    Event,
    Notice,
    ReasoningDelta,
    StepStarted,
    TextDelta,
    ToolCallFinished,
    ToolCallStarted,
    TurnFinished,
)
from occ.permissions import Choice, PermissionRequest
from occ.tools.base import Scope

PREVIEW_LINES: int = 5  # output lines shown after a tool call
EDIT_DIFF_PREVIEW_LINES: int = 15
LIST_PREVIEW_LINES: int = 5
CONTEXT_WARNING_SHARE: float = 0.8  # warn once the prompt is this full


class Renderer:
    """Handles one event at a time. Keeps the thinking spinner and the 'mid-line' state."""

    def __init__(self, out: Console, err: Console, n_ctx: int) -> None:
        """`out` gets the answer text, `err` everything else (the same console in the REPL).
        `n_ctx` is the server's context size, for the token-usage line."""
        self._out = out
        self._err = err
        self._n_ctx = n_ctx
        self._status: Status | None = None
        self._thinking_started: float | None = None
        self._text_ends_with_newline = True

    def handle(self, event: Event) -> None:
        """Show one event. Unknown events are ignored, so the agent can add more later."""
        if isinstance(event, TextDelta):
            self._stop_spinner()
            self._out.print(event.text, end="", markup=False, highlight=False, soft_wrap=True)
            if event.text:
                self._text_ends_with_newline = event.text.endswith("\n")
        elif isinstance(event, ReasoningDelta):
            self._show_spinner()
        elif isinstance(event, StepStarted):
            return
        elif isinstance(event, ToolCallStarted):
            self._stop_spinner()
            self._end_text_line()
            self._err.print(f"[cyan]▶ {event.name}[/cyan]  {_escape(event.summary)}")
        elif isinstance(event, ToolCallFinished):
            self._render_finished(event)
        elif isinstance(event, Notice):
            self._stop_spinner()
            self._render_notice(event)
        elif isinstance(event, TurnFinished):
            self._stop_spinner()
            self._end_text_line()
            self._render_usage(event)

    def _show_spinner(self) -> None:
        if self._status is None:
            self._thinking_started = time.monotonic()
            self._status = Status("thinking…", console=self._err, spinner="dots")
            self._status.start()
        elif self._thinking_started is not None and self._status is not None:
            elapsed = time.monotonic() - self._thinking_started
            self._status.update(f"thinking… {elapsed:.1f}s")

    def _stop_spinner(self) -> None:
        if self._status is not None:
            self._status.stop()
            self._status = None
            self._thinking_started = None

    def _end_text_line(self) -> None:
        if not self._text_ends_with_newline:
            self._out.print()
            self._text_ends_with_newline = True

    def _render_finished(self, event: ToolCallFinished) -> None:
        mark = "[red]✗[/red]" if event.is_error else "[green]✓[/green]"
        self._err.print(f"  {mark}")
        for line in finished_lines(event.name, event.output, is_error=event.is_error):
            self._err.print(f"    [dim]{_escape(line)}[/dim]", highlight=False)

    def _render_notice(self, event: Notice) -> None:
        style = {"info": "dim", "warning": "yellow", "error": "red"}[event.level]
        self._err.print(f"[{style}]{_escape(event.message)}[/{style}]")

    def _render_usage(self, event: TurnFinished) -> None:
        if event.usage is None:
            return
        total = event.usage.prompt_tokens + event.usage.completion_tokens
        self._err.print(f"[dim]tokens: {total:,} / {self._n_ctx:,}[/dim]")
        if total > CONTEXT_WARNING_SHARE * self._n_ctx:
            self._err.print(
                "[yellow]The conversation is over 80% of the context. "
                "Use /clear to start fresh.[/yellow]"
            )


def ask_permission(
    console: Console,
    request: PermissionRequest,
    read: Callable[[str], str],
) -> Choice:
    """Show the permission prompt and return the user's choice.

    `read` is the input function (console.input or input). An answer that is not one of the
    offered options asks again: it never allows and never denies. Only closed input (end of file)
    and Ctrl+C deny.
    """
    console.print(f"  Allow? {_escape(request.summary)}", highlight=False)
    if request.warning:
        console.print(f"  [red]warning: {_escape(request.warning)}[/red]")
    if request.note:
        console.print(f"  note: {_escape(request.note)}", highlight=False)
    if request.preview:
        console.print(Syntax(request.preview, "diff", word_wrap=True, background_color="default"))
    # Only the 'always' options the tool offers (request.scopes) are shown and accepted.
    options = ["[y] once"]
    if Scope.SESSION in request.scopes:
        options.append("[s] this session")
    if Scope.PROJECT in request.scopes:
        options.append("[p] always in this project")
    options.append("[n] no")
    # markup off: '[y]' and '[n]' must show as typed, not as Rich style tags.
    console.print("  " + "  ".join(options), markup=False, highlight=False)
    answers: dict[str, Choice] = {"y": Choice.ONCE, "yes": Choice.ONCE}
    letters = ["y"]
    if Scope.SESSION in request.scopes:
        answers.update({"s": Choice.SESSION, "session": Choice.SESSION})
        letters.append("s")
    if Scope.PROJECT in request.scopes:
        answers.update({"p": Choice.PROJECT, "project": Choice.PROJECT})
        letters.append("p")
    answers.update({"n": Choice.DENY, "no": Choice.DENY})
    letters.append("n")
    again = f"Please answer {', '.join(letters[:-1])} or {letters[-1]}"
    while True:
        try:
            answer = read("  > ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            return Choice.DENY  # closed input or Ctrl+C never allows a call
        if answer in answers:
            return answers[answer]
        console.print(f"  {again}", markup=False, highlight=False)


def _escape(text: str) -> str:
    """Stop Rich from reading model or command text as markup."""
    return text.replace("[", r"\[")


_HEADER_RANGE_RE = re.compile(r"lines (\d+)-(\d+) of (\d+)")
_NUMBERED_RE = re.compile(r"^\d+\. (.*)$")
_TITLE_RE = re.compile(r"^Title: (.*)$", re.MULTILINE)
_MORE_RE = re.compile(r"^\(\d+ more")
_BODY_SEPARATOR: str = "\n---\n"


def finished_lines(name: str, output: str, *, is_error: bool = False) -> list[str]:
    """The short summary shown under a finished tool call (T7). Pure: easy to snapshot-test.

    Errors and unknown tools show the first lines of the output. Each known tool shows what the
    user needs: read_file the line count, edit_file the diff (at most 15 lines), glob and grep the
    count and the first 5 lines, web_search the titles, web_fetch the title and size.
    """
    lines = output.splitlines()
    if is_error or name not in _SUMMARISERS:
        return _first_lines(lines, PREVIEW_LINES)
    return _SUMMARISERS[name](output, lines)


def _first_lines(lines: list[str], limit: int) -> list[str]:
    shown = lines[:limit]
    more = len(lines) - limit
    return [*shown, f"({more} more lines)"] if more > 0 else shown


def _read_summary(output: str, lines: list[str]) -> list[str]:
    match = _HEADER_RANGE_RE.search(lines[0]) if lines else None
    if match is None:
        return _first_lines(lines, PREVIEW_LINES)
    first, last = int(match.group(1)), int(match.group(2))
    count = last - first + 1 if first > 0 else 0
    return [f"read {count} lines"]


def _edit_summary(output: str, lines: list[str]) -> list[str]:
    if not lines:
        return []
    body = lines[1:]  # the first line is "edited <path>: N replacement(s)"
    return [lines[0], *_first_lines(body, EDIT_DIFF_PREVIEW_LINES)]


def _list_summary(output: str, lines: list[str]) -> list[str]:
    if output == "no matches":
        return ["no matches"]
    results = [line for line in lines if not _MORE_RE.match(line)]
    extra = [line for line in lines if _MORE_RE.match(line)]
    return [f"{len(results)} results", *_first_lines(results, LIST_PREVIEW_LINES), *extra]


def _search_summary(output: str, lines: list[str]) -> list[str]:
    titles = [match.group(1) for line in lines if (match := _NUMBERED_RE.match(line))]
    if not titles:
        return _first_lines(lines, PREVIEW_LINES)
    return [f"{len(titles)} results:", *(f"  {title}" for title in titles)]


def _fetch_summary(output: str, lines: list[str]) -> list[str]:
    title = _TITLE_RE.search(output)
    position = output.find(_BODY_SEPARATOR)
    body = output[position + len(_BODY_SEPARATOR) :] if position >= 0 else output
    name = title.group(1).strip() if title else "(no title)"
    return [f"{name} · {len(body):,} characters"]


_SUMMARISERS = {
    "read_file": _read_summary,
    "edit_file": _edit_summary,
    "glob": _list_summary,
    "grep": _list_summary,
    "web_search": _search_summary,
    "web_fetch": _fetch_summary,
}
