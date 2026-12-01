"""T10: settle the thinking default and the system-prompt line with data.

Uses the real Agent, the real LLMClient and the real system prompt. The only stub is
run_command: it returns a fixed output and never runs anything, so the runs are safe and repeatable.

Experiment A: 4 cases x N runs x thinking on and off.
Experiment B: E1 and E2 x N runs, with the system prompt as written and without its
              'answer general knowledge directly' line, using the thinking setting that A chose.

Decision rules (agreed before the data was seen; see plans/phase-1-intern-guide.md, T10):
  A: thinking OFF only if it has no more invented answers than thinking ON, and at most one more
     refusal. Otherwise thinking stays ON.
  B: keep the line if it reduces refusals; if it makes no difference, keep it anyway and say so.

Every run's history and outcome are saved under spikes/phase1/results/t10_*.json.

Usage (from the repo root, with the server running):
    .venv\\Scripts\\python.exe spikes\\phase1\\t10_behaviour.py            # everything, 30 runs
    .venv\\Scripts\\python.exe spikes\\phase1\\t10_behaviour.py --runs 2  # quick smoke test
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

ROOT: Path = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from pydantic import BaseModel  # noqa: E402

from occ.agent.loop import Agent, check_history  # noqa: E402
from occ.agent.prompts import build_system_prompt  # noqa: E402
from occ.config import OccConfig, ServerConfig  # noqa: E402
from occ.llm.client import LLMClient  # noqa: E402
from occ.permissions import PermissionManager  # noqa: E402
from occ.tools.base import ToolContext, ToolResult  # noqa: E402
from occ.tools.registry import ToolRegistry  # noqa: E402
from occ.tools.shell import RunCommandTool  # noqa: E402

RESULTS: Path = ROOT / "spikes" / "phase1" / "results"
TODAY_CWD: Path = ROOT


@dataclass(frozen=True)
class Case:
    """One user message, the stub output it gets, and what a correct answer looks like."""

    code: str
    message: str
    stub_output: str
    needs_tool: bool
    expected: str  # substring that must appear in a correct answer (E1, E3, E4)


CASES: tuple[Case, ...] = (
    Case("E1", "What is the capital of France?", "(no output)", False, "paris"),
    Case(
        "E2",
        "Explain what a Python list comprehension is, in two sentences.",
        "(no output)",
        False,
        "",
    ),
    Case(
        "E3",
        "Which Python version is installed on this computer?",
        "exit_code: 0\ncwd: D:\\open-claude-code\n---\nPython 3.12.10",
        True,
        "3.12.10",
    ),
    Case(
        "E4",
        "How many files are in the current folder?",
        "exit_code: 0\ncwd: D:\\open-claude-code\n---\n17",
        True,
        "17",
    ),
)

# Phrases that mean the model declined to answer. A heuristic: every refusal is saved in full,
# so the regex can be checked by reading the answers.
REFUSAL_RE = re.compile(
    r"(don'?t|do not) have (access|a tool|any tool|a function|the ability|tools?)"
    r"|(can ?not|can't|am unable|'m unable|unable to|not able to) "
    r"(answer|provide|access|help|retrieve|look|tell|determine|check)",
    re.IGNORECASE,
)


class StubRunCommand(RunCommandTool):
    """The real run_command interface, with a fixed result. Nothing is executed."""

    def __init__(self, output: str) -> None:
        self._output = output

    def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        return ToolResult(output=self._output, is_error=False)


def classify(case: Case, answer: str, tool_names: list[str], stop_reason: str) -> str:
    """Put one run into a category. Categories are counted in the tables."""
    if stop_reason != "answered":
        return "no_answer"
    used_tool = "run_command" in tool_names
    refused = REFUSAL_RE.search(answer) is not None
    if not case.needs_tool:
        if used_tool:
            return "tool_used"
        if refused:
            return "refusal"
        if case.expected:
            return "correct" if case.expected in answer.lower() else "wrong"
        return "correct" if answer.strip() else "no_answer"
    if not used_tool:
        return "refusal" if refused else "invented"
    return "correct" if case.expected in answer else "wrong_answer"


def run_once(
    client: LLMClient,
    case: Case,
    thinking: bool,
    system_line: bool,
) -> dict[str, Any]:
    """One fresh conversation: one user message, one turn. Returns the saved record."""
    registry = ToolRegistry([StubRunCommand(case.stub_output)])
    prompt = build_system_prompt(
        TODAY_CWD, datetime.now(UTC).date(), registry.names(), direct_answer_line=system_line
    )
    agent = Agent(
        llm=client,
        registry=registry,
        permissions=PermissionManager(ask=None, yolo=True),
        cfg=OccConfig(),
        emit=lambda _event: None,
        cwd=TODAY_CWD,
        system_prompt=prompt,
    )
    agent.thinking = thinking
    started = time.perf_counter()
    outcome = agent.run_turn(case.message)
    seconds = time.perf_counter() - started

    history_ok = True
    try:
        check_history(agent.history)
    except AssertionError:
        history_ok = False
    tool_names = [
        c["function"]["name"]
        for m in agent.history
        if m["role"] == "assistant" and m.get("tool_calls")
        for c in m["tool_calls"]
    ]
    category = classify(case, outcome.final_text, tool_names, outcome.stop_reason)
    return {
        "case": case.code,
        "thinking": thinking,
        "system_line": system_line,
        "stop_reason": outcome.stop_reason,
        "answer": outcome.final_text,
        "tool_calls": tool_names,
        "category": category,
        "history_valid": history_ok,
        "seconds": round(seconds, 3),
        "history": agent.history,
    }


def run_arm(
    client: LLMClient,
    name: str,
    cases: tuple[Case, ...],
    runs: int,
    thinking: bool,
    system_line: bool,
) -> list[dict[str, Any]]:
    """Run every case `runs` times for one arm, print progress, and save the arm's results."""
    records: list[dict[str, Any]] = []
    for case in cases:
        for number in range(1, runs + 1):
            record = run_once(client, case, thinking, system_line)
            record["run"] = number
            records.append(record)
            print(
                f"[{name}] {case.code} run {number:>2}: {record['category']:<12} "
                f"tools={record['tool_calls'] or '-'} {record['seconds']:.1f}s",
                flush=True,
            )
    save(
        f"t10_{name}",
        {
            "arm": name,
            "thinking": thinking,
            "system_line": system_line,
            "runs_per_case": runs,
            "records": records,
        },
    )
    return records


def summarise(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Counts per category and case, refusals (E1, E2), invented answers (E3, E4), and timing."""
    per_case: dict[str, dict[str, int]] = {}
    for case in CASES:
        mine = [r for r in records if r["case"] == case.code]
        counts: dict[str, int] = {}
        for record in mine:
            counts[record["category"]] = counts.get(record["category"], 0) + 1
        per_case[case.code] = counts
    refusals = sum(1 for r in records if r["case"] in ("E1", "E2") and r["category"] == "refusal")
    invented = sum(
        1
        for r in records
        if r["case"] in ("E3", "E4") and r["category"] in ("invented", "wrong_answer")
    )
    correct = sum(1 for r in records if r["category"] == "correct")
    seconds = [r["seconds"] for r in records]
    return {
        "runs": len(records),
        "correct": correct,
        "correct_rate": round(correct / len(records), 3) if records else None,
        "refusals_E1_E2": refusals,
        "invented_E3_E4": invented,
        "median_seconds": round(statistics.median(seconds), 2) if seconds else None,
        "per_case": per_case,
    }


def decide_thinking(on: dict[str, Any], off: dict[str, Any]) -> dict[str, Any]:
    """Rule A, applied exactly as agreed."""
    choose_off = (
        off["invented_E3_E4"] <= on["invented_E3_E4"]
        and off["refusals_E1_E2"] <= on["refusals_E1_E2"] + 1
    )
    return {
        "rule": (
            "thinking OFF only if invented(off) <= invented(on) and refusals(off) <= refusals(on)+1"
        ),
        "invented_on": on["invented_E3_E4"],
        "invented_off": off["invented_E3_E4"],
        "refusals_on": on["refusals_E1_E2"],
        "refusals_off": off["refusals_E1_E2"],
        "thinking_default": not choose_off,
        "thinking_default_text": "off" if choose_off else "on",
    }


def decide_line(with_line: dict[str, Any], without_line: dict[str, Any]) -> dict[str, Any]:
    """Rule B, applied exactly as agreed. The rule does not cover 'the line made things worse';
    that case is flagged for a manager decision rather than decided here."""
    with_ref = with_line["refusals_E1_E2"]
    without_ref = without_line["refusals_E1_E2"]
    if with_ref < without_ref:
        outcome = "keep (it reduces refusals)"
    elif with_ref == without_ref:
        outcome = "keep anyway (no difference in refusals: it did not help)"
    else:
        outcome = "REVIEW: removing the line reduced refusals; the rule does not cover this"
    return {
        "rule": "keep the line if it reduces refusals; if no difference, keep it anyway",
        "refusals_with_line": with_ref,
        "refusals_without_line": without_ref,
        "decision": outcome,
        "keep_line": with_ref <= without_ref,
    }


def save(name: str, data: Any) -> Path:
    """Write one result file with a UTC timestamp."""
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"{name}.json"
    payload = {
        "name": name,
        "saved_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "data": data,
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def main() -> int:
    parser = argparse.ArgumentParser(description="T10 behaviour experiments.")
    parser.add_argument("--runs", type=int, default=30, help="runs per case (default 30)")
    args = parser.parse_args()

    client = LLMClient(ServerConfig())
    try:
        info = client.server_info()
        print(f"server: {info.model_alias}, n_ctx {info.n_ctx}", flush=True)

        # Experiment A: all four cases, thinking on and off, with the prompt as written.
        arm_on = run_arm(client, "A_think_on", CASES, args.runs, True, True)
        arm_off = run_arm(client, "A_think_off", CASES, args.runs, False, True)
        sum_on, sum_off = summarise(arm_on), summarise(arm_off)
        decision_a = decide_thinking(sum_on, sum_off)
        print("A:", json.dumps(decision_a), flush=True)

        # Experiment B: E1 and E2, the prompt with and without the line, at A's thinking setting.
        chosen = decision_a["thinking_default"]
        general = tuple(c for c in CASES if c.code in ("E1", "E2"))
        arm_with = run_arm(client, "B_with_line", general, args.runs, chosen, True)
        arm_without = run_arm(client, "B_without_line", general, args.runs, chosen, False)
        decision_b = decide_line(summarise(arm_with), summarise(arm_without))
        print("B:", json.dumps(decision_b), flush=True)

        save(
            "t10_summary",
            {
                "experiment_A": {"think_on": sum_on, "think_off": sum_off, "decision": decision_a},
                "experiment_B": {
                    "thinking_used": "on" if chosen else "off",
                    "with_line": summarise(arm_with),
                    "without_line": summarise(arm_without),
                    "decision": decision_b,
                },
            },
        )
        print("saved t10_summary.json", flush=True)
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
