"""Measure the token budget of the system prompt and the tool schemas (Phase 2, T3).

Run it with the model server up:
    .\\.venv\\Scripts\\python.exe scripts\\token_budget.py

It asks the running llama-server to tokenize (POST /tokenize), so the counts come from the
model's own tokenizer, not an estimate. Limits (T3): system prompt <= 350 tokens, all tool
schemas together <= 1,200 tokens.
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import httpx

from occ.agent.prompts import build_system_prompt
from occ.config import OccConfig
from occ.tools.registry import ToolRegistry, default_tools

PROMPT_LIMIT: int = 350
SCHEMA_LIMIT: int = 1200
BASE_URL: str = "http://127.0.0.1:8080"
TIMEOUT_S: float = 10.0


def count_tokens(client: httpx.Client, text: str) -> int:
    """Tokens in `text` according to the running model's own tokenizer (POST /tokenize)."""
    response = client.post(f"{BASE_URL}/tokenize", json={"content": text})
    response.raise_for_status()
    return len(response.json()["tokens"])


def main() -> int:
    """Measure the default system prompt and all tool schemas; return 1 if a limit is exceeded."""
    registry = ToolRegistry(default_tools(OccConfig().shell.kind))
    prompt = build_system_prompt(
        Path(r"D:\open-claude-code\evals\fixture_project"),
        date(2026, 11, 30),
        registry.names(),
        shell_kind=OccConfig().shell.kind,
    )
    schemas = json.dumps(registry.schemas())
    with httpx.Client(timeout=TIMEOUT_S) as client:
        try:
            prompt_tokens = count_tokens(client, prompt)
            schema_tokens = count_tokens(client, schemas)
        except httpx.HTTPError as exc:
            print(f"cannot reach the model server at {BASE_URL}: {exc}", file=sys.stderr)
            return 1
    print(f"system prompt: {prompt_tokens} tokens (limit {PROMPT_LIMIT})")
    print(
        f"tool schemas ({len(registry.names())} tools): {schema_tokens} tokens "
        f"(limit {SCHEMA_LIMIT})"
    )
    for tool in registry.schemas():
        size = count_tokens(httpx.Client(timeout=TIMEOUT_S), json.dumps(tool))
        print(f"  {tool['function']['name']:<12} {size:>4} tokens")
    ok = prompt_tokens <= PROMPT_LIMIT and schema_tokens <= SCHEMA_LIMIT
    print("within budget" if ok else "OVER BUDGET")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
