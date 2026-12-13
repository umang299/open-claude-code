"""Find and parse skills: SKILL.md files in the built-in, user and project skill folders.

A skill is a **direct child folder** of a skills folder that contains a file named `SKILL.md`;
deeper folders are not searched. The file starts with a `---` line, and the YAML frontmatter
ends at the next `---` line. It is parsed with `yaml.safe_load` only (`yaml.load` can run code).

Nothing here raises for a bad skill: every problem becomes a `SkillIssue` that names the file,
so one broken skill never stops occ from starting. Rules: plans/phase-3-intern-guide.md, 3.2.

Attributes:
    SKILL_FILE: The file name that makes a folder a skill.
    MAX_BODY_CHARS: Above this, a body still loads, with an issue (the skill tool cuts it).
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from pathlib import Path
from typing import Any

import yaml

from occ.skills.model import (
    BUILTIN_COMMANDS,
    NAME_PATTERN,
    Skill,
    SkillIssue,
    SkillSource,
)

log = logging.getLogger(__name__)

SKILL_FILE: str = "SKILL.md"
MAX_BODY_CHARS: int = 20_000
_FENCE: str = "---"


def parse_skill_file(path: Path, source: SkillSource) -> Skill | SkillIssue:
    """Read and parse one SKILL.md file.

    Checks only what the file itself says: the frontmatter, and a valid `name` and
    `description`. The checks that need the folder or the other skills (name differs from the
    folder, a long body, a clash, a built-in command's name) are in `discover_skills`.

    Args:
        path: The SKILL.md file.
        source: Where it comes from; stored in the skill.

    Returns:
        The skill, or an issue saying why the file cannot be used.
    """
    try:
        raw = path.read_bytes()
    except OSError as exc:
        return SkillIssue(path, f"cannot read the file: {exc.strerror or exc}")
    try:
        text = raw.decode("utf-8-sig")  # a byte-order mark at the start is fine
    except UnicodeDecodeError as exc:
        return SkillIssue(path, f"not valid UTF-8 (byte {exc.start}); save it as UTF-8")
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    split = _split_frontmatter(text)
    if isinstance(split, str):
        return SkillIssue(path, split)
    frontmatter, body = split

    try:
        data = yaml.safe_load(frontmatter)
    except yaml.YAMLError as exc:
        return SkillIssue(path, f"the frontmatter is not valid YAML: {_first_line(exc)}")
    if not isinstance(data, dict):
        return SkillIssue(path, "the frontmatter must be a mapping with 'name' and 'description'")

    name = data.get("name")
    description = data.get("description")
    if not isinstance(name, str) or not name.strip():
        return SkillIssue(path, "the frontmatter needs 'name' (text)")
    if not isinstance(description, str) or not description.strip():
        return SkillIssue(path, "the frontmatter needs 'description' (text)")
    name = name.strip()
    if NAME_PATTERN.match(name) is None:
        return SkillIssue(
            path,
            f"invalid name {name!r}: use 1-64 lowercase letters, digits and hyphens, "
            "starting with a letter or digit",
        )
    extra: dict[str, Any] = {
        str(key): value for key, value in data.items() if key not in ("name", "description")
    }
    return Skill(
        name=name,
        description=description.strip(),
        body=body.strip("\n").rstrip(),
        folder=path.parent.resolve(),
        source=source,
        extra=extra,
    )


def scan_skills_dir(
    directory: Path, source: SkillSource, only: Collection[str] | None = None
) -> tuple[list[Skill], list[SkillIssue]]:
    """Parse every skill directly inside one skills folder.

    Args:
        directory: A skills folder, such as ~/.occ/skills. A missing folder has no skills.
        source: The source of every skill in it.
        only: Read only these skill folders (by folder name), or None for all of them.

    Returns:
        The skills in folder-name order, and the issues. A skill whose name differs from its
        folder still loads, with an issue (Claude Code names skills by the frontmatter).
    """
    if not directory.is_dir():
        return [], []
    try:
        children = sorted(directory.iterdir(), key=lambda child: child.name)
    except OSError as exc:
        return [], [SkillIssue(directory, f"cannot list the folder: {exc.strerror or exc}")]
    skills: list[Skill] = []
    issues: list[SkillIssue] = []
    for child in children:
        if only is not None and child.name not in only:
            continue
        skill_file = child / SKILL_FILE
        if not child.is_dir() or not skill_file.is_file():
            continue
        parsed = parse_skill_file(skill_file, source)
        if isinstance(parsed, SkillIssue):
            issues.append(parsed)
            continue
        if parsed.name != child.name:
            issues.append(
                SkillIssue(
                    skill_file,
                    f"the name {parsed.name!r} differs from the folder name {child.name!r}; "
                    f"it is loaded as {parsed.name!r}",
                )
            )
        skills.append(parsed)
    return skills, issues


def discover_skills(
    builtin_dir: Path,
    user_dir: Path,
    project_dir: Path | None,
    project_only: Collection[str] | None = None,
) -> tuple[list[Skill], list[SkillIssue]]:
    """Load the skills of all three sources and resolve name clashes.

    Args:
        builtin_dir: The skills shipped with occ (occ/builtin_skills).
        user_dir: The user's skills (~/.occ/skills).
        project_dir: The project's skills (<project>/.occ/skills), or None when none of the
            project's skills are trusted for this session.
        project_only: The project skill folders the user trusts, or None for all of them. An
            untrusted project skill is not read at all, so it never hides another skill.

    Returns:
        The skills sorted by name, and every issue found. When the same name comes from several
        sources, project beats user beats built-in, and each hidden skill gets an issue.
    """
    sources: list[tuple[SkillSource, Path | None]] = [
        ("project", project_dir),
        ("user", user_dir),
        ("builtin", builtin_dir),
    ]
    chosen: dict[str, Skill] = {}
    issues: list[SkillIssue] = []
    for source, directory in sources:  # highest priority first
        if directory is None:
            continue
        only = project_only if source == "project" else None
        skills, found = scan_skills_dir(directory, source, only)
        issues.extend(found)
        for skill in skills:
            winner = chosen.get(skill.name)
            if winner is not None:
                issues.append(
                    SkillIssue(
                        skill.folder / SKILL_FILE,
                        f"the {skill.source} skill {skill.name!r} is hidden by the "
                        f"{winner.source} skill of the same name ({winner.folder})",
                    )
                )
                continue
            chosen[skill.name] = skill

    for skill in chosen.values():
        if len(skill.body) > MAX_BODY_CHARS:
            issues.append(
                SkillIssue(
                    skill.folder / SKILL_FILE,
                    f"the body is {len(skill.body):,} characters (more than "
                    f"{MAX_BODY_CHARS:,}); the model sees only its start",
                )
            )
        if skill.name in BUILTIN_COMMANDS:
            issues.append(
                SkillIssue(
                    skill.folder / SKILL_FILE,
                    f"/{skill.name} is a built-in command, so this skill cannot be run as "
                    f"/{skill.name}; the model can still use it",
                )
            )
    for issue in issues:
        log.warning("skill issue: %s: %s", issue.path, issue.message)
    return sorted(chosen.values(), key=lambda skill: skill.name), issues


def _split_frontmatter(text: str) -> tuple[str, str] | str:
    """Split a SKILL.md text into its frontmatter and its body.

    Args:
        text: The whole file, with Unix line endings.

    Returns:
        (frontmatter, body), or the reason the text has no usable frontmatter. Trailing spaces
        after a `---` fence are allowed: they are invisible in an editor.
    """
    lines = text.split("\n")
    if not lines or lines[0].rstrip() != _FENCE:
        return "no frontmatter: the file must start with a '---' line"
    for index in range(1, len(lines)):
        if lines[index].rstrip() == _FENCE:
            return "\n".join(lines[1:index]), "\n".join(lines[index + 1 :])
    return "the frontmatter is not closed: add a '---' line after it"


def _first_line(exc: yaml.YAMLError) -> str:
    """Shorten a YAML error to its first line, with the position when PyYAML gives one.

    Args:
        exc: The parse error.

    Returns:
        A one-line description.
    """
    mark = getattr(exc, "problem_mark", None)
    problem = getattr(exc, "problem", None) or str(exc).split("\n", 1)[0]
    if mark is not None:
        # +1 for the opening '---' line, which is not part of the YAML text.
        return f"{problem} (line {mark.line + 2})"
    return str(problem)
