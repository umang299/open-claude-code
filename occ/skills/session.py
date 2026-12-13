"""Loading a session's skills: the three sources, plus the project-trust decision.

`SkillLoader.load()` is called once at start-up and again by `/skills reload`. It decides whether
the project's skills may load (guide section 3.3, "Startup flow"):

- **Trusted** with the same fingerprint: they load.
- **REPL** (an `ask` callback is given): the user is asked. "yes" stores the fingerprint, "once"
  loads without storing, "no" does not load. The answer is remembered for the session, for this
  exact content, so `/skills reload` does not ask again unless a skill file changed.
- **Headless** (no `ask`): project skills load only with `--trust-project-skills`
  (`trust_flag`), otherwise a notice says how many were skipped. The store is not consulted.
- **The eval runner** passes `trust_flag=True` and no store, so it never writes the store.

Attributes:
    TrustAnswer: The user's answer to the trust prompt.
    AskTrust: The prompt: gets the project's skill names and the folder to show, returns the
        answer.
    PROJECT_SKILLS_LABEL: How the project's skills folder is shown to the user.
    TRUST_FLAG: The command-line option that trusts the project's skills in headless mode.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from occ.config import SkillsConfig
from occ.skills import BUILTIN_SKILLS_DIR
from occ.skills.loader import discover_skills, scan_skills_dir
from occ.skills.model import Skill, SkillIssue
from occ.skills.trust import ProjectTrust, fingerprint_dir, project_skills_dir

log = logging.getLogger(__name__)

TrustAnswer = Literal["yes", "once", "no"]
AskTrust = Callable[[list[str], str], TrustAnswer]

PROJECT_SKILLS_LABEL: str = ".occ/skills"
TRUST_FLAG: str = "--trust-project-skills"


@dataclass(frozen=True)
class SkillsLoad:
    """The result of loading a session's skills.

    Attributes:
        skills: The loaded skills, sorted by name.
        issues: Problems with individual skill files (shown by `/skills` and at start-up).
        notices: Messages about the load as a whole, such as skipped project skills or an
            unreadable trust store.
        project_loaded: Whether the project's skills were loaded.
    """

    skills: list[Skill] = field(default_factory=list)
    issues: list[SkillIssue] = field(default_factory=list)
    notices: list[str] = field(default_factory=list)
    project_loaded: bool = False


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
        self._answers: dict[str, TrustAnswer] = {}  # fingerprint -> this session's answer

    def load(self) -> SkillsLoad:
        """Read every skills folder, deciding about the project's skills first.

        Returns:
            The skills, issues and notices. With `skills.enabled = false`, an empty load.
        """
        if not self._cfg.enabled:
            return SkillsLoad()
        notices: list[str] = []
        project_dir, fingerprint = self._project_decision(notices)
        skills, issues = discover_skills(self._builtin_dir, self._user_dir, project_dir)
        project_loaded = project_dir is not None
        if project_dir is not None and fingerprint_dir(project_dir) != fingerprint:
            # A file changed between the decision and the read: what was read is not what the
            # user agreed to. Drop the project's skills; the next load asks again.
            skills, issues = discover_skills(self._builtin_dir, self._user_dir, None)
            notices.append(
                "the project's skills changed while loading, so they were not loaded; "
                "run /skills reload to try again"
            )
            project_loaded = False
        return SkillsLoad(skills, issues, notices, project_loaded)

    def _project_decision(self, notices: list[str]) -> tuple[Path | None, str]:
        """Decide whether the project's skills load this time.

        Args:
            notices: Receives any notice for the user.

        Returns:
            (the project's skills folder, or None to skip it; the fingerprint decided on).
        """
        directory = project_skills_dir(self._project_root)
        if not directory.is_dir():
            return None, ""
        names = _loadable_names(directory)
        if not names:
            return None, ""
        fingerprint = fingerprint_dir(directory)

        if self._trust_flag:
            return directory, fingerprint
        if self._ask is None:
            count = len(names)
            notices.append(
                f"skipped {count} project skill{'s' if count != 1 else ''} in "
                f"{PROJECT_SKILLS_LABEL} (not trusted); use {TRUST_FLAG} to load "
                f"{'them' if count != 1 else 'it'}"
            )
            return None, fingerprint

        answer = self._answers.get(fingerprint)
        if answer is None and self._trust is not None:
            trusted = self._trust.is_trusted(self._project_root, fingerprint)
            if self._trust.problem is not None and self._trust.problem not in notices:
                notices.append(self._trust.problem)
            if trusted:
                answer = "yes"
        if answer is None:
            answer = self._ask(names, PROJECT_SKILLS_LABEL)
            if answer == "yes" and self._trust is not None:
                try:
                    self._trust.trust(self._project_root, fingerprint)
                except OSError as exc:
                    log.warning("could not save project trust: %s", exc)
                    notices.append(
                        f"could not remember this answer ({exc}); the skills are loaded for "
                        "this session only"
                    )
        self._answers[fingerprint] = answer
        return (directory if answer in ("yes", "once") else None), fingerprint


def _loadable_names(directory: Path) -> list[str]:
    """Name the project's skills that would load, for the trust prompt.

    Args:
        directory: <project>/.occ/skills.

    Returns:
        The valid skill names, sorted. Folders with a SKILL.md that fails to parse are not
        named: there is nothing to load from them.
    """
    skills, _ = scan_skills_dir(directory, "project")
    return sorted({skill.name for skill in skills})
