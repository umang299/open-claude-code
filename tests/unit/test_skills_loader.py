"""The skill loader (Phase 3 T1): real MiniCPM skills, every bad case, priority and nesting."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from occ.skills.loader import MAX_BODY_CHARS, discover_skills, parse_skill_file, scan_skills_dir
from occ.skills.model import Skill, SkillIssue

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "skills" / "minicpm"
MINICPM_HASHES = {
    "minicpm5-deploy-llama-cpp": "0a3eb8d68f97667c8cdd0da2abde42d251939c8e24451e24ac7350d099b7bebe",
    "minicpm5-deploy-ollama": "57a58cfc7f324bbb2709a6f333a21d2d5d413db0cfd0463e124e1af4b233e64d",
}


def write_skill(root: Path, folder: str, content: str | bytes) -> Path:
    """Write <root>/<folder>/SKILL.md byte for byte and return the file."""
    path = root / folder / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode("utf-8") if isinstance(content, str) else content)
    return path


def skill_text(
    name: str, description: str = "Does a thing. Use when asked.", body: str = ""
) -> str:
    return f"---\nname: {name}\ndescription: {description}\n---\n\n{body or '# ' + name}\n"


def messages(issues: list[SkillIssue]) -> str:
    return "\n".join(f"{issue.path}: {issue.message}" for issue in issues)


# --- the real MiniCPM skills -------------------------------------------------------------------


def test_the_minicpm_fixtures_are_unchanged_copies() -> None:
    for name, expected in MINICPM_HASHES.items():
        data = (FIXTURES / name / "SKILL.md").read_bytes()
        assert hashlib.sha256(data).hexdigest() == expected, name


def test_both_minicpm_skills_load_unchanged() -> None:
    skills, issues = scan_skills_dir(FIXTURES, "user")

    assert issues == []
    by_name = {skill.name: skill for skill in skills}
    assert sorted(by_name) == ["minicpm5-deploy-llama-cpp", "minicpm5-deploy-ollama"]

    llama = by_name["minicpm5-deploy-llama-cpp"]
    assert llama.description.startswith("Run MiniCPM5-1B or MiniCPM5-2B with llama.cpp")
    assert llama.description.endswith("or has no Python available.")
    assert llama.body.startswith("# Deploy MiniCPM5-1B and MiniCPM5-2B with llama.cpp")
    assert llama.extra == {}
    assert llama.source == "user"
    assert llama.folder == (FIXTURES / "minicpm5-deploy-llama-cpp").resolve()
    assert llama.folder.is_absolute()

    ollama = by_name["minicpm5-deploy-ollama"]
    assert ollama.description.startswith("Run MiniCPM5-1B or MiniCPM5-2B via Ollama")
    assert ollama.body.startswith("# Deploy MiniCPM5-1B and MiniCPM5-2B with Ollama")
    assert ollama.extra == {}


# --- bad cases: each gives an issue and never raises --------------------------------------------


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("# Just markdown\n", "no frontmatter"),
        ("", "no frontmatter"),
        ("---\nname: a\ndescription: b\n", "not closed"),
        ("---\n- one\n- two\n---\nbody\n", "must be a mapping"),
        ("---\njust a string\n---\nbody\n", "must be a mapping"),
        ("---\n---\nbody\n", "must be a mapping"),
        ("---\nname: no-desc\n---\nbody\n", "needs 'description'"),
        ("---\nname: empty-desc\ndescription: '  '\n---\nbody\n", "needs 'description'"),
        ("---\ndescription: no name here\n---\nbody\n", "needs 'name'"),
        ("---\nname: 42\ndescription: numbers\n---\nbody\n", "needs 'name'"),
        ("---\nname: Bad_Name\ndescription: d\n---\nbody\n", "invalid name 'Bad_Name'"),
        ("---\nname: -leading\ndescription: d\n---\nbody\n", "invalid name"),
        ("---\nname: " + "a" * 65 + "\ndescription: d\n---\nbody\n", "invalid name"),
        ("---\nname: [unclosed\ndescription: d\n---\nbody\n", "not valid YAML"),
        ("---\nname: a\n  bad: indent\n---\n", "not valid YAML"),
    ],
)
def test_bad_frontmatter_gives_an_issue(tmp_path: Path, content: str, expected: str) -> None:
    path = write_skill(tmp_path, "broken", content)

    result = parse_skill_file(path, "user")

    assert isinstance(result, SkillIssue)
    assert result.path == path
    assert expected in result.message


def test_bad_utf8_gives_an_issue(tmp_path: Path) -> None:
    path = write_skill(tmp_path, "latin1", b"---\nname: latin1\ndescription: caf\xe9\n---\nbody\n")

    result = parse_skill_file(path, "user")

    assert isinstance(result, SkillIssue)
    assert "not valid UTF-8" in result.message


def test_a_byte_order_mark_is_fine(tmp_path: Path) -> None:
    path = write_skill(tmp_path, "bom", b"\xef\xbb\xbf" + skill_text("bom").encode())

    result = parse_skill_file(path, "user")

    assert isinstance(result, Skill)
    assert result.name == "bom"


def test_crlf_line_endings_are_fine(tmp_path: Path) -> None:
    path = write_skill(
        tmp_path, "crlf", skill_text("crlf", body="step 1\nstep 2").replace("\n", "\r\n")
    )

    result = parse_skill_file(path, "user")

    assert isinstance(result, Skill)
    assert result.body == "step 1\nstep 2"


def test_an_unreadable_file_gives_an_issue(tmp_path: Path) -> None:
    # A folder named SKILL.md cannot be read as a file; this works even when tests run as root.
    path = tmp_path / "odd" / "SKILL.md"
    path.mkdir(parents=True)

    result = parse_skill_file(path, "user")

    assert isinstance(result, SkillIssue)
    assert "cannot read" in result.message


def test_other_frontmatter_keys_are_kept_in_extra(tmp_path: Path) -> None:
    text = (
        "---\nname: tools\ndescription: d\nallowed-tools: [read_file, grep]\nmodel: tiny\n"
        "---\nbody\n"
    )
    result = parse_skill_file(write_skill(tmp_path, "tools", text), "project")

    assert isinstance(result, Skill)
    assert result.extra == {"allowed-tools": ["read_file", "grep"], "model": "tiny"}
    assert result.source == "project"


def test_a_multiline_description_is_kept_whole(tmp_path: Path) -> None:
    text = "---\nname: multi\ndescription: >\n  First line\n  continues here.\n---\nbody\n"
    result = parse_skill_file(write_skill(tmp_path, "multi", text), "user")

    assert isinstance(result, Skill)
    assert result.description == "First line continues here."


def test_yaml_tags_that_run_code_are_refused(tmp_path: Path) -> None:
    text = "---\nname: evil\ndescription: !!python/object/apply:os.system ['echo hi']\n---\nx\n"
    result = parse_skill_file(write_skill(tmp_path, "evil", text), "user")

    assert isinstance(result, SkillIssue)
    assert "not valid YAML" in result.message


def test_a_name_that_differs_from_the_folder_loads_with_an_issue(tmp_path: Path) -> None:
    write_skill(tmp_path, "folder-name", skill_text("frontmatter-name"))

    skills, issues = scan_skills_dir(tmp_path, "user")

    assert [skill.name for skill in skills] == ["frontmatter-name"]
    assert len(issues) == 1
    assert "differs from the folder name 'folder-name'" in issues[0].message


def test_a_long_body_loads_with_an_issue(tmp_path: Path) -> None:
    write_skill(tmp_path / "user", "long", skill_text("long", body="x" * 25_000))

    skills, issues = discover_skills(tmp_path / "none", tmp_path / "user", None)

    assert [skill.name for skill in skills] == ["long"]
    assert len(skills[0].body) == 25_000
    assert len(issues) == 1
    assert f"more than {MAX_BODY_CHARS:,}" in issues[0].message


def test_a_builtin_command_name_loads_with_an_issue(tmp_path: Path) -> None:
    write_skill(tmp_path / "user", "help", skill_text("help"))

    skills, issues = discover_skills(tmp_path / "none", tmp_path / "user", None)

    assert [skill.name for skill in skills] == ["help"]
    assert len(issues) == 1
    assert "/help is a built-in command" in issues[0].message


def test_one_bad_skill_does_not_stop_the_others(tmp_path: Path) -> None:
    write_skill(tmp_path, "aaa-bad", "no frontmatter")
    write_skill(tmp_path, "bbb-good", skill_text("bbb-good"))
    write_skill(tmp_path, "ccc-bad", b"\xff\xfe")

    skills, issues = scan_skills_dir(tmp_path, "user")

    assert [skill.name for skill in skills] == ["bbb-good"]
    assert len(issues) == 2, messages(issues)


# --- sources, priority and layout ---------------------------------------------------------------


def test_project_beats_user_beats_builtin_with_an_issue_for_each_hidden_skill(
    tmp_path: Path,
) -> None:
    builtin, user, project = tmp_path / "builtin", tmp_path / "user", tmp_path / "project"
    write_skill(builtin, "shared", skill_text("shared", "from builtin"))
    write_skill(user, "shared", skill_text("shared", "from user"))
    write_skill(project, "shared", skill_text("shared", "from project"))
    write_skill(builtin, "only-builtin", skill_text("only-builtin"))
    write_skill(user, "user-and-builtin", skill_text("user-and-builtin", "from user"))
    write_skill(builtin, "user-and-builtin", skill_text("user-and-builtin", "from builtin"))

    skills, issues = discover_skills(builtin, user, project)

    by_name = {skill.name: skill for skill in skills}
    assert [skill.name for skill in skills] == ["only-builtin", "shared", "user-and-builtin"]
    assert by_name["shared"].source == "project"
    assert by_name["shared"].description == "from project"
    assert by_name["user-and-builtin"].source == "user"
    assert by_name["only-builtin"].source == "builtin"
    hidden = [issue.message for issue in issues]
    assert len(hidden) == 3, messages(issues)
    assert sum("the user skill 'shared' is hidden by the project skill" in m for m in hidden) == 1
    assert (
        sum("the builtin skill 'shared' is hidden by the project skill" in m for m in hidden) == 1
    )
    assert (
        sum("the builtin skill 'user-and-builtin' is hidden by the user skill" in m for m in hidden)
        == 1
    )


def test_nested_skill_folders_are_not_loaded(tmp_path: Path) -> None:
    write_skill(tmp_path / "a", "b", skill_text("b"))  # skills/a/b/SKILL.md; a/ has no SKILL.md
    write_skill(tmp_path, "top", skill_text("top"))

    skills, issues = scan_skills_dir(tmp_path, "user")

    assert [skill.name for skill in skills] == ["top"]
    assert issues == []


def test_files_and_folders_without_skill_md_are_ignored(tmp_path: Path) -> None:
    (tmp_path / "README.md").write_text("not a skill", encoding="utf-8")
    (tmp_path / "empty-folder").mkdir()
    (tmp_path / "lowercase").mkdir()
    (tmp_path / "lowercase" / "skill.md").write_text(skill_text("lowercase"), encoding="utf-8")

    assert scan_skills_dir(tmp_path, "user") == ([], [])


def test_project_dir_none_loads_no_project_skills(tmp_path: Path) -> None:
    project = tmp_path / "project"
    write_skill(project, "secret", skill_text("secret"))
    write_skill(tmp_path / "user", "mine", skill_text("mine"))

    skills, issues = discover_skills(tmp_path / "builtin", tmp_path / "user", None)

    assert [skill.name for skill in skills] == ["mine"]
    assert issues == []


def test_missing_folders_mean_no_skills(tmp_path: Path) -> None:
    assert discover_skills(tmp_path / "a", tmp_path / "b", tmp_path / "c") == ([], [])


def test_the_builtin_skills_shipped_with_occ_load_without_issues() -> None:
    from occ.skills import BUILTIN_SKILLS_DIR

    skills, issues = discover_skills(BUILTIN_SKILLS_DIR, Path("/nonexistent"), None)

    assert issues == [], messages(issues)
    assert all(skill.source == "builtin" for skill in skills)
