"""T6 thinking mode for MiniCPM5-2B: how to toggle it, where its output goes, and what it costs.

Part A: the bat-and-ball question, sent with thinking on and off. For each run it records where
the reasoning appears (message.reasoning_content, or <think>...</think> inside content),
completion tokens, wall-clock time, and whether the answer ($0.05) is correct.

Part B: TC1 from the tool-calling test (the Paris weather call), 5 runs each with thinking on and
off. It answers "does thinking make tool calls more reliable, and is it worth the extra time?"

Thinking is toggled per request with   "chat_template_kwargs": {"enable_thinking": true|false}.

Results go to results/thinking.json and a summary table is printed.

Usage (from the repo root, with the server running):
    python spikes/phase0/s5_thinking.py
    python spikes/phase0/s5_thinking.py --runs 3 --tc1-runs 5
"""

from __future__ import annotations

import argparse
import re
import statistics
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

sys.path.insert(
    0, str(Path(__file__).resolve().parent)
)  # allow `import common` from any cwd

from common import handle_errors, make_client, save_result
from s4_tool_calls import TOOLS, run_single_case

BAT_QUESTION: str = (
    "A bat and a ball cost $1.10 in total. The bat costs $1.00 more than the ball. "
    "How much is the ball?"
)
TC1_PROMPT: str = "What's the weather in Paris?"
ANSWER_RE = re.compile(r"0?\.05\b|\b5 cents\b", re.IGNORECASE)
THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


def thinking_extra(enabled: bool) -> dict[str, Any]:
    """Return the request-body fragment that turns thinking on or off."""
    return {"chat_template_kwargs": {"enable_thinking": enabled}}


def run_bat_ball(client: Any, enabled: bool) -> dict[str, Any]:
    """Ask the bat-and-ball question once and describe where the reasoning appeared."""
    messages = [{"role": "user", "content": BAT_QUESTION}]
    started = time.perf_counter()
    data = post_chat_plain(client, messages, thinking_extra(enabled))
    elapsed = time.perf_counter() - started

    message = data["choices"][0]["message"]
    content = message.get("content") or ""
    reasoning_field = message.get("reasoning_content")
    think_inline = bool(THINK_RE.search(content)) or "<think>" in content
    visible = THINK_RE.sub("", content).strip()
    usage = data.get("usage", {})
    return {
        "enable_thinking": enabled,
        "reasoning_field_present": reasoning_field is not None,
        "reasoning_field_chars": len(reasoning_field or ""),
        "think_tags_in_content": think_inline,
        "content_chars": len(content),
        "visible_answer": visible,
        "correct": bool(ANSWER_RE.search(visible)),
        "completion_tokens": usage.get("completion_tokens"),
        "prompt_tokens": usage.get("prompt_tokens"),
        "total_time_s": round(elapsed, 3),
        "timings": data.get("timings"),
        "raw_response": data,
    }


def post_chat_plain(
    client: Any, messages: list[dict[str, Any]], extra: dict[str, Any]
) -> dict[str, Any]:
    """POST a chat request WITHOUT tools (bat-and-ball is a pure reasoning question)."""
    body: dict[str, Any] = {
        "model": "MiniCPM5-2B",
        "messages": messages,
        "max_tokens": 2048,
    }
    body.update(extra)
    response = client.post("/v1/chat/completions", json=body)
    response.raise_for_status()
    return response.json()


def reasoning_label(row: dict[str, Any]) -> str:
    """Describe where one response put its reasoning text."""
    places: list[str] = []
    if row["reasoning_field_present"]:
        places.append("reasoning_content field")
    if row["think_tags_in_content"]:
        places.append("<think> in content")
    return " + ".join(places) if places else "none seen"


def summarise_mode(enabled: bool, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Average the bat-and-ball rows for one mode."""
    tokens = [
        r["completion_tokens"] for r in rows if r["completion_tokens"] is not None
    ]
    return {
        "enable_thinking": enabled,
        "runs": len(rows),
        "correct": sum(1 for r in rows if r["correct"]),
        "median_completion_tokens": statistics.median(tokens) if tokens else None,
        "median_total_time_s": statistics.median(r["total_time_s"] for r in rows),
        "reasoning_location": sorted({reasoning_label(r) for r in rows}),
    }


def print_bat_summary(summaries: list[dict[str, Any]]) -> None:
    """Print the thinking on/off comparison for the bat-and-ball question."""
    print()
    print(
        f"{'thinking':<10}{'correct':>10}{'median tokens':>16}{'median time':>14}  reasoning location"
    )
    print("-" * 90)
    for s in summaries:
        mode = "on" if s["enable_thinking"] else "off"
        print(
            f"{mode:<10}{s['correct']:>5}/{s['runs']:<4}{s['median_completion_tokens']!s:>16}"
            f"{s['median_total_time_s']:>12.2f} s  {', '.join(s['reasoning_location'])}"
        )


def build_parser() -> argparse.ArgumentParser:
    """Command-line options for the thinking test."""
    parser = argparse.ArgumentParser(
        description="T6 thinking mode on/off for MiniCPM5-2B."
    )
    parser.add_argument(
        "--runs", type=int, default=3, help="bat-and-ball runs per mode"
    )
    parser.add_argument(
        "--tc1-runs", type=int, default=5, help="TC1 tool-call runs per mode"
    )
    return parser


@handle_errors
def main(argv: list[str] | None = None) -> int:
    """Run part A and part B, save results, print summaries."""
    args = build_parser().parse_args(argv)
    bat_rows: dict[bool, list[dict[str, Any]]] = {True: [], False: []}
    tc1_rows: dict[bool, list[dict[str, Any]]] = {True: [], False: []}

    with make_client() as client:
        print("Part A: bat-and-ball question")
        for enabled in (True, False):
            for run in range(1, args.runs + 1):
                row = run_bat_ball(client, enabled)
                bat_rows[enabled].append(row)
                mode = "on " if enabled else "off"
                print(
                    f"  thinking {mode} run {run}: correct={row['correct']} "
                    f"tokens={row['completion_tokens']} time={row['total_time_s']}s "
                    f"reasoning_field={row['reasoning_field_present']} "
                    f"think_tags={row['think_tags_in_content']}"
                )

        print("Part B: TC1 tool call with thinking on/off")
        for enabled in (True, False):
            for run in range(1, args.tc1_runs + 1):
                started = time.perf_counter()
                rec = run_single_case(
                    client, "TC1", run, TC1_PROMPT, thinking_extra(enabled)
                )
                elapsed = time.perf_counter() - started
                tokens = (rec.response.get("usage") or {}).get("completion_tokens")
                tc1_rows[enabled].append(
                    {
                        **asdict(rec),
                        "total_time_s": round(elapsed, 3),
                        "completion_tokens": tokens,
                    }
                )
                mode = "on " if enabled else "off"
                print(
                    f"  thinking {mode} TC1 run {run}: valid={rec.valid} fmt={rec.fmt} "
                    f"tokens={tokens} time={elapsed:.2f}s"
                )

    bat_summary = [summarise_mode(mode, rows) for mode, rows in bat_rows.items()]
    print_bat_summary(bat_summary)

    tc1_summary: list[dict[str, Any]] = []
    for enabled, rows in tc1_rows.items():
        tc1_summary.append(
            {
                "enable_thinking": enabled,
                "runs": len(rows),
                "valid": sum(1 for r in rows if r["valid"]),
                "median_completion_tokens": statistics.median(
                    [
                        r["completion_tokens"]
                        for r in rows
                        if r["completion_tokens"] is not None
                    ]
                    or [0]
                ),
                "median_total_time_s": statistics.median(
                    r["total_time_s"] for r in rows
                ),
            }
        )
    print()
    print("TC1 with thinking on/off:")
    for s in tc1_summary:
        mode = "on" if s["enable_thinking"] else "off"
        print(
            f"  thinking {mode}: valid {s['valid']}/{s['runs']}, "
            f"median tokens {s['median_completion_tokens']}, median time {s['median_total_time_s']:.2f} s"
        )

    path = save_result(
        "thinking",
        {
            "tools_used_in_part_b": [t["function"]["name"] for t in TOOLS],
            "bat_ball_summary": bat_summary,
            "bat_ball_runs": {str(k): v for k, v in bat_rows.items()},
            "tc1_summary": tc1_summary,
            "tc1_runs": {str(k): v for k, v in tc1_rows.items()},
        },
    )
    print(f"\nSaved: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
