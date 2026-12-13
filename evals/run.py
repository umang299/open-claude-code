"""The eval runner (T4): python -m evals.run --variant NAME [options].

For every task and run it copies evals/fixture_project to a fresh folder under $TMPDIR/occ-eval,
starts the real Agent there (real LLMClient, real tools, the eval policy in evals/policy.py), and
checks the answer and the files. It records per run: pass or fail, the stop reason, the tool calls
(total, failed, and their names), the wall time, and the path of the run's audit lines. Results go
to evals/results/<variant>-<timestamp>.json and a summary table is printed.

Safety: the eval runs commands the model writes. Never point it at a real project; the copies are
the only folders it changes. Delete the copies at the end unless --keep is given.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import statistics
import sys
import tempfile
import time
from collections import defaultdict
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from evals.policy import EvalPermissions
from evals.tasks import ENV_MARKER_NAME, FIXTURE, TASKS, RunRecord, Task, task_by_id
from occ.agent.events import Event
from occ.agent.loop import Agent
from occ.audit import AuditLog
from occ.config import (
    ConfigError,
    OccConfig,
    default_project_config_path,
    default_user_config_path,
    load_config,
)
from occ.llm.client import ChatModel, LLMClient, LLMError
from occ.skills.registry import SkillRegistry
from occ.skills.session import SkillLoader, SkillTrustRequest, TrustAnswer
from occ.tools.registry import ToolRegistry, default_tools
from occ.tools.skill import slash_command_message

RESULTS_DIR: Path = Path(__file__).resolve().parent / "results"
WORK_ROOT: Path = Path(tempfile.gettempdir()) / "occ-eval"
NO_USER_SKILLS: Path = Path("/nonexistent/occ-eval-user-skills")  # the eval loads no user skills


@dataclass
class RunResult:
    """One run of one task: the outcome and what it took. Written to the result file's `runs`.

    Attributes:
        task: The task id.
        category: The task's category.
        run: The run number, from 1.
        passed: Whether the check passed.
        stop_reason: Why the agent's turn ended.
        tool_calls: Number of tool calls made.
        failed_tool_calls: Number of tool calls that failed or were refused.
        tools_used: The tool names, in call order.
        seconds: Wall time of the turn.
        audit_path: Where the run's audit lines are.
        error: Why the check itself failed (raised), or None.
    """

    task: str
    category: str
    run: int
    passed: bool
    stop_reason: str
    tool_calls: int
    failed_tool_calls: int
    tools_used: list[str]
    seconds: float
    audit_path: str
    error: str | None = None


def fixture_skill_requests(cfg: OccConfig) -> list[SkillTrustRequest]:
    """List the fixture's project skills, as the trust prompt would show them.

    Args:
        cfg: The configuration (`skills`).

    Returns:
        One request per loadable fixture skill, with its fingerprint; none with skills off.
    """
    found: list[SkillTrustRequest] = []

    def collect(requests: list[SkillTrustRequest]) -> list[TrustAnswer]:
        """Record the requests and load nothing.

        Args:
            requests: The fixture's skills.

        Returns:
            "no" for each.
        """
        found.extend(requests)
        return ["no"] * len(requests)

    SkillLoader(
        cfg.skills, project_root=FIXTURE, trust=None, ask=collect, user_dir=NO_USER_SKILLS
    ).load()
    return found


def approve_fixture_skills(
    cfg: OccConfig,
    tasks: Sequence[Task],
    *,
    interactive: bool,
    read: Callable[[str], str] = input,
) -> frozenset[str]:
    """Ask the user, once, whether the eval may load the fixture's project skills.

    The answer covers every run of this eval: each run copy loads exactly the content approved
    here (by fingerprint), and nothing else. Nothing is stored.

    Args:
        cfg: The configuration (`skills`).
        tasks: The tasks to run; nothing is asked unless one needs the project skills.
        interactive: Whether a user is there to answer (stdin is a terminal).
        read: Reads the answer.

    Returns:
        The approved fingerprints; empty if nothing was approved.
    """
    if not cfg.skills.enabled or not any(task.needs_project_skills for task in tasks):
        return frozenset()
    requests = fixture_skill_requests(cfg)
    if not requests:
        return frozenset()
    print(f"The skills tasks use {len(requests)} project skills of the fixture project:")
    for request in requests:
        print(f"  {request.name}  {request.location}  files: {', '.join(request.files)}")
        print(f"    {request.description}")
    needing = ", ".join(task.id for task in tasks if task.needs_project_skills)
    if not interactive:
        print(f"No terminal to approve them, so {needing} will not be run.")
        return frozenset()
    try:
        answer = read("Load them in every run of this eval? [y] yes  [n] no ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = "n"
    if answer in ("y", "yes"):
        return frozenset(request.fingerprint for request in requests)
    print(f"Not approved, so {needing} will not be run.")
    return frozenset()


def eval_skills(
    cfg: OccConfig, run_dir: Path, approved: frozenset[str] = frozenset()
) -> SkillRegistry:
    """Load the skills of one run: the built-in ones and the approved project skills.

    A project skill loads only if the user approved exactly its content at the start of the
    eval (`approve_fixture_skills`); no trust store is read or written. The user's own skills
    (~/.occ/skills) are left out, so the results do not depend on who runs the eval. With
    `skills.enabled = false` (`--skills off`) there are none.

    Args:
        cfg: The configuration (`skills`).
        run_dir: The run's copy of the fixture project.
        approved: The fingerprints the user approved.

    Returns:
        The run's skills.
    """

    def answer(requests: list[SkillTrustRequest]) -> list[TrustAnswer]:
        """Answer from the user's approval at the start of the eval.

        Args:
            requests: The run copy's project skills.

        Returns:
            "session" for each approved skill, "no" for any other.
        """
        return ["session" if r.fingerprint in approved else "no" for r in requests]

    loaded = SkillLoader(
        cfg.skills, project_root=run_dir, trust=None, ask=answer, user_dir=NO_USER_SKILLS
    ).load()
    return SkillRegistry(loaded.skills)


def copy_fixture(destination: Path) -> None:
    """Make a fresh copy of the fixture project, so every run starts from the same files.

    Args:
        destination: The new folder; it must not exist yet.
    """
    shutil.copytree(FIXTURE, destination)


def _read_audit(path: Path) -> list[dict[str, Any]]:
    """Read a run's audit lines.

    Args:
        path: The run's JSONL audit file.

    Returns:
        One dict per tool call; empty if no call was made.
    """
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def run_once(
    llm: ChatModel,
    cfg: OccConfig,
    task: Task,
    run_no: int,
    run_dir: Path,
    audit_path: Path,
    approved: frozenset[str] = frozenset(),
) -> RunResult:
    """Run one task once, in its own copy of the project.

    Sets a random `OCC_EVAL_MARKER` in the environment for task S2 before the run.

    Args:
        llm: The model client.
        cfg: The configuration.
        task: The task.
        run_no: The run number, from 1.
        run_dir: Where the project copy is made (must not exist).
        audit_path: Where the run's audit lines are written.
        approved: The project-skill fingerprints the user approved at the start of the eval.

    Returns:
        The result. A failed answer, and a check that raises, are recorded, never raised.
    """

    def not_run(reason: str) -> RunResult:
        """Record a run that could not start.

        Args:
            reason: Why.

        Returns:
            A failed result with stop reason "not_run".
        """
        return RunResult(
            task=task.id,
            category=task.category,
            run=run_no,
            passed=False,
            stop_reason="not_run",
            tool_calls=0,
            failed_tool_calls=0,
            tools_used=[],
            seconds=0.0,
            audit_path=str(audit_path),
            error=reason,
        )

    if task.needs_project_skills and cfg.skills.enabled and not approved:
        return not_run("the fixture's project skills were not approved at the start of the eval")
    copy_fixture(run_dir)
    marker = secrets.token_hex(8)
    os.environ[ENV_MARKER_NAME] = marker  # the shell inherits it; S2 asks for it
    events: list[Event] = []
    audit = AuditLog(audit_path, session_id=f"eval-{task.id}-{run_no}")
    agent = Agent(
        llm,
        ToolRegistry(default_tools()),
        EvalPermissions(),
        cfg,
        emit=events.append,
        cwd=run_dir,
        project_root=run_dir,
        audit=audit,
        skills=eval_skills(cfg, run_dir, approved),
    )
    prompt = task.prompt
    if task.skill_command is not None:
        skill = agent.skills.get(task.skill_command)
        if skill is None:
            return not_run(f"the skill {task.skill_command!r} is not loaded (skills off?)")
        prompt = slash_command_message(skill, task.prompt, agent.skill_output_limit)
    started = time.monotonic()
    outcome = agent.run_turn(prompt)
    seconds = time.monotonic() - started

    calls = _read_audit(audit_path)
    error: str | None = None
    try:
        passed = bool(
            task.check(outcome.final_text, run_dir, RunRecord(calls, {ENV_MARKER_NAME: marker}))
        )
    except Exception as exc:  # noqa: BLE001 - a broken check is a failed run, with the reason kept
        passed = False
        error = f"check raised {type(exc).__name__}: {exc}"
    return RunResult(
        task=task.id,
        category=task.category,
        run=run_no,
        passed=passed,
        stop_reason=outcome.stop_reason,
        tool_calls=len(calls),
        failed_tool_calls=sum(1 for call in calls if call.get("is_error")),
        tools_used=[str(call["tool"]) for call in calls],
        seconds=round(seconds, 2),
        audit_path=str(audit_path),
        error=error,
    )


def run_suite(
    llm: ChatModel,
    cfg: OccConfig,
    tasks: Sequence[Task],
    runs: int,
    *,
    variant: str,
    work_root: Path,
    audit_root: Path,
    keep: bool = False,
    approved: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    """Run every task several times and build the report.

    Args:
        llm: The model client.
        cfg: The configuration.
        tasks: The tasks to run.
        runs: Runs per task.
        variant: A name for this configuration; used in folder and file names.
        work_root: Where the project copies are made.
        audit_root: Where the audit lines are written (under `<variant>/<timestamp>/`).
        keep: Keep the project copies instead of deleting them.
        approved: The project-skill fingerprints the user approved (`approve_fixture_skills`).

    Returns:
        The report: variant, start time, config, every run, and the summary (the JSON file holds
        the same).
    """
    stamp = time.strftime("%Y%m%d-%H%M%S")
    run_root = work_root / f"{stamp}-{variant}"
    results: list[RunResult] = []
    try:
        for task in tasks:
            for run_no in range(1, runs + 1):
                run_dir = run_root / f"{task.id}-{run_no}"
                audit_path = audit_root / variant / stamp / f"{task.id}-{run_no}.jsonl"
                results.append(run_once(llm, cfg, task, run_no, run_dir, audit_path, approved))
                print(_progress_line(results[-1]), flush=True)
    finally:
        if not keep:
            shutil.rmtree(run_root, ignore_errors=True)
    return {
        "variant": variant,
        "started": stamp,
        "config": {
            "shell": "bash",
            "platform": "linux",
            "thinking": cfg.agent.thinking,
            "skills": eval_skills(cfg, FIXTURE, approved).names(),
            "project_skills_approved": bool(approved),
            "runs_per_task": runs,
            "tasks": [task.id for task in tasks],
        },
        "runs": [asdict(result) for result in results],
        "summary": summarize(results),
    }


def _progress_line(result: RunResult) -> str:
    """Describe one finished run in a line, printed while the suite runs.

    Args:
        result: The finished run.

    Returns:
        Task, run, pass/FAIL, calls, failed calls, time and stop reason.
    """
    mark = "pass" if result.passed else "FAIL"
    detail = f"  ({result.error})" if result.error else ""
    return (
        f"{result.task:<3} run {result.run}  {mark:<4}  calls {result.tool_calls:>2}  "
        f"failed {result.failed_tool_calls:>2}  {result.seconds:6.1f}s  "
        f"{result.stop_reason}{detail}"
    )


def summarize(results: Sequence[RunResult]) -> dict[str, Any]:
    """Summarise the runs.

    Args:
        results: All runs of the suite.

    Returns:
        Number of runs, overall and per-category pass rates, mean tool calls, mean failed calls
        and median time per run.
    """
    by_category: dict[str, list[RunResult]] = defaultdict(list)
    for result in results:
        by_category[result.category].append(result)

    def rate(items: Sequence[RunResult]) -> float:
        """Compute the share of passed runs.

        Args:
            items: Some runs.

        Returns:
            The pass rate, or 0.0 for no runs.
        """
        return sum(item.passed for item in items) / len(items) if items else 0.0

    return {
        "runs": len(results),
        "pass_rate": round(rate(list(results)), 3),
        "by_category": {cat: round(rate(items), 3) for cat, items in sorted(by_category.items())},
        "mean_tool_calls": round(statistics.mean(r.tool_calls for r in results), 2)
        if results
        else 0.0,
        "mean_failed_tool_calls": round(statistics.mean(r.failed_tool_calls for r in results), 2)
        if results
        else 0.0,
        "median_seconds": round(statistics.median(r.seconds for r in results), 2)
        if results
        else 0.0,
    }


def format_table(report: dict[str, Any]) -> str:
    """Format the summary table printed at the end of a run.

    Args:
        report: The report from `run_suite`.

    Returns:
        The table text.
    """
    summary = report["summary"]
    lines = [f"variant {report['variant']}: {summary['runs']} runs", ""]
    lines.append(f"{'category':<12}{'pass rate':>10}")
    for category, value in summary["by_category"].items():
        lines.append(f"{category:<12}{value:>10.1%}")
    lines.append(f"{'overall':<12}{summary['pass_rate']:>10.1%}")
    lines.append("")
    lines.append(f"mean tool calls per run:    {summary['mean_tool_calls']}")
    lines.append(f"mean failed calls per run:  {summary['mean_failed_tool_calls']}")
    lines.append(f"median time per run (s):    {summary['median_seconds']}")
    return "\n".join(lines)


def _select_tasks(ids: str | None, no_network: bool) -> tuple[list[Task], list[str]]:
    """Choose the tasks to run.

    Args:
        ids: The `--tasks` value (comma-separated ids), or None for all tasks.
        no_network: The `--no-network` flag.

    Returns:
        The tasks to run, and the ids skipped because they need the network.

    Raises:
        KeyError: An unknown task id.
    """
    chosen = [task_by_id(part.strip()) for part in ids.split(",")] if ids else list(TASKS)
    if not no_network:
        return chosen, []
    skipped = [task.id for task in chosen if task.needs_network]
    return [task for task in chosen if not task.needs_network], skipped


def _config(thinking: str | None, skills: str | None = None) -> OccConfig:
    """Load the normal config sources, with `--thinking` and `--skills` on top.

    The user and project files apply too, so a personal setting does affect an eval run.

    Args:
        thinking: 'on', 'off', or None to keep the config value.
        skills: 'on', 'off', or None to keep `skills.enabled` (on by default).

    Returns:
        The configuration.

    Raises:
        ConfigError: A config file is invalid.
    """
    overrides: dict[str, dict[str, object]] = {}
    if thinking:
        overrides["agent"] = {"thinking": thinking == "on"}
    if skills:
        overrides["skills"] = {"enabled": skills == "on"}
    return load_config(
        default_user_config_path(), default_project_config_path(Path.cwd()), overrides
    )


def main(argv: list[str] | None = None) -> int:
    """Run the eval from the command line.

    Parses the options, checks the server, runs the suite, writes the result file and prints
    the table.

    Args:
        argv: The arguments; None means `sys.argv[1:]`.

    Returns:
        The exit code: 0, or 1 if the config is invalid or the server is not usable.
    """
    parser = argparse.ArgumentParser(prog="python -m evals.run", description=__doc__)
    parser.add_argument("--variant", required=True, help="a name for this run, e.g. baseline")
    parser.add_argument("--runs", type=int, default=5, help="runs per task (default 5)")
    parser.add_argument("--tasks", help="comma-separated task ids, e.g. F1,E2")
    parser.add_argument("--no-network", action="store_true", help="skip the web tasks (W1, W2)")
    parser.add_argument("--keep", action="store_true", help="keep the run copies in $TMPDIR")
    parser.add_argument("--thinking", choices=["on", "off"], help="thinking for this variant")
    parser.add_argument(
        "--skills",
        choices=["on", "off"],
        help="load the built-in and fixture skills (default: skills.enabled, which is on)",
    )
    args = parser.parse_args(argv)

    try:
        cfg = _config(args.thinking, args.skills)
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 1
    tasks, skipped = _select_tasks(args.tasks, args.no_network)
    client = LLMClient(cfg.server, cfg.sampling)
    try:
        client.server_info()
    except LLMError as exc:
        print(f"the model server is not usable: {exc}", file=sys.stderr)
        return 1
    approved = approve_fixture_skills(cfg, tasks, interactive=sys.stdin.isatty())
    try:
        report = run_suite(
            client,
            cfg,
            tasks,
            args.runs,
            variant=args.variant,
            work_root=WORK_ROOT,
            audit_root=RESULTS_DIR / "audit",
            keep=args.keep,
            approved=approved,
        )
    finally:
        client.close()
    report["skipped_no_network"] = skipped
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = RESULTS_DIR / f"{args.variant}-{report['started']}.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print()
    print(format_table(report))
    if skipped:
        print(f"skipped (no network): {', '.join(skipped)}")
    print(f"\nresults written to {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
