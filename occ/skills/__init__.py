"""Skills: loading SKILL.md files, project trust and the skill registry (Phase 3).

Attributes:
    BUILTIN_SKILLS_DIR: The skills shipped inside the occ package (occ/builtin_skills).
"""

from pathlib import Path

BUILTIN_SKILLS_DIR: Path = Path(__file__).resolve().parent.parent / "builtin_skills"
