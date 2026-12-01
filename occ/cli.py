"""Command-line entry point: the Typer app behind the `occ` command.

Startup: load the config, check that the model server answers, then run either headless mode
(`occ -p "..."`, answer once and exit) or the REPL (`occ`). `_build_agent` is the one place where
the agent, its permissions, the saved project rules and the audit log are wired together.

Exit codes: 0 answered, 130 interrupted, 1 anything else (including "server not running").
Options and start-up order: occ/README.md ("cli.py").
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from occ import __version__
from occ.agent.events import Event, Notice
from occ.agent.loop import Agent, TurnOutcome
from occ.appcontrol import explain_import_error
from occ.audit import AuditLog, new_session_id
from occ.config import (
    ConfigError,
    OccConfig,
    default_project_config_path,
    default_user_config_path,
    load_config,
)
from occ.llm.client import LLMClient, LLMError, ServerUnavailable
from occ.permissions import Choice, PermissionManager, PermissionRequest, PermissionStore
from occ.tools.registry import ToolRegistry, default_tools
from occ.tools.shell import fall_back_if_bash_missing
from occ.ui.render import Renderer, ask_permission
from occ.ui.repl import Repl, make_prompt_session

EXIT_OK: int = 0
EXIT_ERROR: int = 1
EXIT_INTERRUPTED: int = 130

log = logging.getLogger(__name__)

app = typer.Typer(
    add_completion=False,
    invoke_without_command=True,
    no_args_is_help=False,
    help="occ: a local command-line agent for MiniCPM5-2B on llama-server.",
)


def _print_version(value: bool) -> None:
    """Eager callback: print the version and exit before anything else runs."""
    if value:
        typer.echo(__version__)
        raise typer.Exit()


@app.callback()
def main(
    ctx: typer.Context,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            callback=_print_version,
            is_eager=True,
            help="Print the version and exit.",
        ),
    ] = False,
    prompt: Annotated[
        str | None,
        typer.Option("--prompt", "-p", help="Headless: answer this once and exit."),
    ] = None,
    yolo: Annotated[
        bool,
        typer.Option("--yolo", help="Run tool calls without asking for permission."),
    ] = False,
    think: Annotated[
        bool | None,
        typer.Option("--think/--no-think", help="Turn thinking on or off for this run."),
    ] = None,
    base_url: Annotated[
        str | None,
        typer.Option("--base-url", help="Model server address (overrides server.base_url)."),
    ] = None,
) -> None:
    """Start the REPL, or answer once with -p."""
    if ctx.invoked_subcommand is not None:
        return
    _configure_streams()
    _setup_logging()
    try:
        _start(prompt=prompt, yolo=yolo, think=think, base_url=base_url)
    except typer.Exit:
        raise
    except Exception as exc:  # noqa: BLE001 - top-level boundary: log everything, then exit
        log.exception("unexpected error")
        advice = explain_import_error(exc)
        if advice is not None:
            Console(stderr=True).print(advice, style="red", markup=False, highlight=False)
            raise typer.Exit(EXIT_ERROR) from None
        Console(stderr=True).print(
            f"[red]occ hit an unexpected error. Details are in {_log_file()}.[/red]"
        )
        raise typer.Exit(EXIT_ERROR) from None


def _start(*, prompt: str | None, yolo: bool, think: bool | None, base_url: str | None) -> None:
    """Load config, check the server, then run the chosen mode and exit with its code."""
    err = Console(stderr=True)
    cfg = _load_config(base_url=base_url, think=think, err=err)
    client = LLMClient(cfg.server, cfg.sampling)
    try:
        info = client.server_info()
    except ServerUnavailable as exc:
        err.print(f"[red]{exc}[/red]")
        client.close()
        raise typer.Exit(EXIT_ERROR) from None
    except LLMError as exc:
        err.print(f"[red]the model server reported a problem: {exc}[/red]")
        client.close()
        raise typer.Exit(EXIT_ERROR) from None

    notice = fall_back_if_bash_missing(cfg.shell)
    if notice is not None:
        err.print(notice, style="yellow", markup=False, highlight=False)
    registry = ToolRegistry(default_tools(cfg.shell.kind))
    try:
        if prompt is not None:
            code = _run_headless(prompt, client, registry, cfg, yolo, info.n_ctx)
        else:
            _run_repl(client, registry, cfg, yolo, info.model_alias, info.n_ctx)
            code = EXIT_OK
    finally:
        client.close()
    raise typer.Exit(code)


def _run_headless(
    prompt: str,
    client: LLMClient,
    registry: ToolRegistry,
    cfg: OccConfig,
    yolo: bool,
    n_ctx: int,
) -> int:
    """One turn. The answer goes to stdout; activity and notices go to stderr."""
    out = Console()
    err = Console(stderr=True)
    ask = _console_asker(err) if sys.stdin.isatty() else None
    renderer = Renderer(out=out, err=err, n_ctx=n_ctx)
    agent = _build_agent(client, registry, cfg, yolo, ask, renderer.handle)
    outcome = agent.run_turn(prompt)
    return _exit_code_for(outcome)


def _run_repl(
    client: LLMClient,
    registry: ToolRegistry,
    cfg: OccConfig,
    yolo: bool,
    model_alias: str,
    n_ctx: int,
) -> None:
    """The interactive prompt. Stays running until the user exits."""
    console = Console()
    renderer = Renderer(out=console, err=console, n_ctx=n_ctx)
    ask = _console_asker(console)
    agent = _build_agent(client, registry, cfg, yolo, ask, renderer.handle)
    if sys.stdin.isatty():
        session = make_prompt_session(_home_dir() / "history.txt")
        read_line: Callable[[], str] = lambda: session.prompt("> ")  # noqa: E731
    else:
        # Piped input has no console for prompt_toolkit: read plain lines instead.
        read_line = lambda: console.input("> ")  # noqa: E731
    thinking = "on" if agent.thinking else "off"
    banner = f"occ {__version__} · {model_alias} · context {n_ctx:,} · thinking {thinking}"
    repl = Repl(
        agent=agent,
        console=console,
        read_line=read_line,
        banner=banner,
    )
    repl.run()


def _build_agent(
    client: LLMClient,
    registry: ToolRegistry,
    cfg: OccConfig,
    yolo: bool,
    ask: Callable[[PermissionRequest], Choice] | None,
    emit: Callable[[Event], None],
) -> Agent:
    """The one place where the agent is wired together. Shared by headless and the REPL.

    The project root is the folder occ was started in. Its saved permissions live in
    .occ/permissions.json there; the audit log is ~/.occ/logs/tools.jsonl, one session id per run.
    """
    cwd = Path.cwd().resolve()
    store = PermissionStore(cwd / ".occ" / "permissions.json")
    permissions = PermissionManager(ask=ask, yolo=yolo, store=store)
    if store.problem is not None:
        emit(Notice(store.problem, "warning"))
    audit = AuditLog(_home_dir() / "logs" / "tools.jsonl", _SESSION_ID)
    return Agent(
        llm=client,
        registry=registry,
        permissions=permissions,
        cfg=cfg,
        emit=emit,
        cwd=cwd,
        project_root=cwd,
        audit=audit,
    )


_SESSION_ID: str = new_session_id()


def _console_asker(console: Console) -> Callable[[PermissionRequest], Choice]:
    """A permission prompt that shows on this console and reads the answer from its input."""

    def ask(request: PermissionRequest) -> Choice:
        """Show the prompt for one request and return the user's choice."""
        return ask_permission(console, request, console.input)

    return ask


def _exit_code_for(outcome: TurnOutcome) -> int:
    """0 for an answer, 130 for an interruption, 1 for anything that failed or stopped early."""
    if outcome.stop_reason == "answered":
        return EXIT_OK
    if outcome.stop_reason == "interrupted":
        return EXIT_INTERRUPTED
    return EXIT_ERROR


def _load_config(*, base_url: str | None, think: bool | None, err: Console) -> OccConfig:
    """Defaults, then ~/.occ/config.toml, then ./.occ/config.toml, then command-line options."""
    overrides: dict[str, dict[str, object]] = {}
    if base_url:
        overrides["server"] = {"base_url": base_url}
    if think is not None:
        overrides["agent"] = {"thinking": think}
    try:
        return load_config(
            default_user_config_path(),
            default_project_config_path(Path.cwd()),
            overrides,
        )
    except ConfigError as exc:
        err.print(f"[red]{exc}[/red]")
        raise typer.Exit(EXIT_ERROR) from None


def _home_dir() -> Path:
    path = Path.home() / ".occ"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _log_file() -> Path:
    return _home_dir() / "logs" / "occ.log"


def _setup_logging() -> None:
    """Library code logs to ~/.occ/logs/occ.log, never to the terminal."""
    log_file = _log_file()
    log_file.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.FileHandler(log_file, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)


def _configure_streams() -> None:
    """Write UTF-8 even when the output is redirected to a file on Windows."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
