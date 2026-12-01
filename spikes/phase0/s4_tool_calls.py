"""T5 tool-calling investigation for MiniCPM5-2B behind llama-server.

For each test case (TC1..TC6) the script sends the same prompt N times (default 10), because the
model samples randomly at temperature 1.0 and we want a success rate, not one lucky result.

For every run it records:
  - whether llama-server filled message.tool_calls ("server_tool_calls"), or the raw
    <function name="..."> XML came back in message.content ("raw_xml"), or nothing usable;
  - whether the call is valid: right tool name, required arguments present, sensible values;
  - the full raw response.

TC6 is a round trip: it takes the tool call from TC1, sends back an assistant message with
tool_calls plus a tool result, and checks that the final answer uses 18 degrees C and "cloudy".

Results (summary table, raw responses, one raw example per format) go to
results/tool_calls.json.

Usage (from the repo root, with the server running):
    python spikes/phase0/s4_tool_calls.py                 # all cases, 10 runs each
    python spikes/phase0/s4_tool_calls.py --runs 2 --only TC1,TC6
"""

from __future__ import annotations

import argparse
import copy
import json
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(
    0, str(Path(__file__).resolve().parent)
)  # allow `import common` from any cwd

from common import MODEL_ALIAS, handle_errors, make_client, save_result

DEFAULT_RUNS: int = 10
MAX_TOKENS: int = 1024
FORMAT_SERVER: str = "server_tool_calls"
FORMAT_RAW: str = "raw_xml"
FORMAT_MALFORMED: str = "malformed_xml"
FORMAT_NONE: str = "none"

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "get_weather",
            "description": "Get current weather for a city.",
            "parameters": {
                "type": "object",
                "properties": {"city": {"type": "string", "description": "City name"}},
                "required": ["city"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Write text content to a file.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_command",
            "description": "Run a PowerShell command and return its output.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        },
    },
]

TOOL_RESULT_WEATHER: str = '{"temp_c": 18, "sky": "cloudy"}'
THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)
FUNCTION_RE = re.compile(r'<function\s+name="([^"]+)"\s*>(.*?)</function>', re.DOTALL)
PARAM_RE = re.compile(r'<param\s+name="([^"]+)"\s*>(.*?)</param>', re.DOTALL)
CDATA_RE = re.compile(r"^\s*<!\[CDATA\[(.*)\]\]>\s*$", re.DOTALL)


@dataclass
class ParsedCall:
    """One tool call, however it was produced."""

    name: str
    arguments: dict[str, Any]
    call_id: str = ""


@dataclass
class RunRecord:
    """Everything recorded about one request to the model."""

    case: str
    run: int
    fmt: str = FORMAT_NONE
    valid: bool = False
    notes: str = ""
    content: str = ""
    cdata_seen: bool = False
    server_calls: list[dict[str, Any]] = field(default_factory=list)
    parsed_calls: list[dict[str, Any]] = field(default_factory=list)
    error: str = ""
    response: dict[str, Any] = field(default_factory=dict)
    final_answer: str = ""


def build_messages(text: str) -> list[dict[str, Any]]:
    """Return the message list for a single user turn."""
    return [{"role": "user", "content": text}]


def strip_thinking(text: str) -> str:
    """Remove <think>...</think> blocks so XML parsing sees only the answer."""
    return THINK_RE.sub("", text)


def unwrap_cdata(value: str) -> str:
    """Return the inner text of a <![CDATA[...]]> wrapper, or the stripped value unchanged."""
    match = CDATA_RE.match(value)
    return match.group(1) if match else value.strip()


def parse_raw_xml(content: str) -> tuple[list[ParsedCall], bool, bool]:
    """Parse <function name="..."><param name="...">...</param></function> blocks.

    Returns (calls, cdata_seen, malformed). ``malformed`` is True when a <function tag appears
    but no complete block could be parsed.
    """
    body = strip_thinking(content)
    calls: list[ParsedCall] = []
    cdata_seen = "<![CDATA[" in body
    for name, inner in FUNCTION_RE.findall(body):
        args = {key: unwrap_cdata(val) for key, val in PARAM_RE.findall(inner)}
        calls.append(ParsedCall(name=name.strip(), arguments=args))
    malformed = "<function" in body and not calls
    return calls, cdata_seen, malformed


def parse_server_calls(tool_calls: list[dict[str, Any]]) -> list[ParsedCall]:
    """Convert OpenAI-style message.tool_calls into ParsedCall objects."""
    calls: list[ParsedCall] = []
    for item in tool_calls:
        fn = item.get("function", {})
        raw_args = fn.get("arguments", "{}")
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
        except json.JSONDecodeError:
            args = {"__unparseable__": raw_args}
        calls.append(
            ParsedCall(
                name=fn.get("name", ""), arguments=args, call_id=item.get("id", "")
            )
        )
    return calls


def post_chat(
    client: httpx.Client,
    messages: list[dict[str, Any]],
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """POST one non-streaming chat request with the three test tools and return the JSON.

    ``extra`` is merged into the request body (used by s5_thinking.py for chat_template_kwargs).
    """
    body: dict[str, Any] = {
        "model": MODEL_ALIAS,
        "messages": messages,
        "tools": TOOLS,
        "max_tokens": MAX_TOKENS,
    }
    if extra:
        body.update(extra)
    response = client.post("/v1/chat/completions", json=body)
    response.raise_for_status()
    return response.json()


def classify(
    message: dict[str, Any],
) -> tuple[str, list[ParsedCall], list[dict[str, Any]], bool, str]:
    """Return (format, calls, server_calls_raw, cdata_seen, content) for one model message."""
    server_raw = message.get("tool_calls") or []
    content = message.get("content") or ""
    if server_raw:
        return FORMAT_SERVER, parse_server_calls(server_raw), server_raw, False, content
    raw_calls, cdata_seen, malformed = parse_raw_xml(content)
    if raw_calls:
        return FORMAT_RAW, raw_calls, [], cdata_seen, content
    if malformed:
        return FORMAT_MALFORMED, [], [], cdata_seen, content
    return FORMAT_NONE, [], [], cdata_seen, content


def validate(case: str, calls: list[ParsedCall], content: str) -> tuple[bool, str]:
    """Apply the per-case validity rules from the Phase 0 guide. Returns (valid, notes)."""
    names = [c.name for c in calls]
    if case == "TC1":
        ok = (
            len(calls) == 1
            and names == ["get_weather"]
            and "paris" in str(calls[0].arguments.get("city", "")).lower()
        )
        return ok, f"calls={names}"
    if case == "TC2":
        if len(calls) != 1 or names != ["write_file"]:
            return False, f"calls={names}"
        args = calls[0].arguments
        text = str(args.get("content", ""))
        ok = (
            bool(args.get("path"))
            and "print" in text.lower()
            and "hello" in text.lower()
        )
        return (
            ok,
            f"path={args.get('path')!r} multiline={chr(10) in text} len={len(text)}",
        )
    if case == "TC3":
        if len(calls) != 1 or names != ["run_command"]:
            return False, f"calls={names}"
        command = str(calls[0].arguments.get("command", ""))
        ok = bool(
            re.search(r"Get-ChildItem|\bgci\b|\bls\b|\bdir\b", command, re.IGNORECASE)
        )
        return ok, f"command={command!r}"
    if case == "TC4":
        cities = [
            str(c.arguments.get("city", "")).lower()
            for c in calls
            if c.name == "get_weather"
        ]
        both = any("paris" in c for c in cities) and any("tokyo" in c for c in cities)
        if both and len(calls) == 2:
            return True, "two calls in one reply"
        if (
            len(calls) == 1
            and names == ["get_weather"]
            and any(k in cities[0] for k in ("paris", "tokyo"))
        ):
            return (
                True,
                f"one call only (city={cities[0]!r}); the other city is expected on the next turn",
            )
        return False, f"calls={names} cities={cities}"
    if case == "TC5":
        ok = not calls and "paris" in content.lower()
        return ok, "no tool call" if not calls else f"unexpected calls={names}"
    return False, "unknown case"


def run_single_case(
    client: httpx.Client,
    case: str,
    run: int,
    text: str,
    extra: dict[str, Any] | None = None,
) -> RunRecord:
    """Send one prompt, classify the reply, and validate it."""
    record = RunRecord(case=case, run=run)
    try:
        data = post_chat(client, build_messages(text), extra)
    except httpx.HTTPStatusError as exc:
        record.error = f"HTTP {exc.response.status_code}: {exc.response.text[:300]}"
        record.notes = "request failed"
        return record
    record.response = data
    message = data["choices"][0]["message"]
    fmt, calls, server_raw, cdata_seen, content = classify(message)
    record.fmt = fmt
    record.cdata_seen = cdata_seen
    record.content = content
    record.server_calls = server_raw
    record.parsed_calls = [asdict(c) for c in calls]
    record.valid, record.notes = validate(case, calls, content)
    if fmt == FORMAT_NONE:
        record.notes = (
            f"{record.notes}; no tool call" if record.notes else "no tool call"
        )
    return record


def run_round_trip(client: httpx.Client, run: int, first: RunRecord) -> RunRecord:
    """TC6: send the TC1 tool call back with a result and check the final natural-language answer."""
    record = RunRecord(case="TC6", run=run)
    if not first.parsed_calls:
        record.notes = "no tool call from TC1 to round-trip"
        return record
    call = first.parsed_calls[0]
    call_id = call.get("call_id") or f"call_{run}"
    assistant_msg = {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": call_id,
                "type": "function",
                "function": {
                    "name": call["name"],
                    "arguments": json.dumps(call["arguments"]),
                },
            }
        ],
    }
    messages = build_messages("What's the weather in Paris?")
    messages.append(assistant_msg)
    messages.append(
        {"role": "tool", "tool_call_id": call_id, "content": TOOL_RESULT_WEATHER}
    )
    try:
        data = post_chat(client, messages)
    except httpx.HTTPStatusError as exc:
        record.error = f"HTTP {exc.response.status_code}: {exc.response.text[:300]}"
        record.notes = "round-trip request failed"
        return record
    record.response = data
    message = data["choices"][0]["message"]
    answer = strip_thinking(message.get("content") or "")
    record.final_answer = answer
    record.content = answer
    lower = answer.lower()
    record.fmt = FORMAT_NONE if not message.get("tool_calls") else FORMAT_SERVER
    record.valid = "18" in answer and "cloud" in lower
    record.notes = (
        "uses 18 and cloudy" if record.valid else "final answer missing 18 or cloudy"
    )
    return record


def summarise(case: str, records: list[RunRecord]) -> dict[str, Any]:
    """Aggregate the runs of one case into the numbers the findings report needs."""
    formats: dict[str, int] = {}
    for rec in records:
        formats[rec.fmt] = formats.get(rec.fmt, 0) + 1
    return {
        "case": case,
        "runs": len(records),
        "valid": sum(1 for r in records if r.valid),
        "server_parsed": sum(1 for r in records if r.fmt == FORMAT_SERVER),
        "raw_xml": sum(1 for r in records if r.fmt == FORMAT_RAW),
        "formats": formats,
        "errors": sum(1 for r in records if r.error),
        "sample_notes": sorted({r.notes for r in records if r.notes})[:4],
    }


def pick_raw_examples(records: list[RunRecord]) -> dict[str, Any]:
    """Keep the first verbatim example of each reply format, for the findings report."""
    examples: dict[str, Any] = {}
    for rec in records:
        if rec.fmt not in examples:
            examples[rec.fmt] = {
                "case": rec.case,
                "run": rec.run,
                "message_content": rec.content,
                "message_tool_calls": rec.server_calls,
            }
    return examples


def print_table(summaries: list[dict[str, Any]], runs: int) -> None:
    """Print the per-case table to the console."""
    print()
    print(
        f"{'case':<6}{'valid':>8}{'server-parsed':>16}{'raw-xml':>10}  formats / notes"
    )
    print("-" * 90)
    for s in summaries:
        fmts = ", ".join(f"{k}={v}" for k, v in s["formats"].items())
        print(
            f"{s['case']:<6}{s['valid']:>4}/{runs:<3}{s['server_parsed']:>12}/{runs:<3}"
            f"{s['raw_xml']:>6}/{runs:<3}  {fmts}"
        )
        for note in s["sample_notes"][:2]:
            print(f"{'':<6}  note: {note}")


def build_parser() -> argparse.ArgumentParser:
    """Command-line options for the tool-call investigation."""
    parser = argparse.ArgumentParser(
        description="T5 tool-calling investigation for MiniCPM5-2B."
    )
    parser.add_argument(
        "--runs", type=int, default=DEFAULT_RUNS, help="runs per test case"
    )
    parser.add_argument(
        "--only", default="", help="comma-separated cases to run, e.g. TC1,TC6"
    )
    return parser


@handle_errors
def main(argv: list[str] | None = None) -> int:
    """Run every selected test case N times, save results, print the summary table."""
    args = build_parser().parse_args(argv)
    wanted = {c.strip().upper() for c in args.only.split(",") if c.strip()} or {
        "TC1",
        "TC2",
        "TC3",
        "TC4",
        "TC5",
        "TC6",
    }
    prompts = {
        "TC1": "What's the weather in Paris?",
        "TC2": "Create hello.py containing a Python program that prints Hello and today's date.",
        "TC3": "List the files in the current folder.",
        "TC4": "What's the weather in Paris and in Tokyo?",
        "TC5": "What is the capital of France?",
    }
    all_records: dict[str, list[RunRecord]] = {}

    with make_client() as client:
        for case in ["TC1", "TC2", "TC3", "TC4", "TC5"]:
            if case not in wanted:
                continue
            records: list[RunRecord] = []
            for run in range(1, args.runs + 1):
                rec = run_single_case(client, case, run, prompts[case])
                records.append(rec)
                status = "ok " if rec.valid else "BAD"
                print(
                    f"{case} run {run:>2}: {status} fmt={rec.fmt:<18} {rec.notes or rec.error}"
                )
            all_records[case] = records

        if "TC6" in wanted:
            tc1_runs = all_records.get("TC1")
            if tc1_runs is None:
                tc1_runs = [
                    run_single_case(client, "TC1", r, prompts["TC1"])
                    for r in range(1, args.runs + 1)
                ]
                all_records["TC1"] = tc1_runs
            tc6: list[RunRecord] = []
            for run in range(1, args.runs + 1):
                rec = run_round_trip(client, run, copy.deepcopy(tc1_runs[run - 1]))
                tc6.append(rec)
                status = "ok " if rec.valid else "BAD"
                print(
                    f"TC6 run {run:>2}: {status} answer={rec.final_answer.strip()[:90]!r}"
                )
            all_records["TC6"] = tc6

    summaries = [summarise(case, recs) for case, recs in all_records.items()]
    print_table(summaries, args.runs)

    examples: dict[str, Any] = {}
    for case, recs in all_records.items():
        for fmt, ex in pick_raw_examples(recs).items():
            examples.setdefault(fmt, ex)

    path = save_result(
        "tool_calls",
        {
            "runs_per_case": args.runs,
            "tools": TOOLS,
            "summary": summaries,
            "raw_examples_by_format": examples,
            "runs": {
                case: [asdict(r) for r in recs] for case, recs in all_records.items()
            },
        },
    )
    print(f"\nSaved: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
