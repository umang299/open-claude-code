"""The interactive prompt: slash commands, history, and the turn loop.

`parse_input` is a pure function so it can be tested without a terminal. `Repl` takes the line
reader as an argument, so tests can feed it lines; the real program uses prompt_toolkit.

Attributes:
    HELP_TEXT: What `/help` prints.
    TRUST_QUESTION: The second line of the start-up prompt about a project's skills.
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
from occ.skills.model import BUILTIN_COMMANDS, SkillIssue
from occ.skills.registry import SkillRegistry, shorten
from occ.skills.session import AskTrust, SkillLoader, TrustAnswer
from occ.tools.base import Scope
from occ.tools.skill import slash_command_message

HELP_TEXT: str = """Commands:
  /help     show this list
  /clear    forget the conversation and start again
  /think    turn thinking on or off
  /permissions          list what is allowed beyond each prompt
  /permissions clear    forget the session and project allowances (asks first)
  /skills               list the loaded skills and any problems with them
  /skills reload        re-read the skill folders (changes take effect after /clear)
  /<skill-name> [text]  run a skill on a request, for example /release-notes 1.3
  /exit     quit (also Ctrl+D, or type exit)

Type a request and press Enter. Press Esc then Enter to add a new line."""


def parse_input(line: str) -> tuple[str | None, str]:
    """Split one input line into a command and its argument.

    Args:
        line: The line the user typed.

    Returns:
        For a slash command, its lowercased name without the slash and whatever follows it:
        '/think' gives ('think', ''). Anything else is a message: (None, stripped text).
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
        *,
        skill_loader: SkillLoader | None = None,
        skill_issues: list[SkillIssue] | None = None,
    ) -> None:
        """Set up the loop.

        Args:
            agent: Holds the conversation and runs the turns.
            console: Where command output is printed.
            read_line: Returns the next input line; raises EOFError at the end and
                KeyboardInterrupt on Ctrl+C. A prompt_toolkit session in the real program, a list
                in tests.
            banner: The line printed at start-up.
            skill_loader: Re-reads the skill folders for `/skills reload`; None disables it.
            skill_issues: The problems found when the skills were loaded, for `/skills`.
        """
        self._agent = agent
        self._console = console
        self._read_line = read_line
        self._banner = banner
        self._skill_loader = skill_loader
        self._skill_issues: list[SkillIssue] = list(skill_issues or [])

    def run(self) -> int:
        """Show the banner and loop until the user exits.

        Ctrl+C at the prompt clears the line; Ctrl+D, `/exit` or `exit` end the loop.

        Returns:
            The exit code (0).
        """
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
        """Handle one input line: a slash command, a message, or `exit`.

        Args:
            line: The line the user typed.

        Returns:
            False when the REPL should stop.
        """
        command, argument = parse_input(line)
        if command is None and argument == "exit":
            return False
        if command is None:
            if argument:
                self._turn(argument)
            return True
        return self._command(command, argument)

    def _permissions(self, argument: str) -> None:
        """List the allowances (`/permissions`), or forget them all after a yes (`... clear`).

        Args:
            argument: 'clear', or anything else to list.
        """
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
        """Run one slash command.

        Args:
            name: The command name, without the slash.
            argument: Whatever followed the name.

        Returns:
            False for `/exit`, else True (an unknown command prints a hint).
        """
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
        elif name == "skills":
            self._skills(argument)
        elif name not in BUILTIN_COMMANDS and (skill := self._agent.skills.get(name)):
            # /<skill-name> [arguments]: an ordinary user message carrying the instructions.
            self._turn(slash_command_message(skill, argument, self._agent.skill_output_limit))
        else:
            self._console.print(
                f"unknown command /{name}. Type /help for the list of commands, "
                "or a skill name; see /skills.",
                style="yellow",
                markup=False,
                highlight=False,
            )
        return True

    def _skills(self, argument: str) -> None:
        """List the skills (`/skills`), or re-read the skill folders (`/skills reload`).

        Args:
            argument: 'reload', or empty to list.
        """
        if argument == "reload":
            self._reload_skills()
            return
        if argument:
            self._console.print(
                f"unknown option '{argument}'. Use /skills or /skills reload.",
                style="yellow",
                markup=False,
                highlight=False,
            )
            return
        skills = self._agent.skills.all()
        if not skills:
            self._console.print("no skills are loaded.", style="dim")
        width = max((len(skill.name) for skill in skills), default=0)
        for skill in skills:
            first_line = skill.description.splitlines()[0] if skill.description else ""
            self._console.print(
                f"  {skill.name:<{width}}  ({skill.source})  {shorten(first_line, 100)}",
                markup=False,
                highlight=False,
            )
        pending = self._agent.pending_skills
        if pending is not None:
            self._console.print(
                f"/skills reload found {len(pending)} skill{'s' if len(pending) != 1 else ''}; "
                "skill changes take effect after /clear.",
                style="dim",
            )
        for issue in self._skill_issues:
            self._console.print(
                f"  problem: {issue.path}: {issue.message}",
                style="yellow",
                markup=False,
                highlight=False,
            )

    def _reload_skills(self) -> None:
        """Re-read the skill folders. The current conversation keeps its skills until /clear."""
        if self._skill_loader is None:
            self._console.print("skills cannot be reloaded in this session.", style="yellow")
            return
        loaded = self._skill_loader.load()
        self._agent.replace_skills_at_next_clear(SkillRegistry(loaded.skills))
        self._skill_issues = list(loaded.issues)
        for notice in loaded.notices:
            self._console.print(notice, style="yellow", markup=False, highlight=False)
        for issue in loaded.issues:
            self._console.print(
                f"skill problem: {issue.path}: {issue.message}",
                style="yellow",
                markup=False,
                highlight=False,
            )
        count = len(loaded.skills)
        self._console.print(
            f"reloaded {count} skill{'s' if count != 1 else ''}; "
            "skill changes take effect after /clear.",
            style="dim",
        )

    def _turn(self, text: str) -> None:
        """Run one agent turn. The agent reports through the renderer and never raises.

        Args:
            text: The user's message.
        """
        self._agent.run_turn(text)


TRUST_QUESTION: str = (
    "Skills are instructions the model will follow. Load them? "
    "[y] yes, remember  [o] this time only  [n] no"
)
_TRUST_ANSWERS: dict[str, TrustAnswer] = {
    "y": "yes",
    "yes": "yes",
    "o": "once",
    "once": "once",
    "n": "no",
    "no": "no",
}
_TRUST_NAMES_SHOWN: int = 10


def make_trust_asker(console: Console, read_line: Callable[[], str]) -> AskTrust:
    """Build the start-up prompt that asks whether to load the project's skills.

    Args:
        console: Where the question is shown.
        read_line: Reads the answer (the REPL's line reader).

    Returns:
        A function that shows the question for a list of skill names and returns the answer.
        Ctrl+C, Ctrl+D and an empty line mean "no"; anything else unknown asks again.
    """

    def ask(names: list[str], folder: str) -> TrustAnswer:
        """Ask about one project's skills.

        Args:
            names: The project's skill names.
            folder: The skills folder, as shown to the user.

        Returns:
            The user's answer.
        """
        shown = ", ".join(names[:_TRUST_NAMES_SHOWN])
        if len(names) > _TRUST_NAMES_SHOWN:
            shown += f" and {len(names) - _TRUST_NAMES_SHOWN} more"
        count = f"{len(names)} skill{'s' if len(names) != 1 else ''}"
        console.print(
            f"This project has {count}: {shown} ({folder}).",
            style="yellow",
            markup=False,
            highlight=False,
        )
        console.print(TRUST_QUESTION, style="yellow", markup=False, highlight=False)
        while True:
            try:
                reply = read_line().strip().lower()
            except (EOFError, KeyboardInterrupt):
                reply = "n"
            answer = _TRUST_ANSWERS.get(reply or "n")
            if answer is not None:
                return answer
            console.print("Type y, o or n.", markup=False, highlight=False)

    return ask


def make_prompt_session(
    history_file: Path,
    *,
    input: Input | None = None,
    output: Output | None = None,
) -> PromptSession[str]:
    """Create the prompt_toolkit session: file history, and Esc then Enter for a new line.

    Args:
        history_file: The history file (~/.occ/history.txt); created private (0600).
        input: The input; defaults to the real console (tests pass a pipe).
        output: The output; defaults to the real console.

    Returns:
        The session.
    """
    history_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    history_file.touch(mode=0o600, exist_ok=True)  # private: prompts can contain secrets
    bindings = KeyBindings()

    @bindings.add("escape", "enter")
    def _newline(event: object) -> None:
        """Insert a new line instead of submitting (Esc then Enter).

        Args:
            event: The prompt_toolkit key event.
        """
        event.current_buffer.insert_text("\n")  # type: ignore[attr-defined]

    return PromptSession(
        history=FileHistory(str(history_file)),
        key_bindings=bindings,
        input=input,
        output=output,
    )
