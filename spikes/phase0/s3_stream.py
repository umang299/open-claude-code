"""T4 smoke test 3: the same chat request as s2, streamed over server-sent events.

Streaming is how the CLI will talk to the model, so this is the realistic setting. The script:
  - sends the request with "stream": true,
  - reads the SSE lines (each starts with "data: ", the stream ends with "data: [DONE]"),
  - prints tokens as they arrive,
  - measures time to first token (TTFT) and total time with time.perf_counter().

Checks that the streamed text contains "391". Saves the timing numbers and every SSE event
to results/s3_stream.json.

Usage (from the repo root, with the server running):
    python spikes/phase0/s3_stream.py
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(
    0, str(Path(__file__).resolve().parent)
)  # allow `import common` from any cwd

from common import MODEL_ALIAS, handle_errors, make_client, report, save_result

EXPECTED_SUBSTRING: str = "391"
SSE_PREFIX: str = "data: "
SSE_DONE: str = "[DONE]"
MAX_TOKENS: int = 512


def build_request() -> dict[str, Any]:
    """Return the streaming chat request body (same prompt as s2_chat.py)."""
    return {
        "model": MODEL_ALIAS,
        "messages": [
            {"role": "system", "content": "You are a concise assistant."},
            {
                "role": "user",
                "content": "What is 17 * 23? Answer with just the number.",
            },
        ],
        "max_tokens": MAX_TOKENS,
        "stream": True,
    }


@handle_errors
def main() -> int:
    """Stream one completion, print it live, measure timings, save results. Returns exit code."""
    body = build_request()
    events: list[dict[str, Any]] = []
    pieces: list[str] = []
    first_token_at: float | None = None  # first visible content token
    first_any_at: float | None = None  # first token of any kind (reasoning or content)
    reasoning_pieces: list[str] = []
    chunk_count = 0

    with make_client() as client:
        started = time.perf_counter()
        with client.stream("POST", "/v1/chat/completions", json=body) as response:
            response.raise_for_status()
            for line in response.iter_lines():
                if not line.startswith(SSE_PREFIX):
                    continue  # blank keep-alive lines and comments
                payload = line[len(SSE_PREFIX) :].strip()
                if payload == SSE_DONE:
                    break
                event = json.loads(payload)
                events.append(event)
                delta = event.get("choices", [{}])[0].get("delta", {})
                reasoning = delta.get("reasoning_content") or ""
                if reasoning:
                    if first_any_at is None:
                        first_any_at = time.perf_counter()
                    reasoning_pieces.append(reasoning)
                text = delta.get("content") or ""
                if text:
                    now = time.perf_counter()
                    if first_any_at is None:
                        first_any_at = now
                    if first_token_at is None:
                        first_token_at = now
                    chunk_count += 1
                    pieces.append(text)
                    print(text, end="", flush=True)
        total_s = time.perf_counter() - started
    print()

    full_text = "".join(pieces)
    ttft_s = (first_token_at - started) if first_token_at is not None else None
    ttft_any_s = (first_any_at - started) if first_any_at is not None else None
    ok = EXPECTED_SUBSTRING in full_text

    print(
        f"time to first visible token : {ttft_s:.3f} s"
        if ttft_s is not None
        else "time to first visible token : n/a"
    )
    print(
        f"time to first token (any)   : {ttft_any_s:.3f} s"
        if ttft_any_s is not None
        else "time to first token (any)   : n/a"
    )
    print(f"total time                  : {total_s:.3f} s")
    print(
        f"content chunks              : {chunk_count}  reasoning chars: {len(''.join(reasoning_pieces))}"
    )
    report(
        ok,
        f"streamed text contains '{EXPECTED_SUBSTRING}'",
        f"text={full_text.strip()!r}",
    )

    path = save_result(
        "s3_stream",
        {
            "request": body,
            "time_to_first_visible_token_s": ttft_s,
            "time_to_first_any_token_s": ttft_any_s,
            "reasoning_text": "".join(reasoning_pieces),
            "total_time_s": total_s,
            "content_chunks": chunk_count,
            "full_text": full_text,
            "passed": ok,
            "events": events,
        },
    )
    print(f"Saved: {path}")
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
