"""run_command: run one bash command on the user's Linux computer.

How one call works (walk-through and permission rules: occ/tools/README.md, "run_command
internals"):
  - the command is wrapped (`wrap_bash`) so the exit code and the final directory are reported,
    written to a temporary 0600 .sh file and run as `bash --noprofile --norc <file>`. A file, not
    `bash -c`, because one argument may not exceed 128 KiB on Linux. The file is deleted after
    the run;
  - the working directory persists between calls: the wrapper prints `pwd -P` after a marker,
    and that line is read back into ToolContext.cwd;
  - stdin is /dev/null, so a command that waits for input (`read`, a bare `python`) gets end of
    input instead of hanging;
  - the command runs in its own session (proctree.py). A timeout or Ctrl+C kills it and every
    process it started; occ exiting does too;
  - the model server's API key is removed from the command's environment.

Attributes:
    DESCRIPTION: The tool description sent to the model.
    READ_TIMEOUT_S: How long the output may take to close after the shell is done.
    POLL_INTERVAL_S: How often the wait loop checks the process.
    CWD_MARKER: The prefix of the line that reports the final working directory.
    BASH_WRAPPER: The script template; `{command}` is replaced by the model's command.
"""

from __future__ import annotations

import logging
import os
import re
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel, Field

from occ.config import ShellConfig
from occ.permissions import find_warning
from occ.tools.base import CommandAnalysis, Scope, Tool, ToolContext, ToolResult, truncate
from occ.tools.cmdparse import command_names, is_forbidden
from occ.tools.proctree import ProcessTree

log = logging.getLogger(__name__)

DESCRIPTION: str = (
    "Run a bash command on the user's Linux computer and return its output and exit code."
)
READ_TIMEOUT_S: float = 10.0  # how long the output may take to close after the shell is done
POLL_INTERVAL_S: float = 0.1  # the wait loop checks the process this often
CWD_MARKER: str = "__OCC_CWD__="
BASH_WRAPPER: str = (
    "{command}\n__occ_ec=$?\nprintf '\\n" + CWD_MARKER + '%s\\n\' "$(pwd -P)"\nexit $__occ_ec\n'
)
_CWD_LINE_RE = re.compile(r"(?:\n)?" + re.escape(CWD_MARKER) + r"(.*?)$", re.MULTILINE)
# Characters that let one command hide another: separators, pipes, redirection, backticks,
# newlines and $( ). Any of them makes the line compound, so the parser has to vouch for it.
_COMPOUND_CHARS_RE = re.compile(r"[;|&<>`\n\r]|\$\(")
# A first word that is not a plain name or path (quotes, expansions, globs, an assignment...)
# cannot stand for the command it runs, so it is never remembered by name.
_UNSAFE_WORD_RE = re.compile(r"[^\w./+@%:,-]")


def shell_problem(shell: ShellConfig) -> str | None:
    """Check, at start-up, that run_command can work with this config.

    Args:
        shell: The shell section of the config.

    Returns:
        Why bash cannot be used (missing or not executable), or None if it can.
    """
    path = Path(shell.executable)
    if not path.is_file():
        return f"bash not found at {shell.executable}; set shell.executable in ~/.occ/config.toml"
    if not os.access(path, os.X_OK):
        return f"{shell.executable} is not executable"
    return None


def wrap_bash(command: str) -> str:
    """Wrap a command so it reports its exit code and final directory.

    Args:
        command: The command the model wrote.

    Returns:
        The script text: the command, then the exit code and the `pwd -P` marker line.
    """
    return BASH_WRAPPER.format(command=command)


def write_bash_script(command: str) -> Path:
    """Write the wrapped script to a new temporary .sh file (mode 0600).

    The caller deletes it after the command has finished.

    Args:
        command: The command the model wrote.

    Returns:
        The path of the new file.
    """
    descriptor, name = tempfile.mkstemp(prefix="occ-", suffix=".sh")
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(wrap_bash(command).encode("utf-8"))
    return Path(name)


def first_word(command: str) -> str:
    """Get the command's first word, exactly as written.

    Args:
        command: A command line.

    Returns:
        The first whitespace-separated word, or '' for an empty command.
    """
    words = command.split(maxsplit=1)
    return words[0] if words else ""


def is_simple_command(command: str) -> bool:
    """Decide whether the command is one simple command, so 'always allow' can stand for it.

    The permission key is only the first word. A compound line, or one whose first word is not a
    plain name or path, could run anything, so it is never remembered by that word.

    Args:
        command: A command line.

    Returns:
        True for one simple command with a plain first word.
    """
    if _COMPOUND_CHARS_RE.search(command):
        return False
    word = first_word(command)
    return bool(word) and _UNSAFE_WORD_RE.search(word) is None


# Arguments of run_command. A comment, not a docstring: pydantic would copy a docstring into the
# schema the model reads on every request (occ/tools/README.md, "The Args docstring trap").
class RunCommandArgs(BaseModel):  # noqa: D101 - a docstring would be sent to the model
    command: str = Field(description="The bash command to run")
    timeout_s: int | None = Field(
        default=None,
        description="seconds before the command is stopped (default 120)",
    )


class RunCommandTool(Tool):
    """Runs one bash command in the session's current directory."""

    name: ClassVar[str] = "run_command"
    description: ClassVar[str] = DESCRIPTION
    Args: ClassVar[type[BaseModel]] = RunCommandArgs

    def describe_call(self, args: BaseModel) -> str:
        """Summarise the command on one line for the UI and the permission prompt.

        Args:
            args: The validated `RunCommandArgs`.

        Returns:
            The command with whitespace collapsed, cut at 200 characters.
        """
        assert isinstance(args, RunCommandArgs)
        one_line = " ".join(args.command.split())
        return one_line if len(one_line) <= 200 else one_line[:197] + "..."

    def risk_text(self, args: BaseModel) -> str:
        """Give the whole command for the risky-pattern check (the summary is cut at 200).

        Args:
            args: The validated `RunCommandArgs`.

        Returns:
            The full command text.
        """
        assert isinstance(args, RunCommandArgs)
        return args.command

    def needs_permission(self, args: BaseModel, ctx: ToolContext) -> bool:
        """Every shell command asks (unless allowed by key, `--yolo` or the compound rules).

        Args:
            args: The validated `RunCommandArgs`.
            ctx: The session context.

        Returns:
            Always True.
        """
        return True

    def permission_key(self, args: BaseModel, ctx: ToolContext) -> str:
        """Build the key 'always' remembers: 'run_command:' plus the first word, as written.

        Linux commands are case-sensitive, so the word is not lowercased: 'git status' gives
        'run_command:git', './build.sh x' gives 'run_command:./build.sh'.

        Args:
            args: The validated `RunCommandArgs`.
            ctx: The session context.

        Returns:
            The permission key.
        """
        assert isinstance(args, RunCommandArgs)
        return f"run_command:{first_word(args.command)}"

    def analyse_command(self, args: BaseModel, ctx: ToolContext) -> CommandAnalysis | None:
        """Split the command into the commands it runs, for the permission rules.

        One simple command gets one key. A compound line gets one key per command name, from the
        parser (cmdparse). A line the parser cannot vouch for has keys None: it is asked every
        time. A forbidden name (sudo, bash, env, ...) is never remembered either.

        Args:
            args: The validated `RunCommandArgs`.
            ctx: The session context.

        Returns:
            The analysis (never None for this tool).
        """
        assert isinstance(args, RunCommandArgs)
        if is_simple_command(args.command):
            word = first_word(args.command)
            if is_forbidden(word):
                return CommandAnalysis(simple=False, keys=None)
            return CommandAnalysis(simple=True, keys=(f"run_command:{word}",), names=(word,))
        names = command_names(args.command)
        if names is None:
            return CommandAnalysis(simple=False, keys=None)
        return CommandAnalysis(
            simple=False,
            keys=tuple(f"run_command:{name}" for name in names),
            names=tuple(names),
        )

    def remember_scopes(self, args: BaseModel, ctx: ToolContext) -> frozenset[Scope]:
        """List the 'always' choices: only for a simple, non-risky, non-forbidden command.

        A risky command never gets 'always', so its warning is shown every time.

        Args:
            args: The validated `RunCommandArgs`.
            ctx: The session context.

        Returns:
            `{SESSION, PROJECT}` for a simple, safe command, else an empty set.
        """
        assert isinstance(args, RunCommandArgs)
        if find_warning(self.risk_text(args)) is not None:
            return frozenset()
        analysis = self.analyse_command(args, ctx)
        if analysis is not None and analysis.simple:
            return frozenset({Scope.SESSION, Scope.PROJECT})
        return frozenset()

    def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        """Run the command, wait for it (with a timeout), and build the text sent to the model.

        Args:
            args: The validated `RunCommandArgs`.
            ctx: The session context; `ctx.cwd` is updated if the command changed directory.

        Returns:
            The result: `exit_code`, `cwd` and the (truncated) output.

        Raises:
            KeyboardInterrupt: The user pressed Ctrl+C; the command tree was killed first.
        """
        assert isinstance(args, RunCommandArgs)
        shell = ctx.config.shell
        timeout_s = args.timeout_s if args.timeout_s is not None else shell.default_timeout_s
        timeout_s = max(1, min(timeout_s, shell.max_timeout_s))
        script = write_bash_script(args.command)
        try:
            argv = [shell.executable, "--noprofile", "--norc", str(script)]
            return _run_process(argv, ctx, timeout_s)
        finally:
            script.unlink(missing_ok=True)


def _run_process(argv: list[str], ctx: ToolContext, timeout_s: int) -> ToolResult:
    """Start the shell in its own session and wait for it.

    Args:
        argv: The bash command line.
        ctx: The session context.
        timeout_s: Seconds before the command is killed.

    Returns:
        The result, or an error result if bash cannot be started.
    """
    try:
        proc = subprocess.Popen(
            argv,
            cwd=ctx.cwd,
            env=_child_env(ctx),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    except OSError as exc:
        log.error("cannot start %s: %s", argv[0], exc)
        return ToolResult(output=f"cannot start {argv[0]}: {exc}", is_error=True)

    tree = ProcessTree(proc)
    try:
        return _wait_for_shell(proc, tree, ctx, timeout_s)
    finally:
        tree.close()


def _wait_for_shell(
    proc: subprocess.Popen[bytes], tree: ProcessTree, ctx: ToolContext, timeout_s: int
) -> ToolResult:
    """Read the output, wait for the end or the deadline, and kill everything if needed.

    Args:
        proc: The running shell.
        tree: Its process tree, for killing.
        ctx: The session context; `ctx.cwd` is updated from the marker line.
        timeout_s: Seconds before the command is killed.

    Returns:
        The finished result, or a timeout error result.

    Raises:
        KeyboardInterrupt: Ctrl+C during the wait, re-raised after killing the tree.
    """
    collected: list[bytes] = []
    reader = threading.Thread(target=_read_pipe, args=(proc.stdout, collected), daemon=True)
    reader.start()
    deadline = time.monotonic() + timeout_s
    try:
        finished = wait_until(lambda: proc.poll() is not None, deadline)
    except KeyboardInterrupt:
        # The agent turns this into "interrupted". Kill the tree first so nothing keeps
        # running after the user pressed Ctrl+C.
        tree.terminate()
        wait_until(lambda: not reader.is_alive(), time.monotonic() + READ_TIMEOUT_S)
        raise

    if not finished:
        tree.terminate()
        wait_until(lambda: not reader.is_alive(), time.monotonic() + READ_TIMEOUT_S)
        text, _ = _finish_output(b"".join(collected))
        body = _truncate_output(text, ctx) + f"\n[stopped after {timeout_s} s timeout]"
        return ToolResult(output=_format("timeout", ctx.cwd, body), is_error=True)

    # The shell has exited. Its output pipe stays open if it left a background child running,
    # so the reader gets a bounded time to finish.
    wait_until(lambda: not reader.is_alive(), time.monotonic() + READ_TIMEOUT_S)
    text, new_cwd = _finish_output(b"".join(collected))
    if new_cwd is not None and new_cwd.is_dir():
        ctx.cwd = new_cwd
    exit_code = proc.returncode
    return ToolResult(
        output=_format(str(exit_code), ctx.cwd, _truncate_output(text, ctx)),
        is_error=exit_code != 0,
        exit_code=exit_code,
    )


def _child_env(ctx: ToolContext) -> dict[str, str]:
    """Build the shell's environment: ours, without the model server's API key.

    A command the model writes must not be able to read the key and use it against the server.
    (A same-user process can still find it in other ways; see docs/SECURITY.md.)

    Args:
        ctx: The session context (for the key's variable name).

    Returns:
        A copy of `os.environ` without the key variable.
    """
    secret = ctx.config.server.api_key_env
    return {name: value for name, value in os.environ.items() if name != secret}


def wait_until(done: Callable[[], bool], deadline: float) -> bool:
    """Poll `done` every POLL_INTERVAL_S until it returns True or the deadline passes.

    A short sleep-and-check loop keeps Ctrl+C responsive (KeyboardInterrupt arrives within one
    interval) and lets one loop serve both the process and the output reader.

    Args:
        done: The condition to wait for.
        deadline: A `time.monotonic()` value.

    Returns:
        True if `done()` became true in time, False at the deadline.
    """
    while not done():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(POLL_INTERVAL_S, remaining))
    return True


def _read_pipe(stream: object, sink: list[bytes]) -> None:
    """Read everything the process prints, until the pipe closes (reader thread).

    Args:
        stream: The process's stdout.
        sink: Receives the bytes read.
    """
    data = stream.read()  # type: ignore[attr-defined]
    sink.append(data)


def _finish_output(raw: bytes) -> tuple[str, Path | None]:
    """Decode the output and take out the cwd marker line.

    Args:
        raw: Everything the shell printed.

    Returns:
        The text without the marker line, and the directory the marker named (or None if there
        was no marker, for example after `exit`).
    """
    text = raw.decode("utf-8", errors="replace")
    matches = list(_CWD_LINE_RE.finditer(text))
    if not matches:
        return text.rstrip("\n"), None
    last = matches[-1]
    value = last.group(1).strip()
    new_cwd = Path(value) if value else None
    cleaned = (text[: last.start()] + text[last.end() :]).rstrip("\n")
    return cleaned, new_cwd


def _truncate_output(text: str, ctx: ToolContext) -> str:
    """Shorten the output to the configured limit.

    Args:
        text: The decoded output.
        ctx: The session context (for the limit).

    Returns:
        The truncated text, or '(no output)' if it is empty.
    """
    if not text.strip():
        return "(no output)"
    return truncate(text, ctx.config.agent.tool_output_max_chars)


def _format(exit_code: str, cwd: Path, output: str) -> str:
    """Build the text the model reads: a small header, then the output.

    Args:
        exit_code: The exit code, or 'timeout'.
        cwd: The working directory after the command.
        output: The (truncated) output.

    Returns:
        `exit_code: …`, `cwd: …`, `---`, then the output.
    """
    return f"exit_code: {exit_code}\ncwd: {cwd}\n---\n{output}"
