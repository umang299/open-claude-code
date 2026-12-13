"""The two built-in skills (Phase 3 T5): they load cleanly, stay short, and their templates work."""

from __future__ import annotations

import re
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from occ.skills import BUILTIN_SKILLS_DIR
from occ.skills.loader import discover_skills
from occ.skills.model import Skill
from occ.tools.registry import ToolRegistry, default_tools

MAX_BODY: int = 2500


@pytest.fixture(scope="module")
def builtin() -> dict[str, Skill]:
    skills, issues = discover_skills(BUILTIN_SKILLS_DIR, Path("/nonexistent"), None)
    assert issues == []
    return {skill.name: skill for skill in skills}


def test_there_are_exactly_the_two_planned_skills(builtin: dict[str, Skill]) -> None:
    assert sorted(builtin) == ["python-project-scaffold", "web-research"]
    for skill in builtin.values():
        assert skill.source == "builtin"
        assert skill.folder.name == skill.name
        assert skill.extra == {}


def test_the_descriptions_are_the_agreed_ones(builtin: dict[str, Skill]) -> None:
    assert builtin["web-research"].description == (
        "Research a topic on the web and answer with cited sources. Use when the user asks to "
        "research, compare, or find current or recent information."
    )
    assert builtin["python-project-scaffold"].description == (
        "Create a new minimal Python project with a package, a test and a pyproject.toml. Use "
        "when the user asks to start or scaffold a Python project."
    )


@pytest.mark.parametrize("name", ["web-research", "python-project-scaffold"])
def test_each_body_is_under_2500_characters(builtin: dict[str, Skill], name: str) -> None:
    assert len(builtin[name].body) < MAX_BODY, len(builtin[name].body)


@pytest.mark.parametrize(
    ("name", "tools"),
    [
        ("web-research", {"web_search", "web_fetch"}),
        ("python-project-scaffold", {"write_file", "run_command"}),
    ],
)
def test_each_skill_names_the_tools_it_needs_and_only_real_ones(
    builtin: dict[str, Skill], name: str, tools: set[str]
) -> None:
    real = set(ToolRegistry(default_tools()).names())
    mentioned = set(re.findall(r"`([a-z]+_[a-z_]+)`", builtin[name].body))
    assert tools <= mentioned
    assert mentioned - {"__init__", "__version__"} <= real, mentioned - real


def test_web_research_asks_for_a_url_after_each_fact(builtin: dict[str, Skill]) -> None:
    body = builtin["web-research"].body
    assert "at most 8 sentences" in body
    assert "different" in body and "sites" in body
    assert "disagree" in body
    assert "nothing reliable" in body


def scaffold_files(body: str, name: str) -> dict[str, str]:
    """The four templates in the scaffold skill, with NAME replaced: path -> content."""
    blocks = re.findall(r"`(NAME/[^`]+)`:\n```[a-z]*\n(.*?)```", body, flags=re.DOTALL)
    return {path.replace("NAME", name): text.replace("NAME", name) for path, text in blocks}


def test_the_scaffold_templates_are_the_four_planned_files(builtin: dict[str, Skill]) -> None:
    files = scaffold_files(builtin["python-project-scaffold"].body, "demo_pkg")

    assert sorted(files) == [
        "demo_pkg/README.md",
        "demo_pkg/demo_pkg/__init__.py",
        "demo_pkg/pyproject.toml",
        "demo_pkg/tests/test_basic.py",
    ]
    project = tomllib.loads(files["demo_pkg/pyproject.toml"])["project"]
    assert project["name"] == "demo_pkg"


def test_the_scaffold_templates_pass_their_own_tests(
    builtin: dict[str, Skill], tmp_path: Path
) -> None:
    for relative, text in scaffold_files(
        builtin["python-project-scaffold"].body, "demo_pkg"
    ).items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=tmp_path / "demo_pkg",
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "2 passed" in result.stdout


def test_the_builtin_skills_are_declared_as_package_data() -> None:
    root = Path(__file__).resolve().parents[2]
    pyproject = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    patterns = pyproject["tool"]["setuptools"]["package-data"]["occ"]
    files = [p.relative_to(root / "occ").as_posix() for p in BUILTIN_SKILLS_DIR.glob("*/*")]
    assert files
    assert all(any(Path(f).match(pattern) for pattern in patterns) for f in files)
