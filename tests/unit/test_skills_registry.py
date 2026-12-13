"""The skills registry, the index, the skill tool and the system prompt (Phase 3 T3)."""

from __future__ import annotations

import copy
import sys
from datetime import date
from pathlib import Path

import pytest

from occ.agent.loop import Agent, check_history
from occ.agent.prompts import SKILLS_HEADING, SKILLS_INSTRUCTION, build_system_prompt
from occ.config import AgentConfig, OccConfig
from occ.permissions import PermissionManager
from occ.skills.model import Skill, SkillSource
from occ.skills.registry import ELLIPSIS, SkillRegistry, shorten
from occ.tools.base import ToolContext
from occ.tools.registry import ToolRegistry, default_tools
from occ.tools.skill import SkillArgs, SkillTool, skill_body, slash_command_message
from tests.conftest import EchoTool, FakeLLM, call, turn


def make_skill(
    name: str,
    source: SkillSource = "user",
    description: str = "Does a thing.",
    body: str = "1. Do it.",
    folder: Path | None = None,
) -> Skill:
    return Skill(
        name=name,
        description=description,
        body=body,
        folder=folder or Path(f"/skills/{name}"),
        source=source,
        extra={},
    )


def ctx(tmp_path: Path, skill_limit: int | None = None) -> ToolContext:
    limits = {"skill": skill_limit} if skill_limit is not None else {}
    cfg = OccConfig(agent=AgentConfig(tool_output_limits=limits))
    return ToolContext(cwd=tmp_path, config=cfg)


# --- shorten and index_text -----------------------------------------------------------------------


def test_shorten_keeps_text_that_fits() -> None:
    assert shorten("Short and sweet.", 160) == "Short and sweet."


def test_shorten_cuts_on_a_word_boundary_with_an_ellipsis() -> None:
    text = "Research a topic on the web and answer with cited sources."

    short = shorten(text, 30)

    assert short == "Research a topic on the web" + ELLIPSIS
    assert len(short) <= 30


def test_shorten_does_not_end_on_punctuation_before_the_ellipsis() -> None:
    assert shorten("alpha, beta, gamma, delta", 14) == "alpha, beta" + ELLIPSIS


def test_shorten_cuts_inside_a_single_long_word() -> None:
    short = shorten("x" * 50, 10)
    assert short == "x" * 9 + ELLIPSIS
    assert len(short) == 10


def test_shorten_flattens_line_breaks() -> None:
    assert shorten("one\n  two\tthree", 160) == "one two three"


@pytest.mark.parametrize("limit", [10, 37, 80, 160])
def test_shorten_never_exceeds_the_limit(limit: int) -> None:
    text = "When the user asks for release notes or a changelog summary, " * 5
    assert len(shorten(text, limit)) <= limit


def test_index_lists_project_then_user_then_builtin_each_alphabetical() -> None:
    registry = SkillRegistry(
        [
            make_skill("b-builtin", "builtin"),
            make_skill("a-builtin", "builtin"),
            make_skill("z-user", "user"),
            make_skill("c-user", "user"),
            make_skill("y-project", "project"),
            make_skill("d-project", "project"),
        ]
    )

    lines = registry.index_text(15, 160).splitlines()

    assert [line.split(":")[0] for line in lines] == [
        "- d-project",
        "- y-project",
        "- c-user",
        "- z-user",
        "- a-builtin",
        "- b-builtin",
    ]


def test_index_lines_use_the_shortened_description() -> None:
    long = "Write release notes from CHANGES.txt. Use when the user asks for release notes."
    registry = SkillRegistry([make_skill("release-notes", description=long)])

    assert registry.index_text(15, 40) == f"- release-notes: {shorten(long, 40)}"
    assert registry.index_text(15, 40).endswith(ELLIPSIS)


def test_index_says_how_many_more_are_left_out() -> None:
    registry = SkillRegistry([make_skill(f"skill-{n:02d}") for n in range(20)])

    lines = registry.index_text(15, 160).splitlines()

    assert len(lines) == 16
    assert lines[-1] == "(and 5 more; the user can list them with /skills)"
    assert lines[0].startswith("- skill-00:")
    assert lines[14].startswith("- skill-14:")


def test_an_empty_registry_gives_an_empty_index() -> None:
    assert SkillRegistry([]).index_text(15, 160) == ""


def test_the_registry_sorts_and_refuses_duplicates() -> None:
    registry = SkillRegistry([make_skill("b"), make_skill("a")])
    assert [skill.name for skill in registry.all()] == ["a", "b"]
    assert registry.get("a") is not None and registry.get("missing") is None
    with pytest.raises(ValueError, match="duplicate"):
        SkillRegistry([make_skill("a"), make_skill("a", "builtin")])


# --- the skill tool -------------------------------------------------------------------------------


def test_the_tool_returns_the_header_the_folder_and_the_body(tmp_path: Path) -> None:
    folder = tmp_path / "word-stats"
    folder.mkdir()
    for name in ("SKILL.md", "count.py", "template.md"):
        (folder / name).write_text("x", encoding="utf-8")
    (folder / "data").mkdir()
    skill = make_skill("word-stats", "project", body="1. Run count.py.", folder=folder)
    tool = SkillTool(SkillRegistry([skill]))

    result = tool.run(SkillArgs(name="word-stats"), ctx(tmp_path))

    assert result.is_error is False
    assert result.output == (
        "Skill: word-stats   (source: project)\n"
        f"Folder: {folder}\n"
        "Files in folder: SKILL.md, count.py, data/, template.md\n"
        "Use the folder path above for any file or script this skill mentions.\n"
        "---\n"
        "1. Run count.py."
    )


def test_the_file_list_is_capped_at_20(tmp_path: Path) -> None:
    folder = tmp_path / "many"
    folder.mkdir()
    for n in range(25):
        (folder / f"f{n:02d}.txt").write_text("x", encoding="utf-8")
    tool = SkillTool(SkillRegistry([make_skill("many", folder=folder)]))

    output = tool.run(SkillArgs(name="many"), ctx(tmp_path)).output

    files_line = next(line for line in output.splitlines() if line.startswith("Files in folder:"))
    assert files_line.count(".txt") == 20
    assert "f19.txt, and 5 more" in files_line
    assert "f20.txt" not in files_line


def test_an_over_long_body_is_cut_with_the_read_file_hint(tmp_path: Path) -> None:
    body = "\n".join(f"step {n}: " + "x" * 90 for n in range(200))  # about 20,000 characters
    skill = make_skill("long", body=body, folder=tmp_path)
    tool = SkillTool(SkillRegistry([skill]))

    output = tool.run(SkillArgs(name="long"), ctx(tmp_path)).output

    shown_body = output.split("---\n", 1)[1]
    assert shown_body.startswith("step 0: ")
    assert len(shown_body) < 8000 + 200
    assert shown_body.endswith(
        f"[... rest of SKILL.md not shown; read it with read_file {tmp_path / 'SKILL.md'} "
        "if needed]"
    )
    assert "step 199" not in shown_body


def test_the_body_limit_comes_from_the_config(tmp_path: Path) -> None:
    skill = make_skill("long", body="a" * 500, folder=tmp_path)
    tool = SkillTool(SkillRegistry([skill]))

    output = tool.run(SkillArgs(name="long"), ctx(tmp_path, skill_limit=100)).output

    assert "a" * 100 in output and "a" * 101 not in output
    assert "rest of SKILL.md not shown" in output
    assert OccConfig().agent.tool_output_limits["skill"] == 8000


def test_a_body_that_fits_is_not_cut() -> None:
    skill = make_skill("short", body="x" * 8000)
    assert skill_body(skill, 8000) == "x" * 8000


def test_an_unknown_name_lists_the_available_skills(tmp_path: Path) -> None:
    tool = SkillTool(SkillRegistry([make_skill("beta"), make_skill("alpha")]))

    result = tool.run(SkillArgs(name="gamma"), ctx(tmp_path))

    assert result.is_error is True
    assert result.output == 'ERROR: there is no skill called "gamma". Available skills: alpha, beta'


def test_an_unknown_name_lists_at_most_15_skills(tmp_path: Path) -> None:
    tool = SkillTool(SkillRegistry([make_skill(f"s{n:02d}") for n in range(20)]))

    output = tool.run(SkillArgs(name="nope"), ctx(tmp_path)).output

    assert "s14" in output and "s15" not in output
    assert output.endswith(", and 5 more")


@pytest.mark.parametrize("typed", ["Word-Stats", " word-stats ", "/word-stats"])
def test_small_slips_in_the_name_still_find_the_skill(tmp_path: Path, typed: str) -> None:
    tool = SkillTool(SkillRegistry([make_skill("word-stats", folder=tmp_path)]))

    assert tool.run(SkillArgs(name=typed), ctx(tmp_path)).is_error is False


def test_the_tool_never_asks_for_permission(tmp_path: Path) -> None:
    tool = SkillTool(SkillRegistry([make_skill("a")]))
    assert tool.needs_permission(SkillArgs(name="a"), ctx(tmp_path)) is False
    assert tool.describe_call(SkillArgs(name="a")) == "skill a"


def test_the_tool_schema_has_no_docstring_description() -> None:
    schema = SkillTool(SkillRegistry([make_skill("a")])).schema()

    assert schema["function"]["name"] == "skill"
    assert "description" not in schema["function"]["parameters"]
    assert schema["function"]["parameters"]["required"] == ["name"]


def test_the_slash_command_message_has_the_agreed_format() -> None:
    skill = make_skill("release-notes", body="1. Read CHANGES.txt.", folder=Path("/p/rn"))

    assert slash_command_message(skill, " 1.3 ", 8000) == (
        'Use the skill "release-notes" for this request. Its instructions are below.\n'
        "Skill folder: /p/rn\n"
        "<skill>\n"
        "1. Read CHANGES.txt.\n"
        "</skill>\n"
        "\n"
        "Request: 1.3"
    )
    assert slash_command_message(skill, "", 8000).endswith("Request: (no further details)")


# --- the system prompt ----------------------------------------------------------------------------


def prompt(index: str = "") -> str:
    return build_system_prompt(
        Path("/w"),
        date(2026, 1, 2),
        ["run_command", "skill"],
        environment="Linux",
        skills_index=index,
    )


def test_the_skills_section_follows_the_tool_list() -> None:
    index = "- web-research: Research a topic on the web…"
    lines = prompt(index).splitlines()

    tools_at = next(i for i, line in enumerate(lines) if line.startswith("Tools available:"))
    assert lines[tools_at + 1 :] == [SKILLS_HEADING, index, SKILLS_INSTRUCTION]
    assert SKILLS_HEADING == "Skills (instructions for specific tasks):"
    assert SKILLS_INSTRUCTION == (
        "When a request matches a skill, call the skill tool with its name first, then follow "
        "the instructions it returns."
    )


def test_no_index_means_no_skills_section() -> None:
    text = prompt("")
    assert "Skills" not in text and "skill tool" not in text


# --- the agent: registration and history[0] -------------------------------------------------------


def make_agent(fake_llm: FakeLLM, tmp_path: Path, skills: SkillRegistry | None) -> Agent:
    return Agent(
        fake_llm,
        ToolRegistry([EchoTool()]),
        PermissionManager(ask=None, yolo=True),
        OccConfig(),
        emit=lambda event: None,
        cwd=tmp_path,
        skills=skills,
    )


@pytest.mark.parametrize("skills", [None, SkillRegistry([])])
def test_no_skills_means_no_skill_tool_and_no_skills_section(
    fake_llm: FakeLLM, tmp_path: Path, skills: SkillRegistry | None
) -> None:
    fake_llm.script(turn(content="hi"))
    agent = make_agent(fake_llm, tmp_path, skills)

    agent.run_turn("hello")

    tool_names = [tool["function"]["name"] for tool in fake_llm.requests[0]["tools"]]
    assert tool_names == ["echo"]
    system = agent.history[0]["content"]
    assert SKILLS_HEADING not in system
    assert "skill" not in system.split("Tools available:")[1]


def test_skills_add_the_tool_last_and_the_index_to_the_prompt(
    fake_llm: FakeLLM, tmp_path: Path
) -> None:
    fake_llm.script(turn(content="hi"))
    agent = make_agent(
        fake_llm, tmp_path, SkillRegistry([make_skill("web-research", "builtin", "Research it.")])
    )

    agent.run_turn("hello")

    tool_names = [tool["function"]["name"] for tool in fake_llm.requests[0]["tools"]]
    assert tool_names == ["echo", "skill"]
    system = agent.history[0]["content"]
    assert "Tools available: echo, skill." in system
    assert f"{SKILLS_HEADING}\n- web-research: Research it.\n{SKILLS_INSTRUCTION}" in system


def test_the_model_can_call_the_skill_tool_and_gets_the_body(
    fake_llm: FakeLLM, tmp_path: Path
) -> None:
    skill = make_skill("release-notes", "project", body="RELEASE <version> ::", folder=tmp_path)
    fake_llm.script(
        turn(tool_calls=[call("skill", {"name": "release-notes"})]),
        turn(content="RELEASE 1.2 ::\nEND"),
    )
    agent = make_agent(fake_llm, tmp_path, SkillRegistry([skill]))

    outcome = agent.run_turn("write release notes for 1.2")

    assert outcome.stop_reason == "answered"
    tool_message = next(m for m in agent.history if m["role"] == "tool")
    assert "Skill: release-notes   (source: project)" in tool_message["content"]
    assert tool_message["content"].endswith("RELEASE <version> ::")
    check_history(agent.history)


def test_reloaded_skills_leave_history_0_alone_until_clear(
    fake_llm: FakeLLM, tmp_path: Path
) -> None:
    fake_llm.script(turn(content="one"), turn(content="two"), turn(content="three"))
    agent = make_agent(fake_llm, tmp_path, SkillRegistry([make_skill("old-skill")]))
    agent.run_turn("first")
    before = copy.deepcopy(agent.history)

    agent.replace_skills_at_next_clear(SkillRegistry([make_skill("new-skill")]))
    agent.run_turn("second")

    assert agent.history[: len(before)] == before  # append-only: history[0] untouched
    assert agent.history[0] == before[0]
    assert fake_llm.requests[1]["messages"][0] == before[0]
    assert [t["function"]["name"] for t in fake_llm.requests[1]["tools"]] == ["echo", "skill"]
    assert agent.skills.names() == ["old-skill"]
    assert agent.pending_skills is not None

    agent.reset()
    agent.run_turn("third")

    assert "new-skill" in agent.history[0]["content"]
    assert "old-skill" not in agent.history[0]["content"]
    assert agent.skills.names() == ["new-skill"]
    assert agent.pending_skills is None
    assert fake_llm.requests[2]["messages"][0] == agent.history[0]


def test_clear_without_a_reload_keeps_the_same_system_prompt(
    fake_llm: FakeLLM, tmp_path: Path
) -> None:
    agent = make_agent(fake_llm, tmp_path, SkillRegistry([make_skill("a")]))
    first = agent.history[0]

    agent.reset()

    assert agent.history == [first]


def test_reloading_to_no_skills_removes_the_tool_at_clear(
    fake_llm: FakeLLM, tmp_path: Path
) -> None:
    fake_llm.script(turn(content="ok"))
    agent = make_agent(fake_llm, tmp_path, SkillRegistry([make_skill("a")]))
    agent.replace_skills_at_next_clear(SkillRegistry([]))

    agent.reset()
    agent.run_turn("hi")

    assert [t["function"]["name"] for t in fake_llm.requests[0]["tools"]] == ["echo"]
    assert SKILLS_HEADING not in agent.history[0]["content"]


def test_the_default_tools_plus_the_skill_tool_have_no_docstring_descriptions() -> None:
    tools = [*default_tools(), SkillTool(SkillRegistry([make_skill("a")]))]
    for schema in ToolRegistry(tools).schemas():
        assert "description" not in schema["function"]["parameters"], schema["function"]["name"]


# --- the token budget script (measured with /tokenize when the server runs) ---------------------


def _budget_module():  # noqa: ANN202
    import importlib.util

    path = Path(__file__).resolve().parents[2] / "scripts" / "token_budget.py"
    spec = importlib.util.spec_from_file_location("token_budget", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up while being created
    spec.loader.exec_module(module)
    return module


def test_the_budget_script_measures_the_three_skill_cases() -> None:
    from occ.config import SkillsConfig

    texts = _budget_module().budget_texts(SkillsConfig())

    assert SKILLS_HEADING not in texts.prompt
    assert texts.builtin_prompt.startswith(texts.prompt.split("Tools available:")[0])
    assert texts.builtin_count == 2
    assert SKILLS_HEADING in texts.builtin_prompt
    assert "- web-research:" in texts.builtin_prompt
    max_lines = texts.max_prompt.split(SKILLS_HEADING + "\n")[1].splitlines()[:-1]
    assert len(max_lines) == 15
    for line in max_lines:
        description = line.split(": ", 1)[1]
        assert len(description) <= 160
        assert description.endswith(ELLIPSIS)  # the filler is longer, so every line is cut
    assert any(name == "skill" for name, _ in texts.tools)
