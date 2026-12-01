"""T4 smoke test 2: one non-streaming chat completion, checked for the right answer.

Sends a fixed prompt (17 * 23) to POST /v1/chat/completions and checks that the reply contains
"391". Saves the full JSON response, including the `usage` and `timings` fields when the
server returns them (T7 uses the timings).

Usage (from the repo root, with the server running):
    python spikes/phase0/s2_chat.py
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

sys.path.insert(
    0, str(Path(__file__).resolve().parent)
)  # allow `import common` from any cwd

from common import MODEL_ALIAS, handle_errors, make_client, report, save_result

EXPECTED_SUBSTRING: str = "391"
MAX_TOKENS: int = 512


def build_request() -> dict[str, Any]:
    """Return the chat request body used by this test."""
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
    }


@handle_errors
def main() -> int:
    """Send the request, check the answer, and save the response. Returns the exit code."""
    body = build_request()
    with make_client() as client:
        response = client.post("/v1/chat/completions", json=body)
        response.raise_for_status()
        data = response.json()

    message = data["choices"][0]["message"]
    content = message.get("content") or ""
    ok = EXPECTED_SUBSTRING in content
    report(ok, f"reply contains '{EXPECTED_SUBSTRING}'", f"content={content.strip()!r}")
    print(f"usage   : {data.get('usage')}")
    print(f"timings : {data.get('timings')}")

    path = save_result(
        "s2_chat",
        {
            "request": body,
            "response": data,
            "passed": ok,
        },
    )
    print(f"Saved: {path}")
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
