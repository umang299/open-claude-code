"""Project trust (Phase 3 T2): the fingerprint, the store, and the start-up flow."""

from __future__ import annotations

import io
import json
import os
import stat
from pathlib import Path

import pytest
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from occ.config import SkillsConfig
from occ.skills import session as session_module
from occ.skills.session import SkillLoader, SkillsLoad
from occ.skills.trust import ProjectTrust, fingerprint_dir, project_skills_dir
from occ.ui.repl import TRUST_QUESTION, make_prompt_session, make_trust_asker


def write_skill(skills_dir: Path, name: str, body: str = "do it") -> Path:
    path = skills_dir / name / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\nname: {name}\ndescription: The {name} skill.\n---\n{body}\n", "utf-8")
    return path


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A project with two skills, one with a script next to it."""
    root = tmp_path / "project"
    skills = project_skills_dir(root)
    write_skill(skills, "release-notes")
    write_skill(skills, "word-stats")
    (skills / "word-stats" / "count.py").write_text("print('hi')\n", encoding="utf-8")
    return root


@pytest.fixture
def store(tmp_path: Path) -> ProjectTrust:
    return ProjectTrust(tmp_path / "home" / ".occ" / "trusted_projects.json")


def names(result: SkillsLoad) -> list[str]:
    return [skill.name for skill in result.skills]


def loader(
    project: Path, store: ProjectTrust | None, tmp_path: Path, **kwargs: object
) -> SkillLoader:
    """A loader with no built-in or user skills, so only the project's can appear."""
    return SkillLoader(
        SkillsConfig(),
        project_root=project,
        trust=store,
        builtin_dir=tmp_path / "no-builtin",
        user_dir=tmp_path / "no-user",
        **kwargs,  # type: ignore[arg-type]
    )


# --- the fingerprint ------------------------------------------------------------------------------


def test_the_fingerprint_is_stable_when_nothing_changed(project: Path) -> None:
    skills = project_skills_dir(project)
    assert fingerprint_dir(skills) == fingerprint_dir(skills)
    assert ProjectTrust(Path("unused")).fingerprint(skills) == fingerprint_dir(skills)


@pytest.mark.parametrize(
    "change",
    ["edit skill", "edit script", "add file", "remove file", "rename file", "add empty file"],
)
def test_the_fingerprint_changes_when_any_file_changes(project: Path, change: str) -> None:
    skills = project_skills_dir(project)
    before = fingerprint_dir(skills)
    script = skills / "word-stats" / "count.py"
    if change == "edit skill":
        write_skill(skills, "release-notes", body="do it differently")
    elif change == "edit script":
        script.write_text("print('bye')\n", encoding="utf-8")
    elif change == "add file":
        (skills / "release-notes" / "template.md").write_text("x", encoding="utf-8")
    elif change == "remove file":
        script.unlink()
    elif change == "rename file":
        script.rename(script.with_name("count2.py"))
    elif change == "add empty file":
        (skills / "notes.txt").touch()

    assert fingerprint_dir(skills) != before


def test_the_fingerprint_is_the_same_for_the_same_content_elsewhere(
    project: Path, tmp_path: Path
) -> None:
    import shutil

    copy = tmp_path / "copy"
    shutil.copytree(project, copy)

    assert fingerprint_dir(project_skills_dir(copy)) == fingerprint_dir(project_skills_dir(project))


def test_the_fingerprint_follows_a_symlinked_skill_folder(project: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside" / "linked"
    write_skill(outside.parent, "linked")
    skills = project_skills_dir(project)
    (skills / "linked").symlink_to(outside, target_is_directory=True)
    before = fingerprint_dir(skills)

    (outside / "SKILL.md").write_text("---\nname: linked\ndescription: changed\n---\n", "utf-8")

    assert fingerprint_dir(skills) != before


def test_a_symlink_loop_does_not_hang_the_fingerprint(project: Path) -> None:
    skills = project_skills_dir(project)
    (skills / "release-notes" / "loop").symlink_to(skills, target_is_directory=True)

    assert len(fingerprint_dir(skills)) == 64


# --- the store ------------------------------------------------------------------------------------


def test_the_store_round_trips(project: Path, store: ProjectTrust) -> None:
    fingerprint = store.fingerprint(project_skills_dir(project))
    assert store.is_trusted(project, fingerprint) is False

    store.trust(project, fingerprint)

    assert store.is_trusted(project, fingerprint) is True
    assert store.is_trusted(project, "0" * 64) is False
    reopened = ProjectTrust(store.path)
    assert reopened.is_trusted(project, fingerprint) is True
    assert reopened.is_trusted(project.parent, fingerprint) is False  # keyed by the project path


def test_the_store_is_keyed_by_the_resolved_project_path(
    project: Path, store: ProjectTrust
) -> None:
    store.trust(project / "sub" / "..", "abc")

    assert store.is_trusted(project, "abc") is True
    data = json.loads(store.path.read_text(encoding="utf-8"))
    assert data == {"version": 1, "projects": {os.path.normcase(str(project.resolve())): "abc"}}


def test_the_store_write_is_atomic_and_private(project: Path, store: ProjectTrust) -> None:
    store.trust(project, "one")
    store.trust(project, "two")

    assert store.is_trusted(project, "two")
    leftovers = [p.name for p in store.path.parent.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600


def test_a_failed_write_leaves_the_old_store_whole(
    project: Path, store: ProjectTrust, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.trust(project, "old")

    def broken_replace(src: object, dst: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", broken_replace)
    with pytest.raises(OSError, match="disk full"):
        store.trust(project, "new")

    monkeypatch.undo()
    assert store.is_trusted(project, "old")
    assert not store.path.with_name(store.path.name + ".tmp").exists()


@pytest.mark.parametrize(
    "content",
    ["not json", "[]", '{"version": 2, "projects": {}}', '{"version": 1, "projects": {"a": 1}}'],
)
def test_a_corrupt_store_is_empty_and_reported_once(
    project: Path, store: ProjectTrust, content: str
) -> None:
    store.path.parent.mkdir(parents=True)
    store.path.write_text(content, encoding="utf-8")

    assert store.is_trusted(project, "abc") is False
    first = store.problem
    assert first is not None and "could not be read" in first
    assert store.is_trusted(project, "abc") is False
    assert store.problem == first  # reported once, not changed by the second read

    store.trust(project, "abc")  # agreeing again replaces the corrupt file
    assert ProjectTrust(store.path).is_trusted(project, "abc")


# --- the start-up flow: the REPL prompt, fed through a real prompt_toolkit pipe ------------------


def start_repl(
    project: Path, store: ProjectTrust, tmp_path: Path, keystrokes: str
) -> tuple[SkillsLoad, str]:
    """One start-up of the REPL: the trust prompt reads its answer from a pipe."""
    out = io.StringIO()
    console = Console(file=out, width=200)
    with create_pipe_input() as pipe:
        pipe.send_text(keystrokes)
        session = make_prompt_session(tmp_path / "history.txt", input=pipe, output=DummyOutput())
        ask = make_trust_asker(console, lambda: session.prompt("[y/o/n] "))
        result = loader(project, store, tmp_path, ask=ask).load()
    return result, out.getvalue()


def test_the_prompt_names_the_skills_and_the_choices(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    _, shown = start_repl(project, store, tmp_path, "n\n")

    assert "This project has 2 skills: release-notes, word-stats (.occ/skills)." in shown
    assert TRUST_QUESTION in shown
    assert "[y] yes, remember  [o] this time only  [n] no" in shown


def test_yes_loads_and_stores(project: Path, store: ProjectTrust, tmp_path: Path) -> None:
    result, _ = start_repl(project, store, tmp_path, "y\n")

    assert names(result) == ["release-notes", "word-stats"]
    assert result.project_loaded is True
    assert all(skill.source == "project" for skill in result.skills)
    assert store.is_trusted(project, fingerprint_dir(project_skills_dir(project)))


def test_once_loads_without_storing(project: Path, store: ProjectTrust, tmp_path: Path) -> None:
    result, _ = start_repl(project, store, tmp_path, "o\n")

    assert names(result) == ["release-notes", "word-stats"]
    assert not store.path.exists()


def test_no_does_not_load(project: Path, store: ProjectTrust, tmp_path: Path) -> None:
    result, _ = start_repl(project, store, tmp_path, "n\n")

    assert names(result) == []
    assert result.project_loaded is False
    assert not store.path.exists()


def test_an_unknown_answer_asks_again(project: Path, store: ProjectTrust, tmp_path: Path) -> None:
    result, shown = start_repl(project, store, tmp_path, "maybe\no\n")

    assert "Type y, o or n." in shown
    assert names(result) == ["release-notes", "word-stats"]


def test_an_empty_answer_or_end_of_input_means_no(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    assert names(start_repl(project, store, tmp_path, "\n")[0]) == []
    assert names(start_repl(project, store, tmp_path, "\x04")[0]) == []  # Ctrl+D
    assert names(start_repl(project, store, tmp_path, "\x03")[0]) == []  # Ctrl+C


def test_a_second_start_after_yes_does_not_ask(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    start_repl(project, store, tmp_path, "y\n")

    result, shown = start_repl(project, store, tmp_path, "\x04")  # would answer "no" if asked

    assert TRUST_QUESTION not in shown
    assert names(result) == ["release-notes", "word-stats"]


def test_changing_a_skill_file_asks_again(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    start_repl(project, store, tmp_path, "y\n")
    (project_skills_dir(project) / "word-stats" / "count.py").write_text("print(2)\n", "utf-8")

    result, shown = start_repl(project, store, tmp_path, "n\n")

    assert TRUST_QUESTION in shown
    assert names(result) == []


def test_reloading_in_the_same_session_remembers_the_answer_for_the_same_content(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    asked: list[list[str]] = []

    def ask(skill_names: list[str], folder: str) -> str:
        asked.append(skill_names)
        return "once"

    session_loader = loader(project, store, tmp_path, ask=ask)
    assert names(session_loader.load()) == ["release-notes", "word-stats"]
    assert names(session_loader.load()) == ["release-notes", "word-stats"]
    assert len(asked) == 1

    write_skill(project_skills_dir(project), "release-notes", body="changed")
    session_loader.load()
    assert len(asked) == 2  # different content: asked again


def test_a_project_without_loadable_skills_is_not_asked_about(
    store: ProjectTrust, tmp_path: Path
) -> None:
    root = tmp_path / "project"
    skills = project_skills_dir(root)
    skills.mkdir(parents=True)
    (skills / "broken").mkdir()
    (skills / "broken" / "SKILL.md").write_text("no frontmatter", encoding="utf-8")

    def ask(skill_names: list[str], folder: str) -> str:
        raise AssertionError("should not ask")

    assert names(loader(root, store, tmp_path, ask=ask).load()) == []


def test_a_corrupt_store_is_reported_as_a_notice_and_the_user_is_asked(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    store.path.parent.mkdir(parents=True)
    store.path.write_text("not json", encoding="utf-8")

    result, shown = start_repl(project, store, tmp_path, "y\n")

    assert any("could not be read" in notice for notice in result.notices)
    assert TRUST_QUESTION in shown
    assert names(result) == ["release-notes", "word-stats"]


def test_a_store_that_cannot_be_written_still_loads_for_this_session(
    project: Path, store: ProjectTrust, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken_trust(project_root: Path, fingerprint: str) -> None:
        raise OSError("read-only")

    monkeypatch.setattr(store, "trust", broken_trust)
    result = loader(project, store, tmp_path, ask=lambda n, f: "yes").load()

    assert names(result) == ["release-notes", "word-stats"]
    assert any("could not remember this answer" in notice for notice in result.notices)


def test_skills_that_change_while_loading_are_dropped(
    project: Path, store: ProjectTrust, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    prints = iter(["first", "second"])
    monkeypatch.setattr(session_module, "fingerprint_dir", lambda directory: next(prints))

    result = loader(project, store, tmp_path, ask=lambda n, f: "once").load()

    assert names(result) == []
    assert result.project_loaded is False
    assert any("changed while loading" in notice for notice in result.notices)


# --- headless and the eval runner -----------------------------------------------------------------


def test_headless_without_the_flag_skips_project_skills_with_a_notice(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    result = loader(project, store, tmp_path, ask=None).load()

    assert names(result) == []
    assert result.notices == [
        "skipped 2 project skills in .occ/skills (not trusted); "
        "use --trust-project-skills to load them"
    ]


def test_headless_ignores_a_stored_trust_without_the_flag(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    store.trust(project, fingerprint_dir(project_skills_dir(project)))

    assert names(loader(project, store, tmp_path, ask=None).load()) == []


def test_headless_with_the_flag_loads_project_skills(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    result = loader(project, store, tmp_path, ask=None, trust_flag=True).load()

    assert names(result) == ["release-notes", "word-stats"]
    assert result.notices == []
    assert not store.path.exists()  # the flag trusts for this run only


def test_the_eval_setup_loads_without_any_store(project: Path, tmp_path: Path) -> None:
    result = loader(project, None, tmp_path, ask=None, trust_flag=True).load()

    assert names(result) == ["release-notes", "word-stats"]
    assert list(tmp_path.rglob("trusted_projects.json")) == []


def test_skills_disabled_loads_nothing_and_asks_nothing(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    def ask(skill_names: list[str], folder: str) -> str:
        raise AssertionError("should not ask")

    result = SkillLoader(
        SkillsConfig(enabled=False), project_root=project, trust=store, ask=ask
    ).load()

    assert result == SkillsLoad()


def test_user_dir_defaults_to_the_config_value_with_home_expanded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    write_skill(tmp_path / ".occ" / "skills", "mine")

    result = SkillLoader(
        SkillsConfig(),
        project_root=tmp_path / "p",
        trust=None,
        ask=None,
        builtin_dir=tmp_path / "none",
    ).load()

    assert [(s.name, s.source) for s in result.skills] == [("mine", "user")]
