"""Command-line entry point: the Typer app behind the `occ` command.

Startup: load the config, check that the model server answers, then run either headless mode
(`occ -p "..."`, answer once and exit) or the REPL (`occ`). `_build_agent` is the one place where
the agent, its permissions, the saved project rules and the audit log are wired together.

Exit codes: 0 answered, 130 interrupted, 1 anything else (including "server not running").
Options and start-up order: occ/README.md ("cli.py").

Attributes:
    EXIT_OK: Exit code for an answered request.
    EXIT_ERROR: Exit code for anything that failed or stopped early.
    EXIT_INTERRUPTED: Exit code after Ctrl+C.
    app: The Typer application (the `occ` command).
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
from occ.skills.registry import SkillRegistry
from occ.skills.session import TRUST_FLAG, AskTrust, SkillLoader, SkillsLoad
from occ.skills.trust import ProjectTrust
from occ.tools.proctree import install_exit_handlers
from occ.tools.registry import ToolRegistry, default_tools
from occ.tools.shell import shell_problem
from occ.ui.render import Renderer, ask_permission
from occ.ui.repl import Repl, make_prompt_session, make_trust_asker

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
    """Print the version and exit before anything else runs (eager `--version` callback).

    Args:
        value: True when `--version` was given.

    Raises:
        typer.Exit: After printing the version.
    """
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
    trust_project_skills: Annotated[
        bool,
        typer.Option(
            TRUST_FLAG,
            help="Headless: load this project's skills (.occ/skills) without asking.",
        ),
    ] = False,
) -> None:
    # Typer prints this docstring as `occ --help`, so it stays one line without an Args: section;
    # each option documents itself with help=.
    """Start the REPL, or answer once with -p."""
    if ctx.invoked_subcommand is not None:
        return
    _configure_streams()
    _setup_logging()
    try:
        _start(
            prompt=prompt,
            yolo=yolo,
            think=think,
            base_url=base_url,
            trust_project_skills=trust_project_skills,
        )
    except typer.Exit:
        raise
    except Exception as exc:  # noqa: BLE001 - top-level boundary: log everything, then exit
        log.exception("unexpected error: %s", exc)
        Console(stderr=True).print(
            f"[red]occ hit an unexpected error. Details are in {_log_file()}.[/red]"
        )
        raise typer.Exit(EXIT_ERROR) from None


def _start(
    *,
    prompt: str | None,
    yolo: bool,
    think: bool | None,
    base_url: str | None,
    trust_project_skills: bool = False,
) -> None:
    """Load the config, check bash and the server, then run the chosen mode.

    Args:
        prompt: The headless question, or None for the REPL.
        yolo: Run tool calls without asking.
        think: Override `agent.thinking`, or None to keep the config value.
        base_url: Override `server.base_url`, or None.
        trust_project_skills: Load the project's skills without asking, in both modes.

    Raises:
        typer.Exit: Always, with the mode's exit code (or 1 if start-up fails).
    """
    err = Console(stderr=True)
    cfg = _load_config(base_url=base_url, think=think, err=err)
    problem = shell_problem(cfg.shell)
    if problem is not None:
        err.print(problem, style="red", markup=False, highlight=False)
        raise typer.Exit(EXIT_ERROR)
    install_exit_handlers()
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

    registry = ToolRegistry(default_tools())
    try:
        if prompt is not None:
            code = _run_headless(
                prompt, client, registry, cfg, yolo, info.n_ctx, trust_project_skills
            )
        else:
            _run_repl(
                client, registry, cfg, yolo, info.model_alias, info.n_ctx, trust_project_skills
            )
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
    trust_project_skills: bool = False,
) -> int:
    """Answer one question. The answer goes to stdout; activity and notices go to stderr.

    Permission requests are asked on stderr if stdin is a terminal; otherwise they are denied.
    The project's skills are never asked about: they load only with `--trust-project-skills`.

    Args:
        prompt: The question.
        client: The model client.
        registry: The tools.
        cfg: The configuration.
        yolo: Run tool calls without asking.
        n_ctx: The server's context size, for the usage line.
        trust_project_skills: Load the project's skills.

    Returns:
        The exit code (see `_exit_code_for`).
    """
    out = Console()
    err = Console(stderr=True)
    ask = _console_asker(err) if sys.stdin.isatty() else None
    renderer = Renderer(out=out, err=err, n_ctx=n_ctx)
    loader = _skill_loader(cfg, ask_trust=None, trust_flag=trust_project_skills)
    loaded = loader.load()
    _show_skill_problems(err, loaded)
    agent = _build_agent(
        client, registry, cfg, yolo, ask, renderer.handle, SkillRegistry(loaded.skills)
    )
    outcome = agent.run_turn(prompt)
    return _exit_code_for(outcome)


def _run_repl(
    client: LLMClient,
    registry: ToolRegistry,
    cfg: OccConfig,
    yolo: bool,
    model_alias: str,
    n_ctx: int,
    trust_project_skills: bool = False,
) -> None:
    """Run the interactive prompt until the user exits.

    Args:
        client: The model client.
        registry: The tools.
        cfg: The configuration.
        yolo: Run tool calls without asking.
        model_alias: The model name, for the banner.
        n_ctx: The server's context size, for the banner and the usage line.
        trust_project_skills: Load the project's skills without asking; nothing is remembered.
    """
    console = Console()
    renderer = Renderer(out=console, err=console, n_ctx=n_ctx)
    ask = _console_asker(console)
    if sys.stdin.isatty():
        session = make_prompt_session(_home_dir() / "history.txt")
        read_line: Callable[[], str] = lambda: session.prompt("> ")  # noqa: E731
        read_choice: Callable[[], str] = lambda: session.prompt("[y/o/n] ")  # noqa: E731
    else:
        # Piped input has no console for prompt_toolkit: read plain lines instead.
        read_line = lambda: console.input("> ")  # noqa: E731
        read_choice = lambda: console.input("[y/o/n] ")  # noqa: E731
    loader = _skill_loader(
        cfg,
        ask_trust=make_trust_asker(console, read_choice),
        trust_flag=trust_project_skills,
    )
    loaded = loader.load()
    _show_skill_problems(console, loaded)
    agent = _build_agent(
        client, registry, cfg, yolo, ask, renderer.handle, SkillRegistry(loaded.skills)
    )
    thinking = "on" if agent.thinking else "off"
    banner = f"occ {__version__} · {model_alias} · context {n_ctx:,} · thinking {thinking}"
    if len(agent.skills):
        banner += f" · skills {len(agent.skills)}"
    repl = Repl(
        agent=agent,
        console=console,
        read_line=read_line,
        banner=banner,
        skill_loader=loader,
        skill_issues=loaded.issues,
    )
    repl.run()


def _build_agent(
    client: LLMClient,
    registry: ToolRegistry,
    cfg: OccConfig,
    yolo: bool,
    ask: Callable[[PermissionRequest], Choice] | None,
    emit: Callable[[Event], None],
    skills: SkillRegistry | None = None,
) -> Agent:
    """Wire the agent together. The one place this happens; shared by headless and the REPL.

    The project root is the folder occ was started in. Its saved permissions live in
    .occ/permissions.json there; the audit log is ~/.occ/logs/tools.jsonl, one session id per run.

    Args:
        client: The model client.
        registry: The tools.
        cfg: The configuration.
        yolo: Run tool calls without asking.
        ask: The permission prompt, or None when there is no terminal.
        emit: Receives the agent's events (the renderer).
        skills: The session's skills; None or empty adds no skill tool and no index.

    Returns:
        The agent. A corrupt permissions file is reported through `emit` first.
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
        skills=skills,
    )


def _skill_loader(
    cfg: OccConfig, *, ask_trust: AskTrust | None, trust_flag: bool = False
) -> SkillLoader:
    """Set up the skill loader for this run: the project is the folder occ was started in.

    Args:
        cfg: The configuration (`skills`).
        ask_trust: The REPL's trust prompt, or None in headless mode.
        trust_flag: `--trust-project-skills`.

    Returns:
        The loader; trust answers are stored in ~/.occ/trusted_projects.json.
    """
    return SkillLoader(
        cfg.skills,
        project_root=Path.cwd().resolve(),
        trust=ProjectTrust(_home_dir() / "trusted_projects.json"),
        ask=ask_trust,
        trust_flag=trust_flag,
    )


def _show_skill_problems(console: Console, loaded: SkillsLoad) -> None:
    """Show the load's notices and skill issues once, in yellow (they are also logged).

    Args:
        console: Where to show them (stderr in headless mode).
        loaded: The result of loading the skills.
    """
    for notice in loaded.notices:
        console.print(notice, style="yellow", markup=False, highlight=False)
    for issue in loaded.issues:
        console.print(
            f"skill problem: {issue.path}: {issue.message}",
            style="yellow",
            markup=False,
            highlight=False,
        )


_SESSION_ID: str = new_session_id()


def _console_asker(console: Console) -> Callable[[PermissionRequest], Choice]:
    """Build a permission prompt on a console.

    Args:
        console: Where the prompt is shown and the answer is read.

    Returns:
        A function that asks about one request and returns the user's choice.
    """

    def ask(request: PermissionRequest) -> Choice:
        """Show the prompt for one request.

        Args:
            request: What to ask about.

        Returns:
            The user's choice.
        """
        return ask_permission(console, request, console.input)

    return ask


def _exit_code_for(outcome: TurnOutcome) -> int:
    """Map a turn's outcome to the process exit code.

    Args:
        outcome: The finished turn.

    Returns:
        0 for an answer, 130 for an interruption, 1 for anything that failed or stopped early.
    """
    if outcome.stop_reason == "answered":
        return EXIT_OK
    if outcome.stop_reason == "interrupted":
        return EXIT_INTERRUPTED
    return EXIT_ERROR


def _load_config(*, base_url: str | None, think: bool | None, err: Console) -> OccConfig:
    """Load the config: defaults, ~/.occ/config.toml, ./.occ/config.toml, then the options.

    Args:
        base_url: `--base-url`, or None.
        think: `--think`/`--no-think`, or None.
        err: Where a config error is printed.

    Returns:
        The validated configuration.

    Raises:
        typer.Exit: Code 1 after printing a config error.
    """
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
    """Find (and create) occ's folder in the home directory.

    Returns:
        ~/.occ, created private to the user (0700): it holds history, logs and possibly the API
        key.
    """
    path = Path.home() / ".occ"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def _log_file() -> Path:
    """Locate the diagnostic log.

    Returns:
        ~/.occ/logs/occ.log.
    """
    return _home_dir() / "logs" / "occ.log"


def _setup_logging() -> None:
    """Library code logs to ~/.occ/logs/occ.log (0600), never to the terminal."""
    log_file = _log_file()
    log_file.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    log_file.touch(mode=0o600, exist_ok=True)
    handler = logging.FileHandler(log_file, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.addHandler(handler)
    root.setLevel(logging.INFO)


def _configure_streams() -> None:
    """Write UTF-8 even when the locale is not UTF-8 (for example LANG=C in a container)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
