"""Project trust: whether the user agreed to load a project's skills, and for which content.

A project's skills come from whoever wrote that folder, for example a downloaded repository.
They are instructions the model will follow, so they load only after the user agrees, and the
agreement is tied to a fingerprint of **every** file under `<project>/.occ/skills/`. A changed
script is as dangerous as changed instructions, so any change asks again.

The store is ~/.occ/trusted_projects.json, mapping the normcased, resolved project path to the
fingerprint the user agreed to. Guide: plans/phase-3-intern-guide.md, section 3.3.

Attributes:
    TRUST_VERSION: The store's format version.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from pathlib import Path

log = logging.getLogger(__name__)

TRUST_VERSION: int = 1


class ProjectTrust:
    """The projects whose skills the user trusts, each with the fingerprint they agreed to.

    A corrupt store is reported once (`problem`) and then treated as empty; it never crashes
    occ. The next `trust()` replaces it with a valid file.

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

    def fingerprint(self, project_skills_dir: Path) -> str:
        """Fingerprint every file under a project's skills folder.

        SHA-256 over the sorted (relative path, file bytes) pairs, so it changes when any file
        is changed, added, removed or renamed, and is the same for the same content in another
        folder. Symbolic links are followed (their target's content is what would run), with a
        guard against loops.

        Args:
            project_skills_dir: <project>/.occ/skills.

        Returns:
            The hex digest.
        """
        return fingerprint_dir(project_skills_dir)

    def is_trusted(self, project_root: Path, fingerprint: str) -> bool:
        """Check whether the user agreed to this project's skills with exactly this content.

        Args:
            project_root: The project folder.
            fingerprint: The current fingerprint of its skills folder.

        Returns:
            True if the stored fingerprint for this project matches.
        """
        return self._load().get(_key(project_root)) == fingerprint

    def trust(self, project_root: Path, fingerprint: str) -> None:
        """Remember that the user trusts this project's skills with this content.

        The write is atomic (a 0600 temporary file, then `os.replace`), so a crash never leaves
        half a file.

        Args:
            project_root: The project folder.
            fingerprint: The fingerprint the user agreed to.

        Raises:
            OSError: The store cannot be written; the old file is left whole.
        """
        projects = self._load()
        projects[_key(project_root)] = fingerprint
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

    def _load(self) -> dict[str, str]:
        """Read the store. A corrupt store sets `problem` (once) and counts as empty.

        Returns:
            Project key -> fingerprint; empty if the file is missing.
        """
        if not self._path.is_file():
            return {}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("version") != TRUST_VERSION:
                raise ValueError("unexpected format or version")
            projects = data.get("projects")
            if not isinstance(projects, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in projects.items()
            ):
                raise ValueError("'projects' must map paths to fingerprints")
        except (OSError, ValueError) as exc:
            if self.problem is None:
                self.problem = (
                    f"{self._path} could not be read ({exc}); no project's skills are trusted "
                    "until you agree again"
                )
                log.warning("trust store unusable: %s", self.problem)
            return {}
        return dict(projects)


def fingerprint_dir(directory: Path) -> str:
    """Fingerprint every file under a folder (see `ProjectTrust.fingerprint`).

    Each path and each file's bytes is length-prefixed, so no two different trees can produce
    the same byte stream.

    Args:
        directory: The folder.

    Returns:
        The SHA-256 hex digest.
    """
    digest = hashlib.sha256()
    for relative, data in _skill_files(directory):
        encoded = relative.encode("utf-8", "surrogateescape")
        digest.update(len(encoded).to_bytes(8, "big") + encoded)
        digest.update(len(data).to_bytes(8, "big") + data)
    return digest.hexdigest()


def project_skills_dir(project_root: Path) -> Path:
    """Locate a project's skills folder.

    Args:
        project_root: The project folder.

    Returns:
        <project>/.occ/skills (it may not exist).
    """
    return project_root / ".occ" / "skills"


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
