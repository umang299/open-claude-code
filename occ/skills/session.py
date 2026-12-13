"""Loading a session's skills: the three sources, plus the trust decision for each project skill.

`SkillLoader.load()` is called once at start-up and again by `/skills reload`. Each of the
project's skills is decided on by itself (guide section 3.3, "Startup flow"), much like a tool
permission:

- **Trusted in this project** with the same fingerprint: it loads without asking.
- **Changed since it was trusted**: it is removed from the trusted skills at once, and the user
  is asked about it again. The other skills stay trusted.
- **REPL** (an `ask` callback is given): every skill that is new or changed is asked about.
  "project" stores its fingerprint, "session" loads it for this session only, "no" does not
  load it. The answer is remembered for the session, for that exact content, so
  `/skills reload` does not ask again unless the skill changed.
- **Headless** (no `ask`): project skills load only with `--trust-project-skills`
  (`trust_flag`), otherwise a notice says how many were skipped. The store is not consulted.
- **The eval runner** passes `trust_flag=True` and no store, so it never writes the store.

Attributes:
    TrustAnswer: The user's answer about one skill.
    AskTrust: The prompt: gets the skills to ask about, returns one answer for each.
    PROJECT_SKILLS_LABEL: How the project's skills folder is shown to the user.
    TRUST_FLAG: The command-line option that trusts the project's skills without asking.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from occ.config import SkillsConfig
from occ.skills import BUILTIN_SKILLS_DIR
from occ.skills.loader import SKILL_FILE, discover_skills, parse_skill_file
from occ.skills.model import Skill, SkillIssue
from occ.skills.trust import ProjectTrust, fingerprint_skill, project_skills_dir

log = logging.getLogger(__name__)

TrustAnswer = Literal["session", "project", "no"]

PROJECT_SKILLS_LABEL: str = ".occ/skills"
TRUST_FLAG: str = "--trust-project-skills"
_FILES_SHOWN: int = 10


@dataclass(frozen=True)
class SkillTrustRequest:
    """One project skill the user is asked about.

    Attributes:
        name: The skill's name.
        description: Its description, as the model would see it.
        location: Its folder, as shown to the user (".occ/skills/<folder>").
        files: The entries of its folder, "/" after a folder name.
        changed: Whether it was trusted before with different content.
    """

    name: str
    description: str
    location: str
    files: list[str]
    changed: bool


AskTrust = Callable[[list[SkillTrustRequest]], list[TrustAnswer]]


@dataclass(frozen=True)
class SkillsLoad:
    """The result of loading a session's skills.

    Attributes:
        skills: The loaded skills, sorted by name.
        issues: Problems with individual skill files (shown by `/skills` and at start-up).
        notices: Messages about the load as a whole, such as skipped project skills or an
            unreadable trust store.
        project_loaded: Whether any of the project's skills were loaded.
    """

    skills: list[Skill] = field(default_factory=list)
    issues: list[SkillIssue] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    project_loaded: bool = False


@dataclass(frozen=True)
class _Candidate:
    """A project skill folder whose SKILL.md loads, with its current fingerprint."""

    folder: str
    skill: Skill
    fingerprint: str


class SkillLoader:
    """Loads the skills of one session, asking about the project's skills when needed."""

    def __init__(
        self,
        cfg: SkillsConfig,
        *,
        project_root: Path,
        trust: ProjectTrust | None,
        ask: AskTrust | None,
        trust_flag: bool = False,
        builtin_dir: Path = BUILTIN_SKILLS_DIR,
        user_dir: Path | None = None,
    ) -> None:
        """Set up the loader. Nothing is read until `load()`.

        Args:
            cfg: The skills configuration.
            project_root: The project folder; its skills are in <project>/.occ/skills.
            trust: The trust store, or None to never read or write one (the eval runner).
            ask: The REPL's trust prompt, or None in headless mode.
            trust_flag: Load the project's skills without asking (`--trust-project-skills`).
            builtin_dir: The built-in skills; tests pass their own.
            user_dir: The user's skills; defaults to `cfg.user_dir`, with ~ expanded.
        """
        self._cfg = cfg
        self._project_root = project_root
        self._trust = trust
        self._ask = ask
        self._trust_flag = trust_flag
        self._builtin_dir = builtin_dir
        self._user_dir = user_dir if user_dir is not None else Path(cfg.user_dir).expanduser()
        # (folder, fingerprint) -> this session's answer, so a reload does not ask again.
        self._answers: dict[tuple[str, str], TrustAnswer] = {}

    def load(self) -> SkillsLoad:
        """Read every skills folder, deciding about each of the project's skills first.

        Returns:
            The skills, issues and notices. With `skills.enabled = false`, an empty load.
        """
        if not self._cfg.enabled:
            return SkillsLoad()
        notices: list[str] = []
        directory = project_skills_dir(self._project_root)
        allowed = self._project_decision(directory, notices)
        skills, issues = self._discover(directory, allowed)
        if allowed:
            # A file may have changed between the decision and the read: what was read must be
            # what the user agreed to. Drop the skills that changed; the next load asks again.
            now = {c.folder: c.fingerprint for c in _candidates(directory)}
            changed = sorted(folder for folder, fp in allowed.items() if now.get(folder) != fp)
            if changed:
                allowed = {k: v for k, v in allowed.items() if k not in changed}
                skills, issues = self._discover(directory, allowed)
                notices.append(
                    f"the project skill{'s' if len(changed) != 1 else ''} "
                    f"{', '.join(changed)} changed while loading, so "
                    f"{'they were' if len(changed) != 1 else 'it was'} not loaded; "
                    "run /skills reload to try again"
                )
        return SkillsLoad(skills, issues, notices, bool(allowed))

    def _discover(
        self, directory: Path, allowed: dict[str, str]
    ) -> tuple[list[Skill], list[SkillIssue]]:
        """Load all three sources, with only the allowed project skills.

        Args:
            directory: <project>/.occ/skills.
            allowed: The project skill folders to load.

        Returns:
            The skills and the issues, as `discover_skills` gives them.
        """
        return discover_skills(
            self._builtin_dir,
            self._user_dir,
            directory if allowed else None,
            set(allowed),
        )

    def _project_decision(self, directory: Path, notices: list[str]) -> dict[str, str]:
        """Decide which of the project's skills load this time.

        Args:
            directory: <project>/.occ/skills.
            notices: Receives any notice for the user.

        Returns:
            Folder name -> fingerprint, for each project skill that loads.
        """
        candidates = _candidates(directory)
        if not candidates:
            return {}
        if self._trust_flag:
            return {c.folder: c.fingerprint for c in candidates}
        if self._ask is None:
            count = len(candidates)
            notices.append(
                f"skipped {count} project skill{'s' if count != 1 else ''} in "
                f"{PROJECT_SKILLS_LABEL} (not trusted); use {TRUST_FLAG} to load "
                f"{'them' if count != 1 else 'it'}"
            )
            return {}

        stored: dict[str, str] = {}
        if self._trust is not None:
            stored = self._trust.trusted(self._project_root)
            if self._trust.problem is not None and self._trust.problem not in notices:
                notices.append(self._trust.problem)

        allowed: dict[str, str] = {}
        keep: dict[str, str] = {}  # what stays in the store for this project
        to_ask: list[_Candidate] = []
        for candidate in candidates:
            if stored.get(candidate.folder) == candidate.fingerprint:
                allowed[candidate.folder] = candidate.fingerprint
                keep[candidate.folder] = candidate.fingerprint
                continue
            answer = self._answers.get((candidate.folder, candidate.fingerprint))
            if answer is None:
                to_ask.append(candidate)
            else:
                self._apply(candidate, answer, allowed, keep)

        if to_ask:
            requests = [_request(c, changed=c.folder in stored) for c in to_ask]
            answers = self._ask(requests)
            for candidate, answer in zip(to_ask, answers, strict=True):
                self._answers[(candidate.folder, candidate.fingerprint)] = answer
                self._apply(candidate, answer, allowed, keep)

        if self._trust is not None and keep != stored:
            # Changed and removed skills leave the store; "project" answers join it.
            try:
                self._trust.set_trusted(self._project_root, keep)
            except OSError as exc:
                log.warning("could not save project trust: %s", exc)
                notices.append(
                    f"could not save the trusted skills ({exc}); the skills you allowed are "
                    "loaded for this session only"
                )
        return allowed

    @staticmethod
    def _apply(
        candidate: _Candidate,
        answer: TrustAnswer,
        allowed: dict[str, str],
        keep: dict[str, str],
    ) -> None:
        """Record one answer: load the skill, and store it if the answer was "project".

        Args:
            candidate: The skill.
            answer: The user's answer about it.
            allowed: Receives the skill if it loads.
            keep: Receives the skill if it is trusted in the project.
        """
        if answer in ("session", "project"):
            allowed[candidate.folder] = candidate.fingerprint
        if answer == "project":
            keep[candidate.folder] = candidate.fingerprint


def _candidates(directory: Path) -> list[_Candidate]:
    """Find the project's skill folders whose SKILL.md loads, each with its fingerprint.

    Folders with a SKILL.md that fails to parse are not candidates: there is nothing to load
    from them (their files still count in every skill's fingerprint, as shared files).

    Args:
        directory: <project>/.occ/skills.

    Returns:
        The candidates, in folder-name order.
    """
    if not directory.is_dir():
        return []
    try:
        children = sorted(directory.iterdir(), key=lambda child: child.name)
    except OSError:
        return []  # discover_skills reports the unreadable folder
    found: list[tuple[str, Skill]] = []
    for child in children:
        skill_file = child / SKILL_FILE
        if not child.is_dir() or not skill_file.is_file():
            continue
        parsed = parse_skill_file(skill_file, "project")
        if isinstance(parsed, Skill):
            found.append((child.name, parsed))
    folders = [folder for folder, _ in found]
    return [
        _Candidate(folder, skill, fingerprint_skill(directory, folder, folders))
        for folder, skill in found
    ]


def _request(candidate: _Candidate, *, changed: bool) -> SkillTrustRequest:
    """Describe one project skill for the trust prompt.

    Args:
        candidate: The skill.
        changed: Whether it was trusted before with different content.

    Returns:
        The request.
    """
    folder = candidate.skill.folder
    try:
        entries = sorted(folder.iterdir(), key=lambda entry: entry.name)
    except OSError:
        entries = []
    files = [entry.name + ("/" if entry.is_dir() else "") for entry in entries]
    if len(files) > _FILES_SHOWN:
        files = [*files[:_FILES_SHOWN], f"and {len(files) - _FILES_SHOWN} more"]
    return SkillTrustRequest(
        name=candidate.skill.name,
        description=candidate.skill.description,
        location=f"{PROJECT_SKILLS_LABEL}/{candidate.folder}",
        files=files,
        changed=changed,
    )
