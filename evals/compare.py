"""Compare an eval result with the baseline, and check the Phase 3 targets.

    .venv/bin/python -m evals.compare BASELINE.json RESULT.json

for example evals/results/linux-final-b-20261204-194024.json and the new skills-<stamp>.json.

Prints, per task, the passes in each file, then the targets agreed in the Phase 3 guide (T6):
  - SK1, SK2 and SK3 each pass at least 4 of 5 runs (80%);
  - SK4 passes every run;
  - the 16 Phase 2 tasks pass no more than 5 points below the baseline.

Attributes:
    SKILL_TARGETS: The least share of runs each skills task must pass.
    MAX_DROP_POINTS: How far the Phase 2 pass rate may fall below the baseline, in points.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from evals.tasks import TASKS

SKILL_TARGETS: dict[str, float] = {"SK1": 0.8, "SK2": 0.8, "SK3": 0.8, "SK4": 1.0}
MAX_DROP_POINTS: float = 5.0
_PHASE2_IDS: tuple[str, ...] = tuple(task.id for task in TASKS if task.category != "skills")


def per_task(report: dict[str, Any]) -> dict[str, tuple[int, int]]:
    """Count the passes of each task in a result file.

    Args:
        report: A result file's contents.

    Returns:
        Task id -> (runs passed, runs).
    """
    counts: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for run in report["runs"]:
        counts[run["task"]][0] += bool(run["passed"])
        counts[run["task"]][1] += 1
    return {task: (passed, total) for task, (passed, total) in counts.items()}


def _rate(counts: dict[str, tuple[int, int]], ids: tuple[str, ...]) -> float | None:
    """The pass rate over some tasks.

    Args:
        counts: Task id -> (passed, runs).
        ids: The tasks to include; tasks missing from `counts` are skipped.

    Returns:
        The share of passed runs, or None if none of the tasks ran.
    """
    passed = sum(counts[i][0] for i in ids if i in counts)
    total = sum(counts[i][1] for i in ids if i in counts)
    return passed / total if total else None


def compare(base: dict[str, Any], new: dict[str, Any]) -> tuple[list[str], bool]:
    """Build the comparison table and check the targets.

    Args:
        base: The baseline result file (e.g. linux-final-b).
        new: The result file to judge (e.g. skills).

    Returns:
        The lines to print, and whether every target is met.
    """
    old_counts, new_counts = per_task(base), per_task(new)
    lines = [f"{'task':<6}{base['variant']:>20}{new['variant']:>20}"]
    for task in [t.id for t in TASKS if t.id in old_counts or t.id in new_counts]:
        old = "{}/{}".format(*old_counts[task]) if task in old_counts else "-"
        cur = "{}/{}".format(*new_counts[task]) if task in new_counts else "-"
        lines.append(f"{task:<6}{old:>20}{cur:>20}")

    ok = True
    lines.append("")
    old_rate, new_rate = _rate(old_counts, _PHASE2_IDS), _rate(new_counts, _PHASE2_IDS)
    if old_rate is None or new_rate is None:
        lines.append("Phase 2 tasks: missing from one of the files (target not checked)")
        ok = False
    else:
        drop = (old_rate - new_rate) * 100
        met = drop <= MAX_DROP_POINTS
        ok &= met
        lines.append(
            f"Phase 2 tasks: {old_rate:.1%} -> {new_rate:.1%} "
            f"({-drop:+.1f} points; at most {MAX_DROP_POINTS:.0f} below)  "
            f"{'met' if met else 'MISSED'}"
        )
    for task, share in SKILL_TARGETS.items():
        if task not in new_counts:
            lines.append(f"{task}: not run  MISSED")
            ok = False
            continue
        passed, total = new_counts[task]
        met = passed >= share * total
        ok &= met
        need = "every run" if share == 1.0 else f"at least {share:.0%}"
        lines.append(f"{task}: {passed}/{total} ({need})  {'met' if met else 'MISSED'}")
    lines.append("")
    lines.append("all targets met" if ok else "TARGETS MISSED")
    return lines, ok


def main(argv: list[str] | None = None) -> int:
    """Compare two result files from the command line.

    Args:
        argv: The arguments; None means `sys.argv[1:]`.

    Returns:
        0 if every target is met, 2 if one is missed, 1 if a file cannot be read.
    """
    parser = argparse.ArgumentParser(prog="python -m evals.compare", description=__doc__)
    parser.add_argument("baseline", type=Path, help="the baseline result file")
    parser.add_argument("result", type=Path, help="the result file to judge")
    args = parser.parse_args(argv)
    try:
        base = json.loads(args.baseline.read_text(encoding="utf-8"))
        new = json.loads(args.result.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"cannot read a result file: {exc}", file=sys.stderr)
        return 1
    lines, ok = compare(base, new)
    print("\n".join(lines))
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
