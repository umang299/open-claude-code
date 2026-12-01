"""T5 companion: capture the model's RAW output, before llama-server parses any tool calls.

Why: s4_tool_calls.py sees only what llama-server returns. Here we render the same prompt
(tools included) with POST /apply-template, then send it to the native POST /completion
endpoint, which returns the model's text unparsed. This is the verbatim format Phase 1's
parser must handle.

Saves results/raw_output.json with the rendered prompt, the raw text and the stop reason for
each prompt, and prints the raw text.

Usage (from the repo root, with the server running):
    python spikes/phase0/s4b_raw_output.py --runs 2
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

sys.path.insert(
    0, str(Path(__file__).resolve().parent)
)  # allow `import common` from any cwd

from common import handle_errors, make_client, save_result
from s4_tool_calls import TOOLS

PROMPTS: dict[str, str] = {
    "TC1": "What's the weather in Paris?",
    "TC2": "Create hello.py containing a Python program that prints Hello and today's date.",
    "TC3": "List the files in the current folder.",
    "TC4": "What's the weather in Paris and in Tokyo?",
    "TC5": "What is the capital of France?",
}
MAX_PREDICT: int = 1024


def render_prompt(client: Any, text: str) -> str:
    """Return the chat-template-rendered prompt (tools included) for one user message."""
    response = client.post(
        "/apply-template",
        json={"messages": [{"role": "user", "content": text}], "tools": TOOLS},
    )
    response.raise_for_status()
    return str(response.json()["prompt"])


def raw_completion(client: Any, prompt: str) -> dict[str, Any]:
    """Generate from a rendered prompt with the native endpoint (no output parsing).

    The server's `content` string drops the tool-tag special tokens (<function ...>, <param ...>,
    </param>, </function>), so each generated token id is also detokenised on its own. The
    concatenation of those pieces is the verbatim output.
    """
    response = client.post(
        "/completion",
        json={
            "prompt": prompt,
            "n_predict": MAX_PREDICT,
            "cache_prompt": False,
            "return_tokens": True,
        },
    )
    response.raise_for_status()
    data = response.json()
    pieces: list[str] = []
    for token_id in data.get("tokens", []):
        piece = client.post("/detokenize", json={"tokens": [token_id]})
        piece.raise_for_status()
        pieces.append(str(piece.json()["content"]))
    data["verbatim_text"] = "".join(pieces)
    data["token_ids"] = data.get("tokens", [])
    return data


def build_parser() -> argparse.ArgumentParser:
    """Command-line options."""
    parser = argparse.ArgumentParser(
        description="Capture raw (unparsed) tool-call output."
    )
    parser.add_argument("--runs", type=int, default=2, help="samples per prompt")
    return parser


@handle_errors
def main(argv: list[str] | None = None) -> int:
    """Render each prompt, sample raw output, save and print it."""
    args = build_parser().parse_args(argv)
    samples: list[dict[str, Any]] = []
    with make_client() as client:
        for case, text in PROMPTS.items():
            prompt = render_prompt(client, text)
            for run in range(1, args.runs + 1):
                data = raw_completion(client, prompt)
                raw = str(data["verbatim_text"])
                samples.append(
                    {
                        "case": case,
                        "run": run,
                        "verbatim_text": raw,
                        "server_content_text": str(data.get("content", "")),
                        "token_ids": data["token_ids"],
                        "stop_type": data.get("stop_type"),
                        "tokens_predicted": data.get("tokens_predicted"),
                        "rendered_prompt_chars": len(prompt),
                    }
                )
                print(
                    f"===== {case} run {run} (stop={data.get('stop_type')}, "
                    f"tokens={data.get('tokens_predicted')})"
                )
                print(raw)
                print()

    path = save_result("raw_output", {"samples": samples})
    print(f"Saved: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
