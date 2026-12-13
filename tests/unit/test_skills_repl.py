"""Skills in the REPL (Phase 3 T4): /skills, /skills reload and /<skill-name>."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
from rich.console import Console

from occ.agent.loop import Agent, check_history
from occ.agent.prompts import SKILLS_HEADING
from occ.config import OccConfig, SkillsConfig
from occ.permissions import PermissionManager
from occ.skills.loader import discover_skills
from occ.skills.model import SkillIssue
from occ.skills.registry import SkillRegistry
from occ.skills.session import SkillLoader
from occ.tools.registry import ToolRegistry
from occ.tools.skill import slash_command_message
from occ.ui.repl import HELP_TEXT, Repl, parse_input
from tests.conftest import EchoTool, FakeLLM, turn


def write_skill(root: Path, name: str, description: str = "", body: str = "1. Do it.") -> None:
    path = root / name / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    description = description or f"The {name} skill. Use when asked."
    path.write_text(f"---\nname: {name}\ndescription: {description}\n---\n{body}\n", "utf-8")


class Session:
    """A REPL over a FakeLLM-backed agent whose skills come from a temporary user folder."""

    def __init__(self, tmp_path: Path, fake_llm: FakeLLM, issues: list[SkillIssue] | None = None):
        self.user_dir = tmp_path / "user-skills"
        self.user_dir.mkdir(exist_ok=True)
        self.loader = SkillLoader(
            SkillsConfig(),
            project_root=tmp_path / "project",
            trust=None,
            ask=None,
            builtin_dir=tmp_path / "no-builtin",
            user_dir=self.user_dir,
        )
        loaded = self.loader.load()
        self.agent = Agent(
            fake_llm,
            ToolRegistry([EchoTool()]),
            PermissionManager(ask=None, yolo=True),
            OccConfig(),
            emit=lambda event: None,
            cwd=tmp_path,
            skills=SkillRegistry(loaded.skills),
        )
        self.console = Console(record=True, width=200, file=_NullFile())
        self.lines: list[str] = []
        self.repl = Repl(
            agent=self.agent,
            console=self.console,
            read_line=self._read,
            banner="occ test",
            skill_loader=self.loader,
            skill_issues=issues if issues is not None else loaded.issues,
        )

    def _read(self) -> str:
        if not self.lines:
            raise EOFError
        return self.lines.pop(0)

    def run(self, *lines: str) -> str:
        """Feed lines to the REPL; return what it printed for them."""
        self.lines = list(lines)
        self.repl.run()
        return self.console.export_text(clear=True)


class _NullFile:
    def write(self, text: str) -> int:
        return len(text)

    def flush(self) -> None:
        return None

    def isatty(self) -> bool:
        return False


@pytest.fixture
def make_session(tmp_path: Path, fake_llm: FakeLLM):  # noqa: ANN201
    def factory(*skills: str, issues: list[SkillIssue] | None = None) -> Session:
        user_dir = tmp_path / "user-skills"
        for name in skills:
            write_skill(user_dir, name)
        return Session(tmp_path, fake_llm, issues)

    return factory


def user_messages(fake_llm: FakeLLM, request: int = 0) -> list[str]:
    return [m["content"] for m in fake_llm.requests[request]["messages"] if m["role"] == "user"]


# --- parsing --------------------------------------------------------------------------------------


def test_parse_input_splits_a_skill_command_and_its_arguments() -> None:
    assert parse_input("/release-notes 1.3") == ("release-notes", "1.3")
    assert parse_input("/release-notes   for 1.3, please ") == ("release-notes", "for 1.3, please")
    assert parse_input("/skills reload") == ("skills", "reload")


# --- /<skill-name> -------------------------------------------------------------------------------


def test_a_skill_command_sends_the_agreed_user_message(
    make_session: object, fake_llm: FakeLLM, tmp_path: Path
) -> None:
    session = make_session("release-notes")  # type: ignore[operator]
    fake_llm.script(turn(content="RELEASE 1.3 ::\nEND"))

    session.run("/release-notes 1.3")

    skill = session.agent.skills.get("release-notes")
    assert skill is not None
    assert user_messages(fake_llm) == [slash_command_message(skill, "1.3", 8000)]
    message = user_messages(fake_llm)[0]
    assert message.startswith('Use the skill "release-notes" for this request.')
    assert f"Skill folder: {tmp_path / 'user-skills' / 'release-notes'}" in message
    assert "<skill>\n1. Do it.\n</skill>" in message
    assert message.endswith("\n\nRequest: 1.3")
    check_history(session.agent.history)


def test_a_skill_command_without_arguments_says_so(make_session: object, fake_llm: FakeLLM) -> None:
    session = make_session("release-notes")  # type: ignore[operator]
    fake_llm.script(turn(content="ok"))

    session.run("/release-notes")

    assert user_messages(fake_llm)[0].endswith("Request: (no further details)")


def test_the_skill_command_keeps_the_case_of_the_arguments(
    make_session: object, fake_llm: FakeLLM
) -> None:
    session = make_session("release-notes")  # type: ignore[operator]
    fake_llm.script(turn(content="ok"))

    session.run("/Release-Notes Version ONE")

    assert user_messages(fake_llm)[0].endswith("Request: Version ONE")


def test_a_builtin_command_wins_over_a_skill_with_the_same_name(
    make_session: object, fake_llm: FakeLLM
) -> None:
    session = make_session("help", "clear")  # type: ignore[operator]
    assert session.agent.skills.get("help") is not None

    shown = session.run("/help", "/clear")

    assert fake_llm.requests == []  # neither line became a turn
    assert HELP_TEXT.splitlines()[0] in shown
    assert "conversation cleared." in shown


def test_an_unknown_command_points_to_skills(make_session: object, fake_llm: FakeLLM) -> None:
    session = make_session("release-notes")  # type: ignore[operator]

    shown = session.run("/relese-notes 1.3")

    assert fake_llm.requests == []
    assert "unknown command /relese-notes" in shown
    assert "Type /help for the list of commands, or a skill name; see /skills." in shown


def test_help_lists_the_skill_commands() -> None:
    assert "/skills " in HELP_TEXT
    assert "/skills reload" in HELP_TEXT
    assert "/<skill-name>" in HELP_TEXT


# --- /skills --------------------------------------------------------------------------------------


def test_skills_lists_name_source_and_description_then_problems(
    make_session: object, tmp_path: Path
) -> None:
    issue = SkillIssue(tmp_path / "bad" / "SKILL.md", "no frontmatter: the file must start ...")
    session = make_session("word-stats", "release-notes", issues=[issue])  # type: ignore[operator]

    shown = session.run("/skills")

    lines = [line for line in shown.splitlines() if line.strip()]
    assert lines[1] == "  release-notes  (user)  The release-notes skill. Use when asked."
    assert lines[2] == "  word-stats     (user)  The word-stats skill. Use when asked."
    assert f"problem: {tmp_path / 'bad' / 'SKILL.md'}: no frontmatter" in lines[3]


def test_skills_shows_the_first_line_of_a_long_description_shortened(
    tmp_path: Path, fake_llm: FakeLLM
) -> None:
    write_skill(tmp_path / "user-skills", "long", description="word " * 60)
    session = Session(tmp_path, fake_llm)

    shown = session.run("/skills")

    line = next(line for line in shown.splitlines() if "(user)" in line)
    assert line.endswith("…")
    assert len(line.split("(user)  ")[1]) <= 100


def test_skills_with_none_loaded_says_so(make_session: object) -> None:
    session = make_session()  # type: ignore[operator]
    assert "no skills are loaded." in session.run("/skills")


def test_skills_with_an_unknown_option_explains_the_two_forms(make_session: object) -> None:
    session = make_session("a")  # type: ignore[operator]
    assert "Use /skills or /skills reload." in session.run("/skills relaod")


# --- /skills reload and history[0] ----------------------------------------------------------------


def test_skills_reload_leaves_history_0_unchanged_until_clear(
    make_session: object, fake_llm: FakeLLM, tmp_path: Path
) -> None:
    session = make_session("old-skill")  # type: ignore[operator]
    fake_llm.script(turn(content="one"), turn(content="two"), turn(content="three"))
    session.run("first message")
    system_before = copy.deepcopy(session.agent.history[0])
    history_before = copy.deepcopy(session.agent.history)

    write_skill(tmp_path / "user-skills", "new-skill")
    shown = session.run("/skills reload", "second message")

    assert "reloaded 2 skills; skill changes take effect after /clear." in shown
    assert session.agent.history[0] == system_before
    assert session.agent.history[: len(history_before)] == history_before
    assert fake_llm.requests[1]["messages"][0] == system_before
    assert "new-skill" not in session.agent.history[0]["content"]
    assert "new-skill" not in session.run("/skills").split("/skills reload found")[0]

    session.run("/clear", "third message")

    assert "new-skill" in session.agent.history[0]["content"]
    assert "- new-skill:" in fake_llm.requests[2]["messages"][0]["content"]
    assert "new-skill" in session.run("/skills")


def test_skills_reload_tells_about_pending_changes_in_the_list(
    make_session: object, tmp_path: Path
) -> None:
    session = make_session("a")  # type: ignore[operator]
    write_skill(tmp_path / "user-skills", "b")
    session.run("/skills reload")

    shown = session.run("/skills")

    assert "/skills reload found 2 skills; skill changes take effect after /clear." in shown


def test_skills_reload_shows_new_problems(make_session: object, tmp_path: Path) -> None:
    session = make_session("a")  # type: ignore[operator]
    broken = tmp_path / "user-skills" / "broken" / "SKILL.md"
    broken.parent.mkdir()
    broken.write_text("not a skill", encoding="utf-8")

    shown = session.run("/skills reload")

    assert "skill problem:" in shown and "no frontmatter" in shown
    assert "no frontmatter" in session.run("/skills")


def test_a_skill_removed_by_reload_is_gone_after_clear(
    make_session: object, fake_llm: FakeLLM, tmp_path: Path
) -> None:
    import shutil

    session = make_session("only")  # type: ignore[operator]
    shutil.rmtree(tmp_path / "user-skills" / "only")
    fake_llm.script(turn(content="ok"))

    session.run("/skills reload", "/clear", "hi")

    assert SKILLS_HEADING not in session.agent.history[0]["content"]
    assert [t["function"]["name"] for t in fake_llm.requests[0]["tools"]] == ["echo"]


def test_skills_reload_without_a_loader_says_it_cannot(fake_llm: FakeLLM, tmp_path: Path) -> None:
    skills, _ = discover_skills(tmp_path / "x", tmp_path / "y", None)
    agent = Agent(
        fake_llm,
        ToolRegistry([EchoTool()]),
        PermissionManager(ask=None, yolo=True),
        OccConfig(),
        emit=lambda event: None,
        cwd=tmp_path,
        skills=SkillRegistry(skills),
    )
    console = Console(record=True, width=120, file=_NullFile())
    lines = iter(["/skills reload"])

    def read() -> str:
        try:
            return next(lines)
        except StopIteration:
            raise EOFError from None

    Repl(agent=agent, console=console, read_line=read, banner="b").run()

    assert "skills cannot be reloaded in this session." in console.export_text()
