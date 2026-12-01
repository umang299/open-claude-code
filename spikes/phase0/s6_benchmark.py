"""T7 benchmark for a running llama-server: speed, time to first token and VRAM.

For the server that is currently running it:
  1. Does one throwaway warm-up request (unless --no-warmup).
  2. Sends a SHORT prompt (about 100 tokens in) and a LONG prompt (about 4,000 tokens in, an
     agent-style big context). Both ask for about 300 tokens out, with "ignore_eos": true so the
     output length is fixed.
  3. Repeats each prompt --runs times (default 3). Each run is one non-streaming request (for the
     server's `timings`: prefill and generation tokens/s) and one streaming request (for time to
     first token, measured with time.perf_counter()).
  4. Samples VRAM with nvidia-smi after each request.
  5. Reads the newest server log in .local/logs/ (written by start_server.ps1) and reports whether
     all layers were offloaded to the GPU.
  6. Reports the MEDIAN of each metric and saves everything to results/bench_<label>.json.

Usage (from the repo root, with the server running):
    python spikes/phase0/s6_benchmark.py --label Q8_ctx16k_f16
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(
    0, str(Path(__file__).resolve().parent)
)  # allow `import common` from any cwd

from common import (
    BASE_URL,
    MODEL_ALIAS,
    die,
    handle_errors,
    make_client,
    save_result,
)

REPO_ROOT: Path = Path(__file__).resolve().parents[2]
LOG_DIR: Path = REPO_ROOT / ".local" / "logs"
MAX_TOKENS: int = 300
RUNS_DEFAULT: int = 3
OFFLOAD_RE = re.compile(
    r"offloaded\s+(\d+)\s*/\s*(\d+)\s+layers\s+to\s+GPU", re.IGNORECASE
)

SHORT_PROMPT: str = (
    "Context: a developer is keeping notes about a small command-line tool. The tool reads a "
    "folder, counts the files by extension, and prints a table. It is written in Python and uses "
    "only the standard library. The developer wants a clear explanation. "
    "Explain how a hash table works, in about 300 words."
)


def build_long_prompt(lines: int = 200) -> str:
    """Return a filler-heavy prompt of roughly 4,000 tokens followed by a question."""
    filler = "\n".join(
        f"Log line {i}: the service handled request {i * 7} in {12 + i % 50} ms with status 200."
        for i in range(1, lines + 1)
    )
    return (
        "Below is a long server log. Read it carefully.\n\n"
        f"{filler}\n\n"
        "Question: what was the status of the last log line, and in about 300 words, describe "
        "the typical latency you see in the log."
    )


def request_body(prompt: str, stream: bool) -> dict[str, Any]:
    """Build the chat request used for every measured call."""
    return {
        "model": MODEL_ALIAS,
        "messages": [{"role": "user", "content": prompt}],
        "max_tokens": MAX_TOKENS,
        "ignore_eos": True,
        # Without this the server reuses the prompt from the previous run and the prefill
        # numbers measure the cache, not the model (prompt_n drops to 1).
        "cache_prompt": False,
        "stream": stream,
    }


def vram_used_mib() -> int | None:
    """Return GPU memory in use (MiB) from nvidia-smi, or None if it cannot be read."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        ).stdout
    except (subprocess.SubprocessError, FileNotFoundError, OSError):
        return None
    first = out.strip().splitlines()[0] if out.strip() else ""
    return int(first) if first.isdigit() else None


def timed_completion(client: httpx.Client, prompt: str) -> dict[str, Any]:
    """Non-streaming request. Returns the timings block and the token counts."""
    response = client.post(
        "/v1/chat/completions", json=request_body(prompt, stream=False)
    )
    response.raise_for_status()
    data = response.json()
    timings = data.get("timings") or {}
    usage = data.get("usage") or {}
    return {
        "prompt_n": timings.get("prompt_n", usage.get("prompt_tokens")),
        "predicted_n": timings.get("predicted_n", usage.get("completion_tokens")),
        "prompt_per_second": timings.get("prompt_per_second"),
        "predicted_per_second": timings.get("predicted_per_second"),
        "timings": timings,
    }


def streamed_ttft(client: httpx.Client, prompt: str) -> dict[str, float | None]:
    """Streaming request. Returns time to first token and total time, in seconds."""
    first_at: float | None = None
    started = time.perf_counter()
    with client.stream(
        "POST", "/v1/chat/completions", json=request_body(prompt, stream=True)
    ) as response:
        response.raise_for_status()
        for line in response.iter_lines():
            if not line.startswith("data: "):
                continue
            payload = line[len("data: ") :].strip()
            if payload == "[DONE]":
                break
            event = json.loads(payload)
            choices = event.get("choices") or []
            delta = choices[0].get("delta", {}) if choices else {}
            if first_at is None and (
                delta.get("content") or delta.get("reasoning_content")
            ):
                first_at = time.perf_counter() - started
    return {"ttft_s": first_at, "total_s": time.perf_counter() - started}


def newest_log() -> Path | None:
    """Return the most recently written server log in .local/logs, if any."""
    if not LOG_DIR.exists():
        return None
    logs = sorted(LOG_DIR.glob("*.log"), key=lambda p: p.stat().st_mtime, reverse=True)
    return logs[0] if logs else None


def read_log_text(path: Path) -> str:
    """Read a server log whether it is UTF-8 (new) or UTF-16 (written by older Tee-Object runs)."""
    raw = path.read_bytes()
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    return raw.decode("utf-8-sig", errors="replace")


def offload_status(log_path: Path | None = None) -> dict[str, Any]:
    """Read the server log (given, or the newest one) and report layers offloaded to the GPU."""
    log = log_path or newest_log()
    if log is None:
        return {"log": None, "offloaded": None, "all_on_gpu": None}
    text = read_log_text(log)
    match = OFFLOAD_RE.search(text)
    if not match:
        return {"log": str(log), "offloaded": None, "all_on_gpu": None}
    done, total = int(match.group(1)), int(match.group(2))
    return {
        "log": str(log),
        "offloaded": f"{done}/{total}",
        "all_on_gpu": done == total,
    }


def median_of(values: list[float | None]) -> float | None:
    """Median of the non-None values, or None if there are none."""
    kept = [v for v in values if v is not None]
    return statistics.median(kept) if kept else None


def bench_prompt(
    client: httpx.Client, name: str, prompt: str, runs: int
) -> dict[str, Any]:
    """Run one prompt type `runs` times and return per-run rows plus medians."""
    rows: list[dict[str, Any]] = []
    for run in range(1, runs + 1):
        before = vram_used_mib()
        completion = timed_completion(client, prompt)
        streamed = streamed_ttft(client, prompt)
        after = vram_used_mib()
        row = {
            "run": run,
            "prompt_n": completion["prompt_n"],
            "predicted_n": completion["predicted_n"],
            "prefill_tps": completion["prompt_per_second"],
            "gen_tps": completion["predicted_per_second"],
            "ttft_s": streamed["ttft_s"],
            "stream_total_s": streamed["total_s"],
            "vram_before_mib": before,
            "vram_after_mib": after,
            "timings": completion["timings"],
        }
        rows.append(row)
        print(
            f"  {name} run {run}: prompt_n={row['prompt_n']} predicted_n={row['predicted_n']} "
            f"prefill={row['prefill_tps']} t/s gen={row['gen_tps']} t/s "
            f"ttft={row['ttft_s']} s vram={after} MiB"
        )
    return {
        "prompt": name,
        "runs": rows,
        "median_prompt_n": median_of([r["prompt_n"] for r in rows]),
        "median_predicted_n": median_of([r["predicted_n"] for r in rows]),
        "median_prefill_tps": median_of([r["prefill_tps"] for r in rows]),
        "median_gen_tps": median_of([r["gen_tps"] for r in rows]),
        "median_ttft_s": median_of([r["ttft_s"] for r in rows]),
        "max_vram_mib": max((r["vram_after_mib"] or 0) for r in rows),
    }


def build_parser() -> argparse.ArgumentParser:
    """Command-line options for the benchmark."""
    parser = argparse.ArgumentParser(
        description="T7 benchmark for a running llama-server."
    )
    parser.add_argument(
        "--label",
        required=True,
        help="short name for this configuration, e.g. Q8_ctx16k_f16 (used in the file name)",
    )
    parser.add_argument(
        "--runs",
        type=int,
        default=RUNS_DEFAULT,
        help="runs per prompt type (median is reported)",
    )
    parser.add_argument(
        "--no-warmup", action="store_true", help="skip the throwaway warm-up request"
    )
    parser.add_argument(
        "--note",
        default="",
        help="free text stored with the result, e.g. the start_server flags",
    )
    parser.add_argument(
        "--log",
        type=Path,
        default=None,
        help="server log to read for the layers-on-GPU check (default: newest in .local/logs)",
    )
    parser.add_argument(
        "--expect-ctx",
        type=int,
        default=None,
        help="refuse to benchmark unless the server reports this n_ctx (guards against a stale server)",
    )
    return parser


@handle_errors
def main(argv: list[str] | None = None) -> int:
    """Run the benchmark for the running server and save results/bench_<label>.json."""
    args = build_parser().parse_args(argv)
    label = re.sub(r"[^A-Za-z0-9_.-]+", "_", args.label)

    with make_client() as client:
        props = client.get("/props").json()
        n_ctx = props.get("default_generation_settings", {}).get("n_ctx")
        vram_idle = vram_used_mib()
        print(
            f"Benchmark '{label}' against {BASE_URL}  n_ctx={n_ctx}  vram_idle={vram_idle} MiB"
        )
        if args.expect_ctx is not None and n_ctx != args.expect_ctx:
            die(
                f"server reports n_ctx={n_ctx} but this row expects {args.expect_ctx}: "
                "the server on the port is not the one this row started. Nothing was saved."
            )

        if not args.no_warmup:
            print("Warm-up request (not measured) ...")
            timed_completion(client, SHORT_PROMPT)

        results = [
            bench_prompt(client, "short", SHORT_PROMPT, args.runs),
            bench_prompt(client, "long", build_long_prompt(), args.runs),
        ]

    offload = offload_status(args.log)
    print()
    print(
        f"Layers on GPU: {offload['offloaded']} (all_on_gpu={offload['all_on_gpu']})  log={offload['log']}"
    )
    for r in results:
        print(
            f"{r['prompt']:>6}: prompt_n={r['median_prompt_n']} "
            f"prefill={r['median_prefill_tps']} t/s gen={r['median_gen_tps']} t/s "
            f"ttft={r['median_ttft_s']} s max_vram={r['max_vram_mib']} MiB"
        )

    path = save_result(
        f"bench_{label}",
        {
            "label": label,
            "note": args.note,
            "n_ctx": n_ctx,
            "max_tokens": MAX_TOKENS,
            "runs_per_prompt": args.runs,
            "vram_idle_mib": vram_idle,
            "layers": offload,
            "results": results,
        },
    )
    print(f"Saved: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
