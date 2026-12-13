"""Measure the token budget of the system prompt, the skills section and the tool schemas.

Run it with the model server up, from the repo root:
    .venv/bin/python scripts/token_budget.py

It asks the running llama-server to tokenize (POST /tokenize), so the counts come from the
model's own tokenizer, not an estimate. It reads the server address and the API key from the
normal occ config.

Limits:
  - Phase 2 T3: the system prompt without skills <= 350 tokens; all tool schemas <= 1,200.
  - Phase 3 T3: the skills section with the two built-in skills <= 150 tokens; at the maximum
    (15 skills, descriptions of 160 characters) <= 900 tokens. A section's size is measured as
    the difference between the prompt with it and the prompt without it, so token boundaries
    at the join are counted correctly.

Attributes:
    PROMPT_LIMIT: The system prompt budget (no skills), in tokens.
    SCHEMA_LIMIT: The budget for all tool schemas together (the skill tool included), in tokens.
    BUILTIN_SECTION_LIMIT: The skills section with the built-in skills, in tokens.
    MAX_SECTION_LIMIT: The skills section at its maximum size, in tokens.
    TIMEOUT_S: Request timeout.
    FIXTURE: The working directory used in the measured prompt.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import httpx

from occ.agent.prompts import build_system_prompt
from occ.config import (
    SkillsConfig,
    default_project_config_path,
    default_user_config_path,
    load_config,
)
from occ.llm.client import read_api_key
from occ.skills import BUILTIN_SKILLS_DIR
from occ.skills.loader import discover_skills
from occ.skills.model import Skill
from occ.skills.registry import SkillRegistry
from occ.tools.registry import ToolRegistry, default_tools
from occ.tools.skill import SkillTool

PROMPT_LIMIT: int = 350
SCHEMA_LIMIT: int = 1200
BUILTIN_SECTION_LIMIT: int = 150
MAX_SECTION_LIMIT: int = 900
TIMEOUT_S: float = 10.0
FIXTURE: Path = Path(__file__).resolve().parents[1] / "evals" / "fixture_project"
_TODAY: date = date(2026, 11, 30)
# Realistic prose for the maximum case: real words tokenize like real descriptions do.
_FILLER: str = (
    "Prepare a detailed summary of the changes in the repository, grouped by area, with links "
    "to the files involved. Use when the user asks for a report, an overview of recent work, a "
    "changelog, or a short written explanation of what changed and why it matters."
)


@dataclass(frozen=True)
class BudgetTexts:
    """The texts the budget measures.

    Attributes:
        prompt: The system prompt without skills.
        builtin_prompt: The prompt with the built-in skills' section.
        max_prompt: The prompt with the largest possible skills section.
        schemas: Every tool schema, the skill tool included, as JSON.
        tools: Each tool's name and schema JSON.
        builtin_count: How many built-in skills there are.
    """

    prompt: str
    builtin_prompt: str
    max_prompt: str
    schemas: str
    tools: list[tuple[str, str]]
    builtin_count: int


def budget_texts(skills_cfg: SkillsConfig) -> BudgetTexts:
    """Build every text the budget measures (no server needed, so it can be tested).

    Args:
        skills_cfg: The index limits (`index_max_skills`, `index_max_desc_chars`).

    Returns:
        The texts.
    """
    builtin, _ = discover_skills(BUILTIN_SKILLS_DIR, Path("/nonexistent"), None)
    widest = [
        Skill(
            name=f"team-skill-number-{n:02d}",
            description=_FILLER,
            body="",
            folder=Path("/skills"),
            source="user",
            extra={},
        )
        for n in range(skills_cfg.index_max_skills)
    ]
    base = ToolRegistry(default_tools())
    with_skill = ToolRegistry([*base.tools(), SkillTool(SkillRegistry(builtin))])
    names = with_skill.names()

    def prompt(skills: list[Skill], tool_names: list[str]) -> str:
        """Build the measured prompt for some skills.

        Args:
            skills: The skills in the index.
            tool_names: The tools listed in the prompt.

        Returns:
            The prompt.
        """
        index = SkillRegistry(skills).index_text(
            skills_cfg.index_max_skills, skills_cfg.index_max_desc_chars
        )
        return build_system_prompt(FIXTURE, _TODAY, tool_names, skills_index=index)

    return BudgetTexts(
        prompt=prompt([], base.names()),
        builtin_prompt=prompt(builtin, names),
        max_prompt=prompt(widest, names),
        schemas=json.dumps(with_skill.schemas()),
        tools=[(tool["function"]["name"], json.dumps(tool)) for tool in with_skill.schemas()],
        builtin_count=len(builtin),
    )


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
    """Measure the prompt, the skills sections and the tool schemas, and print the counts.

    Returns:
        The exit code: 0 within budget, 1 if the server cannot be reached, 2 if a limit is
        exceeded.
    """
    cfg = load_config(default_user_config_path(), default_project_config_path(Path.cwd()), {})
    texts = budget_texts(cfg.skills)
    key = read_api_key(cfg.server)
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    with httpx.Client(base_url=cfg.server.base_url, headers=headers, timeout=TIMEOUT_S) as client:
        try:
            prompt_tokens = count_tokens(client, texts.prompt)
            builtin_tokens = count_tokens(client, texts.builtin_prompt) - prompt_tokens
            max_tokens = count_tokens(client, texts.max_prompt) - prompt_tokens
            schema_tokens = count_tokens(client, texts.schemas)
            per_tool = [(name, count_tokens(client, schema)) for name, schema in texts.tools]
        except httpx.HTTPError as exc:
            print(f"cannot reach the model server at {cfg.server.base_url}: {exc}", file=sys.stderr)
            return 1
    max_case = (
        f"{cfg.skills.index_max_skills} skills x {cfg.skills.index_max_desc_chars} characters"
    )
    rows = [
        ("system prompt, no skills", prompt_tokens, PROMPT_LIMIT),
        (f"skills section, {texts.builtin_count} built-in", builtin_tokens, BUILTIN_SECTION_LIMIT),
        (f"skills section, maximum ({max_case})", max_tokens, MAX_SECTION_LIMIT),
        (f"tool schemas ({len(texts.tools)} tools)", schema_tokens, SCHEMA_LIMIT),
    ]
    for label, tokens, limit in rows:
        mark = "ok" if tokens <= limit else "OVER"
        print(f"{label:<52} {tokens:>5} tokens  (limit {limit:>5})  {mark}")
    for name, size in per_tool:
        print(f"  {name:<12} {size:>4} tokens")
    ok = all(tokens <= limit for _, tokens, limit in rows)
    print("within budget" if ok else "OVER BUDGET")
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
