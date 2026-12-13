"""SkillRegistry: a session's skills by name, and the short index for the system prompt.

Only the index (each skill's name and a shortened description) is always in context; a skill's
body is loaded on demand by the `skill` tool or `/<skill-name>`. Guide section 3.4.

Attributes:
    ELLIPSIS: Marks a shortened description.
"""

from __future__ import annotations

from occ.skills.model import SOURCE_ORDER, Skill

ELLIPSIS: str = "…"


class SkillRegistry:
    """The skills of one session. Names are unique."""

    def __init__(self, skills: list[Skill]) -> None:
        """Hold the skills.

        Args:
            skills: The loaded skills (from `discover_skills`, which already resolved clashes).

        Raises:
            ValueError: Two skills have the same name.
        """
        self._skills: dict[str, Skill] = {}
        for skill in skills:
            if skill.name in self._skills:
                raise ValueError(f"duplicate skill name: {skill.name!r}")
            self._skills[skill.name] = skill

    def __len__(self) -> int:
        """The number of skills."""
        return len(self._skills)

    def get(self, name: str) -> Skill | None:
        """Look up a skill by its exact name.

        Args:
            name: The skill name.

        Returns:
            The skill, or None.
        """
        return self._skills.get(name)

    def all(self) -> list[Skill]:
        """List the skills.

        Returns:
            Every skill, sorted by name.
        """
        return sorted(self._skills.values(), key=lambda skill: skill.name)

    def names(self) -> list[str]:
        """List the skill names.

        Returns:
            The names, sorted.
        """
        return sorted(self._skills)

    def index_text(self, max_skills: int, max_desc_chars: int) -> str:
        """Build the skills index for the system prompt: one line per skill.

        Args:
            max_skills: At most this many skills are listed: project ones first, then user,
                then built-in, each group alphabetical.
            max_desc_chars: Each description is shortened to this many characters on a word
                boundary, ending with "…".

        Returns:
            Lines like `- web-research: Research a topic…`, plus
            `(and N more; the user can list them with /skills)` when some are left out. An
            empty registry gives "".
        """
        if not self._skills:
            return ""
        ordered = sorted(
            self._skills.values(),
            key=lambda skill: (SOURCE_ORDER.index(skill.source), skill.name),
        )
        shown = ordered[: max(max_skills, 0)]
        lines = [f"- {skill.name}: {shorten(skill.description, max_desc_chars)}" for skill in shown]
        hidden = len(ordered) - len(shown)
        if hidden:
            lines.append(f"(and {hidden} more; the user can list them with /skills)")
        return "\n".join(lines)


def shorten(text: str, max_chars: int) -> str:
    """Shorten text to at most `max_chars` characters on a word boundary.

    Runs of whitespace (a description may span lines) become single spaces first.

    Args:
        text: The text.
        max_chars: The most characters returned, the "…" included.

    Returns:
        The text unchanged if it fits; otherwise its start, cut at the last space that leaves
        room for "…" (or mid-word if there is no such space), with trailing punctuation
        removed and "…" added.
    """
    flat = " ".join(text.split())
    if len(flat) <= max_chars:
        return flat
    if max_chars <= len(ELLIPSIS):
        return ELLIPSIS[:max_chars]
    room = max_chars - len(ELLIPSIS)
    cut = flat[: room + 1]  # one more character: is the cut itself on a space?
    space = cut.rfind(" ")
    head = cut[:space] if space > 0 else flat[:room]
    return head.rstrip(" ,;:.-") + ELLIPSIS
