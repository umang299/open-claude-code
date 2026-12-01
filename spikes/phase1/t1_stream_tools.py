"""T1 spike: how llama-server streams tool calls, reports usage, renders history, and uses slots.

Answers the four T1 questions from the Phase 1 guide and saves the evidence to
spikes/phase1/results/:

  B1  Streaming: does `delta.tool_calls` arrive as fragments with `index`, `id`, `function.name`,
      and `arguments` split across chunks? Raw chunks for TC1 (one call) and TC4 (two calls) are
      saved verbatim.
  B2  Does `stream_options.include_usage` produce a final chunk with `usage`?
  B3  POST /apply-template with an assistant message that has `reasoning_content` and
      `tool_calls`, then a `tool` message. The rendered prompt is saved; three checks:
      (a) reasoning inside <think>...</think>, (b) the call as <function name=...>,
      (c) the result wrapped in <tool_response>.
  B4  /slots: context per slot. VRAM is read with nvidia-smi before and after a request.

Run from the repo root with the server running (scripts/start_server.ps1):
    .venv\\Scripts\\python.exe spikes\\phase1\\t1_stream_tools.py
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

BASE_URL: str = os.environ.get("OCC_BASE_URL", "http://127.0.0.1:8080")
MODEL: str = "MiniCPM5-2B"
RESULTS: Path = Path(__file__).resolve().parent / "results"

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
]

PROMPTS: dict[str, str] = {
    "TC1": "What's the weather in Paris?",
    "TC4": "What's the weather in Paris and in Tokyo?",
}


def save(name: str, data: Any) -> Path:
    """Write one evidence file as pretty JSON under spikes/phase1/results/."""
    RESULTS.mkdir(parents=True, exist_ok=True)
    path = RESULTS / f"{name}.json"
    payload = {
        "name": name,
        "saved_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "data": data,
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def vram_used_mib() -> int | None:
    """Whole-GPU memory in use, from nvidia-smi (includes the display, like Phase 0)."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout
        return int(out.strip().splitlines()[0])
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        return None


def stream_case(client: httpx.Client, prompt: str) -> dict[str, Any]:
    """Stream one request with tools; return every raw chunk plus the fragment analysis."""
    body = {
        "model": MODEL,
        "messages": [
            {"role": "system", "content": "You are a helpful assistant."},
            {"role": "user", "content": prompt},
        ],
        "tools": TOOLS,
        "stream": True,
        "stream_options": {"include_usage": True},
        "max_tokens": 1024,
        "temperature": 1.0,
        "top_p": 0.95,
        "min_p": 0.0,
    }
    raw_chunks: list[dict[str, Any]] = []
    raw_lines: list[str] = []
    with client.stream("POST", "/v1/chat/completions", json=body) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            raw_lines.append(line)
            if not line.startswith("data: "):
                continue
            payload = line[len("data: ") :]
            if payload.strip() == "[DONE]":
                break
            raw_chunks.append(json.loads(payload))

    per_index: dict[int, dict[str, Any]] = {}
    text_parts: list[str] = []
    reasoning_chunks = 0
    finish_reason: str | None = None
    usage: dict[str, Any] | None = None
    usage_chunk_is_last = False
    for position, chunk in enumerate(raw_chunks):
        if chunk.get("usage"):
            usage = chunk["usage"]
            usage_chunk_is_last = position == len(raw_chunks) - 1
        choices = chunk.get("choices") or []
        if not choices:
            continue
        choice = choices[0]
        if choice.get("finish_reason"):
            finish_reason = choice["finish_reason"]
        delta = choice.get("delta") or {}
        if delta.get("content"):
            text_parts.append(delta["content"])
        if delta.get("reasoning_content"):
            reasoning_chunks += 1
        for fragment in delta.get("tool_calls") or []:
            index = fragment.get("index")
            entry = per_index.setdefault(
                index,
                {
                    "fragments": 0,
                    "fragments_with_id": 0,
                    "names": [],
                    "ids": [],
                    "argument_fragments": 0,
                    "arguments": "",
                },
            )
            entry["fragments"] += 1
            if fragment.get("id"):
                entry["fragments_with_id"] += 1
                entry["ids"].append(fragment["id"])
            function = fragment.get("function") or {}
            if function.get("name"):
                entry["names"].append(function["name"])
            if function.get("arguments"):
                entry["argument_fragments"] += 1
                entry["arguments"] += function["arguments"]

    calls: list[dict[str, Any]] = []
    for index in sorted(per_index):
        entry = per_index[index]
        try:
            parsed: Any = json.loads(entry["arguments"])
            parse_ok = True
        except json.JSONDecodeError:
            parsed, parse_ok = None, False
        calls.append(
            {
                "index": index,
                "fragments": entry["fragments"],
                "argument_fragments": entry["argument_fragments"],
                "fragments_with_id": entry["fragments_with_id"],
                "name": entry["names"][0] if entry["names"] else None,
                "id": entry["ids"][0] if entry["ids"] else None,
                "arguments_joined": entry["arguments"],
                "arguments_parse_ok": parse_ok,
                "arguments_parsed": parsed,
            }
        )

    return {
        "prompt": prompt,
        "chunk_count": len(raw_chunks),
        "reasoning_chunks": reasoning_chunks,
        "content": "".join(text_parts),
        "finish_reason": finish_reason,
        "usage": usage,
        "usage_in_last_chunk": usage_chunk_is_last,
        "tool_calls": calls,
        "raw_sse_lines": raw_lines,
    }


def apply_template(client: httpx.Client) -> dict[str, Any]:
    """Render a history that has reasoning plus a tool call and its result (B3)."""
    tool_call = {
        "id": "call_spike0001",
        "type": "function",
        "function": {"name": "get_weather", "arguments": json.dumps({"city": "Paris"})},
    }
    messages = [
        {"role": "system", "content": "You are a helpful assistant."},
        {"role": "user", "content": "What's the weather in Paris?"},
        {
            "role": "assistant",
            "content": "",
            "reasoning_content": "The user wants Paris weather. I should call get_weather.",
            "tool_calls": [tool_call],
        },
        {
            "role": "tool",
            "tool_call_id": "call_spike0001",
            "content": json.dumps({"temp_c": 18, "sky": "cloudy"}),
        },
    ]
    body: dict[str, Any] = {"messages": messages, "tools": TOOLS}
    response = client.post("/apply-template", json=body)
    if response.status_code >= 400:
        # Some builds reject "tools" here; retry without it and record that.
        retry = client.post("/apply-template", json={"messages": messages})
        retry.raise_for_status()
        result = retry.json()
        result["_note"] = f"tools rejected with HTTP {response.status_code}; retried without"
    else:
        result = response.json()
    prompt: str = result.get("prompt", "")
    checks = {
        "a_reasoning_in_think_tags": "<think>" in prompt
        and "The user wants Paris weather" in prompt
        and "</think>" in prompt,
        "b_call_as_function_tag": '<function name="get_weather">' in prompt,
        "c_result_in_tool_response": "<tool_response>" in prompt and "cloudy" in prompt,
    }
    return {"prompt": prompt, "checks": checks, "raw": result}


def vram_peak_long_prompt(client: httpx.Client) -> dict[str, Any]:
    """B4, like-for-like with Phase 0 row B2: a ~4,100-token prompt and 300 generated tokens.

    Samples nvidia-smi on a background thread during the request and reports the peak, which is
    how the B2 figure of 3,259 MiB was measured.
    """
    import threading
    import time

    log_lines = [
        f"Line {i}: service=api status=ok latency_ms={(i * 37) % 900} region=eu-west"
        for i in range(200)
    ]
    prompt = "\n".join(log_lines) + "\nQuestion: summarise the log in two sentences."
    samples: list[int] = []
    stop = threading.Event()

    def sampler() -> None:
        while not stop.is_set():
            value = vram_used_mib()
            if value is not None:
                samples.append(value)
            time.sleep(0.2)

    thread = threading.Thread(target=sampler, daemon=True)
    thread.start()
    started = time.perf_counter()
    try:
        response = client.post(
            "/completion",
            json={
                "prompt": prompt,
                "n_predict": 300,
                "ignore_eos": True,
                "cache_prompt": False,
                "temperature": 1.0,
                "top_p": 0.95,
                "min_p": 0.0,
            },
        )
        response.raise_for_status()
        timings = response.json().get("timings", {})
    finally:
        stop.set()
        thread.join(timeout=5)
    return {
        "vram_peak_mib": max(samples) if samples else None,
        "samples": len(samples),
        "wall_s": round(time.perf_counter() - started, 2),
        "prompt_n": timings.get("prompt_n"),
        "predicted_n": timings.get("predicted_n"),
        "prompt_per_second": timings.get("prompt_per_second"),
        "predicted_per_second": timings.get("predicted_per_second"),
    }


def slot_info(client: httpx.Client) -> dict[str, Any]:
    """B4: slot count and context per slot, from /slots (falls back to /props)."""
    response = client.get("/slots")
    if response.status_code == 200:
        slots = response.json()
        return {
            "source": "/slots",
            "slots": slots,
            "total_slots": len(slots),
            "n_ctx_per_slot": slots[0].get("n_ctx"),
        }
    props = client.get("/props").json()
    return {
        "source": "/props",
        "total_slots": props.get("total_slots"),
        "n_ctx": props.get("default_generation_settings", {}).get("n_ctx"),
    }


def main() -> int:
    timeout = httpx.Timeout(connect=5.0, read=300.0, write=30.0, pool=5.0)
    summary: dict[str, Any] = {}
    with httpx.Client(base_url=BASE_URL, timeout=timeout) as client:
        try:
            client.get("/health").raise_for_status()
        except httpx.HTTPError as exc:
            print(f"ERROR: server not reachable at {BASE_URL}: {exc}", file=sys.stderr)
            return 1

        vram_idle = vram_used_mib()
        summary["b4_slots_before"] = slot_info(client)
        summary["b4_vram_idle_mib"] = vram_idle

        for case, prompt in PROMPTS.items():
            result = stream_case(client, prompt)
            save(f"t1_stream_{case}", result)
            summary[f"b1_{case}"] = {
                "chunk_count": result["chunk_count"],
                "reasoning_chunks": result["reasoning_chunks"],
                "finish_reason": result["finish_reason"],
                "usage": result["usage"],
                "usage_in_last_chunk": result["usage_in_last_chunk"],
                "calls": [
                    {
                        k: c[k]
                        for k in (
                            "index",
                            "fragments",
                            "argument_fragments",
                            "fragments_with_id",
                            "name",
                            "arguments_joined",
                            "arguments_parse_ok",
                        )
                    }
                    for c in result["tool_calls"]
                ],
            }
            print(
                f"[{case}] chunks={result['chunk_count']} "
                f"finish={result['finish_reason']} usage_last={result['usage_in_last_chunk']}"
            )
            for c in result["tool_calls"]:
                print(
                    f"    index {c['index']}: fragments={c['fragments']} "
                    f"arg_fragments={c['argument_fragments']} id={c['id']} "
                    f"name={c['name']} args={c['arguments_joined']!r}"
                )

        render = apply_template(client)
        save("t1_apply_template", render)
        summary["b3_checks"] = render["checks"]
        print("[B3] checks:", render["checks"])

        summary["b4_slots_after"] = slot_info(client)
        summary["b4_vram_after_requests_mib"] = vram_used_mib()
        summary["b4_long_prompt"] = vram_peak_long_prompt(client)
        print("[B4] long prompt:", summary["b4_long_prompt"])

    save("t1_summary", summary)
    print("[done] evidence in", RESULTS)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
