"""The interactive prompt: slash commands, history, and the turn loop.

`parse_input` is a pure function so it can be tested without a terminal. `Repl` takes the line
reader as an argument, so tests can feed it lines; the real program uses prompt_toolkit.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from prompt_toolkit.input import Input
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.output import Output
from rich.console import Console

from occ.agent.loop import Agent
from occ.tools.base import Scope

HELP_TEXT: str = """Commands:
  /help     show this list
  /clear    forget the conversation and start again
  /think    turn thinking on or off
  /permissions          list what is allowed beyond each prompt
  /permissions clear    forget the session and project allowances (asks first)
  /exit     quit (also Ctrl+D, or type exit)

Type a request and press Enter. Press Esc then Enter to add a new line."""


def parse_input(line: str) -> tuple[str | None, str]:
    """Split one input line into (command, argument).

    A slash command gives its name without the slash, and whatever follows it:
    '/think' -> ('think', ''). Anything else is a message: (None, text).
    """
    stripped = line.strip()
    if stripped.startswith("/"):
        name, _, rest = stripped[1:].partition(" ")
        return name.strip().lower(), rest.strip()
    return None, stripped


class Repl:
    """Runs the prompt loop. One Agent holds the conversation across turns."""

    def __init__(
        self,
        agent: Agent,
        console: Console,
        read_line: Callable[[], str],
        banner: str,
    ) -> None:
        """`read_line` returns the next input line (raises EOFError at the end, KeyboardInterrupt
        on Ctrl+C); it is a prompt_toolkit session in the real program and a list in tests."""
        self._agent = agent
        self._console = console
        self._read_line = read_line
        self._banner = banner

    def run(self) -> int:
        """Show the banner and loop until the user exits. Returns the exit code (0)."""
        self._console.print(self._banner, style="dim", markup=False, highlight=False)
        while True:
            try:
                line = self._read_line()
            except KeyboardInterrupt:
                continue  # Ctrl+C at the prompt clears the line; the REPL stays
            except EOFError:
                break  # Ctrl+D
            if not self.handle_line(line):
                break
        return 0

    def handle_line(self, line: str) -> bool:
        """Handle one input line. Returns False when the REPL should stop."""
        command, argument = parse_input(line)
        if command is None and argument == "exit":
            return False
        if command is None:
            if argument:
                self._turn(argument)
            return True
        return self._command(command, argument)

    def _permissions(self, argument: str) -> None:
        """/permissions lists the allowances. /permissions clear asks, then forgets them all."""
        manager = self._agent.permissions
        if argument == "clear":
            self._console.print(
                "Clear all session and project permissions? [y/n]", markup=False, highlight=False
            )
            try:
                answer = self._read_line().strip().lower()
            except (EOFError, KeyboardInterrupt):
                answer = "n"
            if answer in ("y", "yes"):
                manager.clear()
                self._console.print("permissions cleared.", style="dim")
            else:
                self._console.print("nothing was cleared.", style="dim")
            return
        allowed = manager.allowed_keys()
        if not allowed:
            self._console.print(
                "no permissions are saved or allowed for this session.", style="dim"
            )
            return
        for key, scope in allowed.items():
            label = "saved in this project" if scope is Scope.PROJECT else "this session"
            self._console.print(f"  {key}  ({label})", markup=False, highlight=False)

    def _command(self, name: str, argument: str = "") -> bool:
        if name == "exit":
            return False
        if name == "help":
            self._console.print(HELP_TEXT, markup=False, highlight=False)
        elif name == "clear":
            self._agent.reset()
            self._console.print("conversation cleared.", style="dim")
        elif name == "think":
            self._agent.thinking = not self._agent.thinking
            state = "on" if self._agent.thinking else "off"
            self._console.print(f"thinking is now {state}.", style="dim")
        elif name == "permissions":
            self._permissions(argument)
        else:
            self._console.print(
                f"unknown command /{name}. Type /help for the list of commands.",
                style="yellow",
                markup=False,
                highlight=False,
            )
        return True

    def _turn(self, text: str) -> None:
        """One agent turn. The agent reports through the renderer and never raises."""
        self._agent.run_turn(text)


def make_prompt_session(
    history_file: Path,
    *,
    input: Input | None = None,
    output: Output | None = None,
) -> PromptSession[str]:
    """The prompt_toolkit session: history in ~/.occ/history.txt, Esc then Enter for a newline.

    `input` and `output` default to the real console; tests pass a pipe instead.
    """
    history_file.parent.mkdir(parents=True, exist_ok=True)
    bindings = KeyBindings()

    @bindings.add("escape", "enter")
    def _newline(event: object) -> None:
        event.current_buffer.insert_text("\n")  # type: ignore[attr-defined]

    return PromptSession(
        history=FileHistory(str(history_file)),
        key_bindings=bindings,
        input=input,
        output=output,
    )
