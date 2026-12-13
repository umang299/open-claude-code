"""Project trust (Phase 3 T2): per-skill fingerprints, the store, and the start-up flow."""

from __future__ import annotations

import io
import json
import os
import shutil
import stat
from pathlib import Path

import pytest
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from occ.config import SkillsConfig
from occ.skills import session as session_module
from occ.skills.session import SkillLoader, SkillsLoad, SkillTrustRequest, TrustAnswer
from occ.skills.trust import ProjectTrust, fingerprint_dir, fingerprint_skill, project_skills_dir
from occ.ui.repl import TRUST_INTRO, TRUST_QUESTION, make_prompt_session, make_trust_asker

PAIR = ["release-notes", "word-stats"]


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


class Recorder:
    """A trust prompt that records what it was asked and answers from a table."""

    def __init__(self, **answers: TrustAnswer) -> None:
        self.answers = answers
        self.asked: list[list[SkillTrustRequest]] = []

    def __call__(self, requests: list[SkillTrustRequest]) -> list[TrustAnswer]:
        self.asked.append(requests)
        return [self.answers.get(r.name.replace("-", "_"), "no") for r in requests]

    def last_names(self) -> list[str]:
        return [r.name for r in self.asked[-1]] if self.asked else []


def never_ask(requests: list[SkillTrustRequest]) -> list[TrustAnswer]:
    raise AssertionError(f"should not ask, but asked about {[r.name for r in requests]}")


def skill_print(project: Path, name: str) -> str:
    return fingerprint_skill(project_skills_dir(project), name, PAIR)


# --- the per-skill fingerprint --------------------------------------------------------------------


def test_the_fingerprint_is_stable_when_nothing_changed(project: Path) -> None:
    assert skill_print(project, "word-stats") == skill_print(project, "word-stats")
    assert skill_print(project, "word-stats") != skill_print(project, "release-notes")


@pytest.mark.parametrize(
    "change", ["edit skill", "edit script", "add file", "remove file", "rename file"]
)
def test_a_change_inside_a_skill_changes_only_that_skills_fingerprint(
    project: Path, change: str
) -> None:
    skills = project_skills_dir(project)
    before = {name: skill_print(project, name) for name in PAIR}
    script = skills / "word-stats" / "count.py"
    if change == "edit skill":
        write_skill(skills, "word-stats", body="do it differently")
    elif change == "edit script":
        script.write_text("print('bye')\n", encoding="utf-8")
    elif change == "add file":
        (skills / "word-stats" / "empty.txt").touch()
    elif change == "remove file":
        script.unlink()
    elif change == "rename file":
        script.rename(script.with_name("count2.py"))

    assert skill_print(project, "word-stats") != before["word-stats"]
    assert skill_print(project, "release-notes") == before["release-notes"]


@pytest.mark.parametrize("shared", ["loose file", "helper folder", "broken skill folder"])
def test_a_shared_file_is_part_of_every_skills_fingerprint(project: Path, shared: str) -> None:
    skills = project_skills_dir(project)
    before = {name: skill_print(project, name) for name in PAIR}
    if shared == "loose file":
        (skills / "notes.txt").write_text("x", encoding="utf-8")
    elif shared == "helper folder":
        (skills / "common").mkdir()
        (skills / "common" / "helper.py").write_text("x", encoding="utf-8")
    else:
        (skills / "broken").mkdir()
        (skills / "broken" / "SKILL.md").write_text("no frontmatter", encoding="utf-8")

    for name in PAIR:
        assert skill_print(project, name) != before[name]


def test_the_fingerprint_is_the_same_for_the_same_content_elsewhere(
    project: Path, tmp_path: Path
) -> None:
    copy = tmp_path / "copy"
    shutil.copytree(project, copy)

    assert skill_print(copy, "word-stats") == skill_print(project, "word-stats")


def test_the_fingerprint_follows_a_symlinked_skill_folder(project: Path, tmp_path: Path) -> None:
    outside = tmp_path / "outside" / "linked"
    write_skill(outside.parent, "linked")
    skills = project_skills_dir(project)
    (skills / "linked").symlink_to(outside, target_is_directory=True)
    before = fingerprint_skill(skills, "linked", [*PAIR, "linked"])

    (outside / "SKILL.md").write_text("---\nname: linked\ndescription: changed\n---\n", "utf-8")

    assert fingerprint_skill(skills, "linked", [*PAIR, "linked"]) != before


def test_a_symlink_loop_does_not_hang_the_fingerprint(project: Path) -> None:
    skills = project_skills_dir(project)
    (skills / "release-notes" / "loop").symlink_to(skills, target_is_directory=True)

    assert len(skill_print(project, "release-notes")) == 64
    assert len(fingerprint_dir(skills)) == 64


# --- the store ------------------------------------------------------------------------------------


def test_the_store_round_trips(project: Path, store: ProjectTrust) -> None:
    assert store.trusted(project) == {}

    store.set_trusted(project, {"word-stats": "abc"})

    assert store.trusted(project) == {"word-stats": "abc"}
    reopened = ProjectTrust(store.path)
    assert reopened.trusted(project) == {"word-stats": "abc"}
    assert reopened.trusted(project.parent) == {}  # keyed by the project path


def test_the_store_is_keyed_by_the_resolved_project_path(
    project: Path, store: ProjectTrust
) -> None:
    store.set_trusted(project / "sub" / "..", {"word-stats": "abc"})

    assert store.trusted(project) == {"word-stats": "abc"}
    data = json.loads(store.path.read_text(encoding="utf-8"))
    key = os.path.normcase(str(project.resolve()))
    assert data == {"version": 2, "projects": {key: {"word-stats": "abc"}}}


def test_an_empty_set_removes_the_project_from_the_store(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    store.set_trusted(tmp_path / "other", {"a": "1"})
    store.set_trusted(project, {"word-stats": "abc"})

    store.set_trusted(project, {})

    data = json.loads(store.path.read_text(encoding="utf-8"))
    assert list(data["projects"]) == [os.path.normcase(str((tmp_path / "other").resolve()))]


def test_the_store_write_is_atomic_and_private(project: Path, store: ProjectTrust) -> None:
    store.set_trusted(project, {"a": "one"})
    store.set_trusted(project, {"a": "two"})

    assert store.trusted(project) == {"a": "two"}
    leftovers = [p.name for p in store.path.parent.iterdir() if p.name.endswith(".tmp")]
    assert leftovers == []
    assert stat.S_IMODE(store.path.stat().st_mode) == 0o600


def test_a_failed_write_leaves_the_old_store_whole(
    project: Path, store: ProjectTrust, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.set_trusted(project, {"a": "old"})

    def broken_replace(src: object, dst: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", broken_replace)
    with pytest.raises(OSError, match="disk full"):
        store.set_trusted(project, {"a": "new"})

    monkeypatch.undo()
    assert store.trusted(project) == {"a": "old"}
    assert not store.path.with_name(store.path.name + ".tmp").exists()


@pytest.mark.parametrize(
    "content",
    [
        "not json",
        "[]",
        '{"version": 3, "projects": {}}',
        '{"version": 2, "projects": {"a": "fingerprint"}}',
        '{"version": 2, "projects": {"a": {"b": 1}}}',
    ],
)
def test_a_corrupt_store_is_empty_and_reported_once(
    project: Path, store: ProjectTrust, content: str
) -> None:
    store.path.parent.mkdir(parents=True)
    store.path.write_text(content, encoding="utf-8")

    assert store.trusted(project) == {}
    first = store.problem
    assert first is not None and "could not be read" in first
    assert store.trusted(project) == {}
    assert store.problem == first  # reported once, not changed by the second read

    store.set_trusted(project, {"a": "abc"})  # agreeing again replaces the corrupt file
    assert ProjectTrust(store.path).trusted(project) == {"a": "abc"}


def test_a_version_1_store_means_nothing_is_trusted_without_a_problem(
    project: Path, store: ProjectTrust
) -> None:
    store.path.parent.mkdir(parents=True)
    key = os.path.normcase(str(project.resolve()))
    store.path.write_text(json.dumps({"version": 1, "projects": {key: "abc"}}), "utf-8")

    assert store.trusted(project) == {}
    assert store.problem is None


# --- the decision, skill by skill -----------------------------------------------------------------


def test_each_new_skill_is_asked_about_separately(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    ask = Recorder(release_notes="session", word_stats="no")

    result = loader(project, store, tmp_path, ask=ask).load()

    assert ask.last_names() == PAIR
    request = ask.asked[0][1]
    assert request.location == ".occ/skills/word-stats"
    assert request.files == ["SKILL.md", "count.py"]
    assert request.changed is False
    assert names(result) == ["release-notes"]
    assert result.project_loaded is True


def test_project_stores_only_that_skill_and_session_stores_nothing(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    loader(
        project, store, tmp_path, ask=Recorder(release_notes="session", word_stats="project")
    ).load()

    assert store.trusted(project) == {"word-stats": skill_print(project, "word-stats")}


def test_a_new_session_asks_only_about_skills_not_trusted_in_the_project(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    loader(
        project, store, tmp_path, ask=Recorder(release_notes="session", word_stats="project")
    ).load()

    ask = Recorder(release_notes="no")
    result = loader(project, store, tmp_path, ask=ask).load()

    assert ask.last_names() == ["release-notes"]
    assert names(result) == ["word-stats"]


def test_a_second_start_after_project_for_every_skill_does_not_ask(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    loader(
        project, store, tmp_path, ask=Recorder(release_notes="project", word_stats="project")
    ).load()

    result = loader(project, store, tmp_path, ask=never_ask).load()

    assert names(result) == PAIR


def test_a_changed_skill_loses_its_trust_at_once_and_is_asked_about_again(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    loader(
        project, store, tmp_path, ask=Recorder(release_notes="project", word_stats="project")
    ).load()
    (project_skills_dir(project) / "word-stats" / "count.py").write_text("print(2)\n", "utf-8")

    ask = Recorder(word_stats="no")
    result = loader(project, store, tmp_path, ask=ask).load()

    assert ask.last_names() == ["word-stats"]  # the unchanged skill is not asked about
    assert ask.asked[0][0].changed is True
    assert names(result) == ["release-notes"]
    assert set(store.trusted(project)) == {"release-notes"}  # removed, not just skipped


def test_a_changed_skill_trusted_again_stores_the_new_fingerprint(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    loader(project, store, tmp_path, ask=Recorder(word_stats="project")).load()
    write_skill(project_skills_dir(project), "word-stats", body="new steps")

    loader(project, store, tmp_path, ask=Recorder(word_stats="project")).load()

    assert store.trusted(project) == {"word-stats": skill_print(project, "word-stats")}


def test_a_changed_skill_allowed_for_the_session_is_not_stored_again(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    loader(project, store, tmp_path, ask=Recorder(word_stats="project")).load()
    write_skill(project_skills_dir(project), "word-stats", body="new steps")

    result = loader(project, store, tmp_path, ask=Recorder(word_stats="session")).load()

    assert names(result) == ["word-stats"]
    assert store.trusted(project) == {}
    assert not ProjectTrust(store.path).trusted(project)


def test_a_changed_shared_file_asks_about_every_skill_again(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    loader(
        project, store, tmp_path, ask=Recorder(release_notes="project", word_stats="project")
    ).load()
    (project_skills_dir(project) / "helper.py").write_text("x", encoding="utf-8")

    ask = Recorder()
    loader(project, store, tmp_path, ask=ask).load()

    assert ask.last_names() == PAIR
    assert all(request.changed for request in ask.asked[0])


def test_a_removed_skill_leaves_the_store(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    loader(
        project, store, tmp_path, ask=Recorder(release_notes="project", word_stats="project")
    ).load()
    shutil.rmtree(project_skills_dir(project) / "release-notes")

    loader(project, store, tmp_path, ask=never_ask).load()

    assert set(store.trusted(project)) == {"word-stats"}


def test_an_untrusted_project_skill_does_not_hide_a_user_skill(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    user_dir = tmp_path / "user"
    write_skill(user_dir, "word-stats", body="the user's version")

    result = SkillLoader(
        SkillsConfig(),
        project_root=project,
        trust=store,
        ask=Recorder(release_notes="session", word_stats="no"),
        builtin_dir=tmp_path / "no-builtin",
        user_dir=user_dir,
    ).load()

    sources = {skill.name: skill.source for skill in result.skills}
    assert sources == {"release-notes": "project", "word-stats": "user"}
    assert not any("hidden" in issue.message for issue in result.issues)


def test_reloading_in_the_same_session_remembers_each_answer_for_the_same_content(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    ask = Recorder(release_notes="session", word_stats="no")
    session_loader = loader(project, store, tmp_path, ask=ask)
    assert names(session_loader.load()) == ["release-notes"]
    assert names(session_loader.load()) == ["release-notes"]
    assert len(ask.asked) == 1

    write_skill(project_skills_dir(project), "release-notes", body="changed")
    session_loader.load()
    assert len(ask.asked) == 2
    assert ask.last_names() == ["release-notes"]  # only the changed skill is asked about


def test_a_project_without_loadable_skills_is_not_asked_about(
    store: ProjectTrust, tmp_path: Path
) -> None:
    root = tmp_path / "project"
    skills = project_skills_dir(root)
    skills.mkdir(parents=True)
    (skills / "broken").mkdir()
    (skills / "broken" / "SKILL.md").write_text("no frontmatter", encoding="utf-8")

    assert names(loader(root, store, tmp_path, ask=never_ask).load()) == []


def test_a_corrupt_store_is_reported_as_a_notice_and_the_user_is_asked(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    store.path.parent.mkdir(parents=True)
    store.path.write_text("not json", encoding="utf-8")
    ask = Recorder(release_notes="project", word_stats="project")

    result = loader(project, store, tmp_path, ask=ask).load()

    assert any("could not be read" in notice for notice in result.notices)
    assert ask.last_names() == PAIR
    assert names(result) == PAIR
    assert set(ProjectTrust(store.path).trusted(project)) == set(PAIR)


def test_a_store_that_cannot_be_written_still_loads_for_this_session(
    project: Path, store: ProjectTrust, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(project_root: Path, skills: object) -> None:
        raise OSError("read-only")

    monkeypatch.setattr(store, "set_trusted", broken)
    ask = Recorder(release_notes="project", word_stats="project")
    result = loader(project, store, tmp_path, ask=ask).load()

    assert names(result) == PAIR
    assert any("could not save the trusted skills" in notice for notice in result.notices)


def test_a_skill_that_changes_while_loading_is_dropped(
    project: Path, store: ProjectTrust, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real = session_module.fingerprint_skill
    calls = {"word-stats": 0}

    def changing(skills_dir: Path, folder: str, others: object) -> str:
        if folder == "word-stats":
            calls["word-stats"] += 1
            return f"print-{calls['word-stats']}"  # a different value on every read
        return real(skills_dir, folder, others)  # type: ignore[arg-type]

    monkeypatch.setattr(session_module, "fingerprint_skill", changing)
    ask = Recorder(release_notes="session", word_stats="session")

    result = loader(project, store, tmp_path, ask=ask).load()

    assert names(result) == ["release-notes"]
    assert result.project_loaded is True
    assert any(
        "word-stats changed while loading" in notice and "/skills reload" in notice
        for notice in result.notices
    )


# --- the REPL prompt, fed through a real prompt_toolkit pipe --------------------------------------


def start_repl(
    project: Path, store: ProjectTrust, tmp_path: Path, keystrokes: str
) -> tuple[SkillsLoad, str]:
    """One start-up of the REPL: the trust prompt reads its answers from a pipe."""
    out = io.StringIO()
    console = Console(file=out, width=200)
    with create_pipe_input() as pipe:
        pipe.send_text(keystrokes)
        session = make_prompt_session(tmp_path / "history.txt", input=pipe, output=DummyOutput())
        ask = make_trust_asker(console, lambda: session.prompt("  > "))
        result = loader(project, store, tmp_path, ask=ask).load()
    return result, out.getvalue()


def test_the_prompt_shows_each_skill_and_the_choices(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    _, shown = start_repl(project, store, tmp_path, "n\nn\n")

    assert "This project has 2 skills in .occ/skills that need your permission." in shown
    assert TRUST_INTRO in shown
    assert "skill release-notes  .occ/skills/release-notes" in shown
    assert "The word-stats skill." in shown
    assert "files: SKILL.md, count.py" in shown
    assert shown.count(TRUST_QUESTION) == 2
    assert "[s] this session  [p] always in this project  [n] no" in shown


def test_the_prompt_answers_map_to_session_project_and_no(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    result, _ = start_repl(project, store, tmp_path, "s\np\n")

    assert names(result) == PAIR
    assert set(store.trusted(project)) == {"word-stats"}

    result, shown = start_repl(project, store, tmp_path, "n\n")  # only release-notes is asked
    assert shown.count(TRUST_QUESTION) == 1
    assert names(result) == ["word-stats"]


def test_the_prompt_says_when_a_skill_changed(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    start_repl(project, store, tmp_path, "p\np\n")
    write_skill(project_skills_dir(project), "word-stats", body="changed")

    _, shown = start_repl(project, store, tmp_path, "n\n")

    assert "skill word-stats (changed since you trusted it)" in shown
    assert "This project has 1 skill in .occ/skills that needs your permission." in shown


def test_an_unknown_answer_asks_again(project: Path, store: ProjectTrust, tmp_path: Path) -> None:
    result, shown = start_repl(project, store, tmp_path, "y\ns\nn\n")

    assert "Please answer s, p or n" in shown
    assert names(result) == ["release-notes"]


def test_an_empty_answer_means_no_for_that_skill_only(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    result, _ = start_repl(project, store, tmp_path, "\ns\n")

    assert names(result) == ["word-stats"]


@pytest.mark.parametrize("key", ["\x04", "\x03"])  # Ctrl+D, Ctrl+C
def test_closed_input_means_no_for_every_skill_left(
    project: Path, store: ProjectTrust, tmp_path: Path, key: str
) -> None:
    result, shown = start_repl(project, store, tmp_path, key)

    assert names(result) == []
    assert shown.count(TRUST_QUESTION) == 1  # the second skill is not asked about
    assert not store.path.exists()


# --- headless and the eval runner -----------------------------------------------------------------


def test_headless_skips_untrusted_project_skills_and_names_them(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    result = loader(project, store, tmp_path, ask=None).load()

    assert names(result) == []
    assert result.notices == [
        "skipped 2 project skills in .occ/skills that are not trusted: release-notes, "
        "word-stats; start occ in this project and answer p to trust them"
    ]


def test_headless_loads_only_the_skills_trusted_in_the_project(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    store.set_trusted(project, {"word-stats": skill_print(project, "word-stats")})

    result = loader(project, store, tmp_path, ask=None).load()

    assert names(result) == ["word-stats"]
    assert result.notices == [
        "skipped 1 project skill in .occ/skills that is not trusted: release-notes; "
        "start occ in this project and answer p to trust it"
    ]


def test_headless_skips_a_changed_skill_and_removes_its_trust(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    store.set_trusted(project, {name: skill_print(project, name) for name in PAIR})
    write_skill(project_skills_dir(project), "word-stats", body="changed")

    result = loader(project, store, tmp_path, ask=None).load()

    assert names(result) == ["release-notes"]
    assert set(store.trusted(project)) == {"release-notes"}


def test_the_loader_has_no_way_to_skip_approval() -> None:
    import inspect

    assert "trust_flag" not in inspect.signature(SkillLoader).parameters
    assert not hasattr(session_module, "TRUST_FLAG")


def test_an_approval_by_fingerprint_loads_exactly_the_approved_content(
    project: Path, tmp_path: Path
) -> None:
    """The eval's way: the user approved some content once; an `ask` answers from that."""
    approved = {skill_print(project, "word-stats")}

    def answer(requests: list[SkillTrustRequest]) -> list[TrustAnswer]:
        return ["session" if r.fingerprint in approved else "no" for r in requests]

    assert names(loader(project, None, tmp_path, ask=answer).load()) == ["word-stats"]
    write_skill(project_skills_dir(project), "word-stats", body="changed")
    assert names(loader(project, None, tmp_path, ask=answer).load()) == []
    assert list(tmp_path.rglob("trusted_projects.json")) == []


def test_skills_disabled_loads_nothing_and_asks_nothing(
    project: Path, store: ProjectTrust, tmp_path: Path
) -> None:
    result = SkillLoader(
        SkillsConfig(enabled=False), project_root=project, trust=store, ask=never_ask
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
