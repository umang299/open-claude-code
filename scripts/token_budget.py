"""Measure the token budget of the system prompt and the tool schemas (Phase 2, T3).

Run it with the model server up, from the repo root:
    .venv/bin/python scripts/token_budget.py

It asks the running llama-server to tokenize (POST /tokenize), so the counts come from the
model's own tokenizer, not an estimate. It reads the server address and the API key from the
normal occ config. Limits (T3): system prompt <= 350 tokens, all tool schemas together <= 1,200
tokens.

Attributes:
    PROMPT_LIMIT: The system prompt budget, in tokens.
    SCHEMA_LIMIT: The budget for all tool schemas together, in tokens.
    TIMEOUT_S: Request timeout.
    FIXTURE: The working directory used in the measured prompt.
"""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import httpx

from occ.agent.prompts import build_system_prompt
from occ.config import default_project_config_path, default_user_config_path, load_config
from occ.llm.client import read_api_key
from occ.tools.registry import ToolRegistry, default_tools

PROMPT_LIMIT: int = 350
SCHEMA_LIMIT: int = 1200
TIMEOUT_S: float = 10.0
FIXTURE: Path = Path(__file__).resolve().parents[1] / "evals" / "fixture_project"


def count_tokens(client: httpx.Client, text: str) -> int:
    """Count tokens with the running model's own tokenizer (POST /tokenize).

    Args:
        client: An HTTP client for the server (with the API key, if any).
        text: The text to count.

    Returns:
        The number of tokens.

    Raises:
        httpx.HTTPError: The server cannot be reached or refused the request.
    """
    response = client.post("/tokenize", json={"content": text})
    response.raise_for_status()
    return len(response.json()["tokens"])


def main() -> int:
    """Measure the default system prompt and all tool schemas, and print the counts.

    Returns:
        The exit code: 0 within budget, 1 if the server cannot be reached, 2 if a limit is
        exceeded.
    """
    cfg = load_config(default_user_config_path(), default_project_config_path(Path.cwd()), {})
    registry = ToolRegistry(default_tools())
    prompt = build_system_prompt(FIXTURE, date(2026, 11, 30), registry.names())
    schemas = json.dumps(registry.schemas())
    key = read_api_key(cfg.server)
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    with httpx.Client(base_url=cfg.server.base_url, headers=headers, timeout=TIMEOUT_S) as client:
        try:
            prompt_tokens = count_tokens(client, prompt)
            schema_tokens = count_tokens(client, schemas)
            per_tool = [
                (tool["function"]["name"], count_tokens(client, json.dumps(tool)))
                for tool in registry.schemas()
            ]
        except httpx.HTTPError as exc:
            print(f"cannot reach the model server at {cfg.server.base_url}: {exc}", file=sys.stderr)
            return 1
    print(f"system prompt: {prompt_tokens} tokens (limit {PROMPT_LIMIT})")
    print(
        f"tool schemas ({len(registry.names())} tools): {schema_tokens} tokens "
        f"(limit {SCHEMA_LIMIT})"
    )
    for name, size in per_tool:
        print(f"  {name:<12} {size:>4} tokens")
    ok = prompt_tokens <= PROMPT_LIMIT and schema_tokens <= SCHEMA_LIMIT
    print("within budget" if ok else "OVER BUDGET")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
