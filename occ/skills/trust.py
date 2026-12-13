"""Project trust: which of a project's skills the user agreed to load, and for which content.

A project's skills come from whoever wrote that folder, for example a downloaded repository.
They are instructions the model will follow, so each one loads only after the user agrees, and
the agreement is tied to a fingerprint of that skill's content (`fingerprint_skill`). A changed
script is as dangerous as changed instructions, so any change to a skill's files asks again
about that skill, and only that skill.

The store is ~/.occ/trusted_projects.json, never a file inside the project: a downloaded project
could otherwise ship a store that trusts its own skills. It maps the normcased, resolved project
path to {skill folder name: fingerprint}. Guide: plans/phase-3-intern-guide.md, section 3.3.

Attributes:
    TRUST_VERSION: The store's format version. Version 1 (one fingerprint per project) is read
        as "nothing trusted", so the user is asked again, skill by skill.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from collections.abc import Collection, Iterable, Mapping
from pathlib import Path

log = logging.getLogger(__name__)

TRUST_VERSION: int = 2
_OLD_VERSIONS: frozenset[int] = frozenset({1})


class ProjectTrust:
    """The project skills the user trusts, each with the fingerprint they agreed to.

    A corrupt store is reported once (`problem`) and then treated as empty; it never crashes
    occ. The next `set_trusted()` replaces it with a valid file.

    Attributes:
        problem: Why an existing store could not be used, or None.
    """

    def __init__(self, store_path: Path) -> None:
        """Set up the store. Nothing is read until it is needed.

        Args:
            store_path: ~/.occ/trusted_projects.json; it need not exist yet.
        """
        self._path = store_path
        self.problem: str | None = None

    @property
    def path(self) -> Path:
        """The store file."""
        return self._path

    def trusted(self, project_root: Path) -> dict[str, str]:
        """List the project's trusted skills.

        Args:
            project_root: The project folder.

        Returns:
            Skill folder name -> the fingerprint the user agreed to; empty if none.
        """
        return dict(self._load().get(_key(project_root), {}))

    def set_trusted(self, project_root: Path, skills: Mapping[str, str]) -> None:
        """Replace the project's trusted skills. An empty mapping removes the project.

        The write is atomic (a 0600 temporary file, then `os.replace`), so a crash never leaves
        half a file.

        Args:
            project_root: The project folder.
            skills: Skill folder name -> fingerprint, for every skill that stays trusted.

        Raises:
            OSError: The store cannot be written; the old file is left whole.
        """
        projects = self._load()
        if skills:
            projects[_key(project_root)] = dict(sorted(skills.items()))
        else:
            projects.pop(_key(project_root), None)
        payload = json.dumps(
            {"version": TRUST_VERSION, "projects": dict(sorted(projects.items()))}, indent=2
        )
        self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temp = self._path.with_name(self._path.name + ".tmp")
        try:
            descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(payload + "\n")
            os.replace(temp, self._path)
        finally:
            if temp.exists():
                temp.unlink(missing_ok=True)

    def _load(self) -> dict[str, dict[str, str]]:
        """Read the store. A corrupt store sets `problem` (once) and counts as empty.

        Returns:
            Project key -> {skill folder name -> fingerprint}; empty if the file is missing or
            in an older format.
        """
        if not self._path.is_file():
            return {}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("version") in _OLD_VERSIONS:
                return {}  # an older format: nothing is trusted until the user agrees again
            if not isinstance(data, dict) or data.get("version") != TRUST_VERSION:
                raise ValueError("unexpected format or version")
            projects = data.get("projects")
            if not isinstance(projects, dict) or not all(
                isinstance(path, str)
                and isinstance(skills, dict)
                and all(isinstance(k, str) and isinstance(v, str) for k, v in skills.items())
                for path, skills in projects.items()
            ):
                raise ValueError("'projects' must map paths to {skill: fingerprint}")
        except (OSError, ValueError) as exc:
            if self.problem is None:
                self.problem = (
                    f"{self._path} could not be read ({exc}); no project's skills are trusted "
                    "until you agree again"
                )
                log.warning("trust store unusable: %s", self.problem)
            return {}
        return {path: dict(skills) for path, skills in projects.items()}


def fingerprint_skill(skills_dir: Path, folder: str, other_skills: Collection[str]) -> str:
    """Fingerprint what one project skill can use: its folder and the folder's shared files.

    The fingerprint covers every file in the skill's own folder and every file under
    `skills_dir` that is not inside another skill's folder (loose files, helper folders,
    folders whose SKILL.md does not load). So editing one skill asks again about that skill
    only, while changing a shared file asks again about every skill. Paths are relative to
    `skills_dir`, so the same content in another project has the same fingerprint.

    Args:
        skills_dir: <project>/.occ/skills.
        folder: The skill's folder name, directly inside `skills_dir`.
        other_skills: The folder names of the project's other loadable skills.

    Returns:
        The SHA-256 hex digest.
    """
    others = set(other_skills) - {folder}
    return _digest(
        (relative, data)
        for relative, data in _skill_files(skills_dir)
        if relative.split("/", 1)[0] not in others
    )


def fingerprint_dir(directory: Path) -> str:
    """Fingerprint every file under a folder.

    SHA-256 over the sorted (relative path, file bytes) pairs, so it changes when any file is
    changed, added, removed or renamed, and is the same for the same content in another folder.
    Symbolic links are followed (their target's content is what would run), with a guard
    against loops.

    Args:
        directory: The folder.

    Returns:
        The SHA-256 hex digest.
    """
    return _digest(_skill_files(directory))


def project_skills_dir(project_root: Path) -> Path:
    """Locate a project's skills folder.

    Args:
        project_root: The project folder.

    Returns:
        <project>/.occ/skills (it may not exist).
    """
    return project_root / ".occ" / "skills"


def _digest(files: Iterable[tuple[str, bytes]]) -> str:
    """Hash (relative path, bytes) pairs.

    Each path and each file's bytes is length-prefixed, so no two different trees can produce
    the same byte stream.

    Args:
        files: The pairs, in a stable order.

    Returns:
        The SHA-256 hex digest.
    """
    digest = hashlib.sha256()
    for relative, data in files:
        encoded = relative.encode("utf-8", "surrogateescape")
        digest.update(len(encoded).to_bytes(8, "big") + encoded)
        digest.update(len(data).to_bytes(8, "big") + data)
    return digest.hexdigest()


def _key(project_root: Path) -> str:
    """The store key for a project: its resolved path, normcased.

    Args:
        project_root: The project folder.

    Returns:
        The key.
    """
    return os.path.normcase(str(project_root.resolve()))


def _skill_files(root: Path) -> list[tuple[str, bytes]]:
    """Collect every file under a folder, with its path relative to the folder.

    Args:
        root: The folder to walk; a missing folder has no files.

    Returns:
        (relative POSIX path, bytes) pairs, sorted by path. A file that cannot be read is
        included with a marker instead of its bytes, so it still counts as present.
    """
    if not root.is_dir():
        return []
    files: list[tuple[str, bytes]] = []
    seen_dirs: set[str] = set()
    for current, dirnames, filenames in os.walk(root, followlinks=True):
        real = os.path.realpath(current)
        if real in seen_dirs:  # a symbolic link loop: do not walk the same folder twice
            dirnames[:] = []
            continue
        seen_dirs.add(real)
        dirnames.sort()
        for filename in filenames:
            path = Path(current) / filename
            relative = path.relative_to(root).as_posix()
            try:
                data = path.read_bytes()
            except OSError as exc:
                data = f"<unreadable: {exc.strerror or exc}>".encode()
            files.append((relative, data))
    return sorted(files)
