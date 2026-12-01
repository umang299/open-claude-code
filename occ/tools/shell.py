"""run_command: run one command in PowerShell or Git Bash on the user's Windows computer.

Safety and robustness details, all from the Phase 1 guide:
  - the script is passed with -EncodedCommand (UTF-16LE, base64), because Windows argument
    quoting mangles quotes and newlines in model-written commands;
  - the working directory persists between calls: the wrapper prints the final location, and
    that line is read back into ToolContext.cwd;
  - stdin is DEVNULL, so a command that waits for input (Read-Host, a bare python) gets end of
    input instead of hanging;
  - the wait is a sleep-and-poll loop (`wait_until`), because on Windows Ctrl+C cannot interrupt
    Popen.communicate() (fixed in Phase 2 T0; it used to wait for the command to finish);
  - a timeout or Ctrl+C kills everything the command started: the shell runs in a Windows job
    object (winjob.py), terminated first, then `taskkill /T` as a backstop. taskkill alone missed
    Git Bash's forked children (fixed in the Phase 2 close-out);
  - the server's API key is removed from the command's environment.

The Git Bash backend is in shell_bash.py. Walk-through of one call, the wrapper scripts and the
permission rules: occ/tools/README.md ("run_command internals"). Animated:
docs/animations/process-tree.html.
"""

from __future__ import annotations

import base64
import html
import logging
import os
import re
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import ClassVar

from pydantic import BaseModel, Field

from occ.config import ShellConfig, ShellKind
from occ.permissions import find_warning
from occ.tools.base import CommandAnalysis, Scope, Tool, ToolContext, ToolResult, truncate
from occ.tools.cmdparse import FORBIDDEN_NAMES, command_names
from occ.tools.shell_bash import CWD_MARKER, write_bash_script
from occ.tools.winjob import ProcessJob

log = logging.getLogger(__name__)

DESCRIPTIONS: dict[str, str] = {
    "powershell": (
        "Run a PowerShell command on the user's Windows computer "
        "and return its output and exit code."
    ),
    "bash": "Run a bash command (Git Bash on Windows) and return its output and exit code.",
}
KILL_TIMEOUT_S: float = 10.0  # how long taskkill and the final output read may take
POLL_INTERVAL_S: float = 0.1  # the wait loop checks the process this often (Ctrl+C-safe)
_FIRST_WORD_RE = re.compile(r"[\w.\-:]+")
_CWD_LINE_RE = re.compile(r"(?:\r?\n)?" + re.escape(CWD_MARKER) + r"(.*?)\r?$", re.MULTILINE)
# Characters that let one command hide another: separators, pipes, redirection, a backtick
# (escape), a newline, and sub-expressions. Any of them makes the command compound.
_COMPOUND_CHARS_RE = re.compile(r"[;|&<>`\r\n]|\$\(|@\(")


def fall_back_if_bash_missing(shell: ShellConfig) -> str | None:
    """If bash is configured but not installed, switch this session to PowerShell.

    Changes `shell.kind` (the config object of this run only; no file is written) and returns the
    notice to show, or None if nothing changed. Call it before the tools and the prompt are built,
    so both use the same shell.
    """
    if shell.kind != "bash" or Path(shell.bash_executable).is_file():
        return None
    shell.kind = "powershell"
    return (
        f"Git Bash not found at {shell.bash_executable}; using PowerShell. "
        'Install Git for Windows, or set shell.kind = "powershell" in .occ/config.toml '
        "to silence this."
    )


def is_simple_command(command: str) -> bool:
    """True if the command is one simple command, so that 'always allow' can stand for it.

    The permission key is only the first word. A compound command, or one that starts with a
    variable, a sub-expression or '&', could run anything after that word, so it is never
    remembered and is asked about every time.
    """
    if _COMPOUND_CHARS_RE.search(command):
        return False
    return not command.lstrip().startswith(("$", "(", "&"))


# KNOWN ISSUE (found 2026-12-01, scheduled for Phase 3 T0): pydantic copies this class docstring
# into the JSON schema as `description`, so the model receives it on every request, and the
# `command` description says "PowerShell" even when the shell is Git Bash. Fixing either changes
# the model's input, so it needs a token-budget check and an eval re-run. Other Args classes use
# comments, not docstrings, for this reason (occ/tools/README.md, "The Args docstring trap").
class RunCommandArgs(BaseModel):
    """Arguments of run_command. Keep it flat: the model sends these as JSON."""

    command: str = Field(description="The PowerShell command to run")
    timeout_s: int | None = Field(
        default=None,
        description="seconds before the command is stopped (default 120)",
    )


class RunCommandTool(Tool):
    """Runs one command in the session's current directory, in the chosen shell."""

    name: ClassVar[str] = "run_command"
    description: ClassVar[str] = DESCRIPTIONS["powershell"]
    Args: ClassVar[type[BaseModel]] = RunCommandArgs

    def __init__(self, kind: ShellKind = "powershell") -> None:
        """`kind` must match ShellConfig.kind: it picks the backend and the tool description."""
        self.kind: ShellKind = kind
        self.description = DESCRIPTIONS[kind]

    def describe_call(self, args: BaseModel) -> str:
        """The command on one line, for the UI and the permission prompt."""
        assert isinstance(args, RunCommandArgs)
        one_line = " ".join(args.command.split())
        return one_line if len(one_line) <= 200 else one_line[:197] + "..."

    def risk_text(self, args: BaseModel) -> str:
        """The whole command: the summary is cut at 200 characters."""
        assert isinstance(args, RunCommandArgs)
        return args.command

    def needs_permission(self, args: BaseModel, ctx: ToolContext) -> bool:
        """Every shell command asks (Phase 2 keeps this; T6 adds compound-command rules)."""
        return True

    def permission_key(self, args: BaseModel, ctx: ToolContext) -> str:
        """'run_command:' plus the first word, lowercased: 'Get-ChildItem -Recurse' gives
        'run_command:get-childitem'. Leading brackets and '&' are skipped, so '(Get-Item x).Name'
        also gives 'get-item'. An empty command gives an empty word."""
        assert isinstance(args, RunCommandArgs)
        stripped = args.command.lstrip(" \t(&$")
        match = _FIRST_WORD_RE.match(stripped)
        word = match.group(0).lower() if match else ""
        return f"run_command:{word}"

    def analyse_command(self, args: BaseModel, ctx: ToolContext) -> CommandAnalysis | None:
        """One simple command gets one key. A compound line gets one key per command name, from
        the parser (cmdparse). A line the parser cannot vouch for has keys None: it is asked
        every time. A forbidden name (bash, cmd, iex, ...) is never remembered either."""
        assert isinstance(args, RunCommandArgs)
        if is_simple_command(args.command):
            key = self.permission_key(args, ctx)
            word = key.split(":", 1)[1]
            if word in FORBIDDEN_NAMES:
                return CommandAnalysis(simple=False, keys=None)
            return CommandAnalysis(simple=True, keys=(key,), names=(word,))
        names = command_names(args.command, self.kind)
        if names is None:
            return CommandAnalysis(simple=False, keys=None)
        return CommandAnalysis(
            simple=False,
            keys=tuple(f"run_command:{name.lower()}" for name in names),
            names=tuple(names),
        )

    def remember_scopes(self, args: BaseModel, ctx: ToolContext) -> frozenset[Scope]:
        """'Always' is offered only for a simple, non-risky command. A risky command never gets
        'always' (the warning must be shown every time)."""
        assert isinstance(args, RunCommandArgs)
        if find_warning(self.risk_text(args)) is not None:
            return frozenset()
        analysis = self.analyse_command(args, ctx)
        if analysis is not None and analysis.simple:
            return frozenset({Scope.SESSION, Scope.PROJECT})
        return frozenset()

    def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        """Run the command, wait for it (with timeout), and build the text sent to the model."""
        assert isinstance(args, RunCommandArgs)
        shell = ctx.config.shell
        timeout_s = args.timeout_s if args.timeout_s is not None else shell.default_timeout_s
        timeout_s = max(1, min(timeout_s, shell.max_timeout_s))

        if self.kind == "bash":
            script = write_bash_script(args.command)
            argv = [shell.bash_executable, "--noprofile", "--norc", str(script)]
            try:
                return _run_process(argv, ctx, timeout_s, shell.bash_executable)
            finally:
                script.unlink(missing_ok=True)

        argv = [
            shell.executable,
            "-NoProfile",
            "-NonInteractive",
            "-EncodedCommand",
            _encode_script(args.command),
        ]
        return _run_process(argv, ctx, timeout_s, shell.executable)


def _run_process(argv: list[str], ctx: ToolContext, timeout_s: int, label: str) -> ToolResult:
    """Start the shell, wait with a timeout and Ctrl+C support, and build the result.

    Shared by both backends, so they behave the same: the same timeout, the same tree kill and
    the same cwd handling. `label` names the executable in error messages.
    """
    try:
        proc = subprocess.Popen(
            argv,
            cwd=ctx.cwd,
            env=_child_env(ctx),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    except OSError as exc:
        log.error("cannot start %s: %s", label, exc)
        return ToolResult(output=f"cannot start {label}: {exc}", is_error=True)

    job = ProcessJob(proc)  # first, so that every child it starts is in the job
    try:
        return _wait_for_shell(proc, job, ctx, timeout_s)
    finally:
        job.close()


def _wait_for_shell(
    proc: subprocess.Popen[bytes], job: ProcessJob, ctx: ToolContext, timeout_s: int
) -> ToolResult:
    """Read the output, wait for the end or the deadline, and kill everything if needed."""
    collected: list[bytes] = []
    reader = threading.Thread(target=_read_pipe, args=(proc.stdout, collected), daemon=True)
    reader.start()
    deadline = time.monotonic() + timeout_s
    try:
        finished = wait_until(lambda: proc.poll() is not None, deadline)
    except KeyboardInterrupt:
        # The agent turns this into "interrupted". Kill the tree first so nothing keeps
        # running after the user pressed Ctrl+C.
        _kill_all(job, proc.pid)
        wait_until(lambda: not reader.is_alive(), time.monotonic() + KILL_TIMEOUT_S)
        raise

    if not finished:
        _kill_all(job, proc.pid)
        wait_until(lambda: not reader.is_alive(), time.monotonic() + KILL_TIMEOUT_S)
        text, _ = _finish_output(b"".join(collected), ctx)
        body = _truncate_output(text, ctx) + f"\n[stopped after {timeout_s} s timeout]"
        return ToolResult(output=_format("timeout", ctx.cwd, body), is_error=True)

    # The process has exited. Its output pipe may stay open if it started a background
    # child, so the reader gets a bounded time to finish.
    wait_until(lambda: not reader.is_alive(), time.monotonic() + KILL_TIMEOUT_S)
    text, new_cwd = _finish_output(b"".join(collected), ctx)
    if new_cwd is not None and new_cwd.is_dir():
        ctx.cwd = new_cwd
    exit_code = proc.returncode
    return ToolResult(
        output=_format(str(exit_code), ctx.cwd, _truncate_output(text, ctx)),
        is_error=exit_code != 0,
        exit_code=exit_code,
    )


def _child_env(ctx: ToolContext) -> dict[str, str]:
    """The shell's environment: ours, without the model server's API key.

    A command the model writes must not be able to read the key and use it against the server.
    (It can still be found in other ways, for example the user variables in the registry.)
    """
    secret = ctx.config.server.api_key_env.upper()
    return {name: value for name, value in os.environ.items() if name.upper() != secret}


def wait_until(done: Callable[[], bool], deadline: float) -> bool:
    """Poll `done` every POLL_INTERVAL_S until it returns True or the deadline passes.

    On Windows, a wait on a pipe (Popen.communicate, Thread.join without a timeout) cannot be
    interrupted by Ctrl+C in Python 3.12, so the KeyboardInterrupt would wait for the command to
    finish. time.sleep can be interrupted, so the wait is a sleep-and-check loop.
    Returns True if done() became true in time.
    """
    while not done():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(POLL_INTERVAL_S, remaining))
    return True


def _read_pipe(stream: object, sink: list[bytes]) -> None:
    """Reader thread: read everything the process prints, until the pipe closes."""
    data = stream.read()  # type: ignore[attr-defined]
    sink.append(data)


def _encode_script(command: str) -> str:
    """Wrap the user's command so the exit code, output encoding and final cwd are reported.

    The command runs in a script block whose error stream is merged into the output and written
    as plain text. Without that, PowerShell sends errors as CLIXML (XML) when stderr is
    redirected, and the model would read XML. The success flag `$?` is taken inside the block,
    because the pipeline would otherwise overwrite it.
    """
    script = (
        "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8\n"
        # Progress records would also be written as CLIXML into the output.
        "$ProgressPreference = 'SilentlyContinue'\n"
        "$global:LASTEXITCODE = 0\n"
        "& {\n"
        + command
        + "\n"
        + "$global:__occ_ok = $?\n"
        + '} 2>&1 | ForEach-Object { "$_" }\n'
        + '"`n'
        + CWD_MARKER
        + '" + (Get-Location).Path\n'
        + "if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE } "
        + "elseif (-not $global:__occ_ok) { exit 1 } else { exit 0 }\n"
    )
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


_CLIXML_HEADER_RE = re.compile(r"^#< CLIXML\r?\n")
_CLIXML_TEXT_RE = re.compile(r'<S S="[^"]*">(.*?)</S>', re.DOTALL)
_XML_ESCAPE_RE = re.compile(r"_x([0-9A-Fa-f]{4})_")


def _clixml_to_text(text: str) -> str:
    """Turn PowerShell's CLIXML error output back into the plain error text.

    PowerShell writes parse errors as XML when stderr is redirected, before any script block
    runs, so this cannot be fixed inside the wrapper. The message text is kept; the XML and the
    _xHHHH_ escapes are removed.
    """
    if not _CLIXML_HEADER_RE.match(text):
        return text
    body = _CLIXML_HEADER_RE.sub("", text, count=1)
    pieces = [html.unescape(match) for match in _CLIXML_TEXT_RE.findall(body)]
    joined = "".join(pieces)
    return _XML_ESCAPE_RE.sub(lambda m: chr(int(m.group(1), 16)), joined)


def _finish_output(raw: bytes, ctx: ToolContext) -> tuple[str, Path | None]:
    """Decode the bytes, then remove the cwd marker line and return the directory it names."""
    text = raw.decode("utf-8", errors="replace")
    text = _clixml_to_text(text)
    matches = list(_CWD_LINE_RE.finditer(text))
    if not matches:
        return text.rstrip("\r\n"), None
    last = matches[-1]
    new_cwd = Path(last.group(1).strip()) if last.group(1).strip() else None
    cleaned = (text[: last.start()] + text[last.end() :]).rstrip("\r\n")
    return cleaned, new_cwd


def _truncate_output(text: str, ctx: ToolContext) -> str:
    """Shorten the output to the configured limit. Empty output becomes '(no output)'."""
    if not text.strip():
        return "(no output)"
    return truncate(text, ctx.config.agent.tool_output_max_chars)


def _format(exit_code: str, cwd: Path, output: str) -> str:
    """The text the model reads: a small header, then the output."""
    return f"exit_code: {exit_code}\ncwd: {cwd}\n---\n{output}"


def _kill_all(job: ProcessJob, pid: int) -> None:
    """Kill the job (every descendant, including MSYS forks), then the tree as a backstop."""
    job.terminate()
    _kill_tree(pid)


def _kill_tree(pid: int) -> None:
    """Kill a process and all its children. Failure is logged, not raised: the process may have
    exited already."""
    try:
        result = subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            timeout=KILL_TIMEOUT_S,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("taskkill for pid %s failed: %s", pid, exc)
        return
    if result.returncode != 0:
        log.info("taskkill for pid %s returned %s", pid, result.returncode)
