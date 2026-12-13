"""The skill data types: a loaded skill, and a problem found while loading one.

A skill is a folder with a SKILL.md file in it: YAML frontmatter (`name`, `description`) and a
markdown body of instructions. The format is the one Claude Code and MiniCPM's published skills
use, so those load unchanged. Guide: plans/phase-3-intern-guide.md, section 3.1.

Attributes:
    SkillSource: Where a skill came from. On a name clash the order below is the priority.
    SOURCE_ORDER: The sources from highest to lowest priority: project, user, built-in.
    NAME_PATTERN: What a valid skill name looks like (lowercase letters, digits and hyphens).
    BUILTIN_COMMANDS: The REPL's own slash commands. A skill with one of these names still
        loads, but cannot be run as `/<name>`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

SkillSource = Literal["project", "user", "builtin"]

SOURCE_ORDER: tuple[SkillSource, ...] = ("project", "user", "builtin")
NAME_PATTERN: re.Pattern[str] = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
BUILTIN_COMMANDS: frozenset[str] = frozenset(
    {"help", "clear", "think", "exit", "permissions", "skills"}
)


@dataclass(frozen=True)
class Skill:
    """One loaded skill.

    Attributes:
        name: The skill's name from its frontmatter; matches `NAME_PATTERN`.
        description: When to use the skill: required, non-empty, the full text.
        body: The markdown after the frontmatter: the instructions the model follows.
        folder: The skill's folder, absolute. Scripts and files it mentions are relative to it.
        source: Where it was loaded from.
        extra: Every other frontmatter key, unchanged (for example `allowed-tools`). Kept, but
            not enforced (out of scope for Phase 3).
    """

    name: str
    description: str
    body: str
    folder: Path
    source: SkillSource
    extra: dict[str, Any]


@dataclass(frozen=True)
class SkillIssue:
    """A problem found while loading skills. It never stops occ from starting.

    Attributes:
        path: The file or folder the problem is about.
        message: What is wrong, in words the user can act on. Shown once at start-up (and by
            `/skills`), and logged.
    """

    path: Path
    message: str
