"""The system prompt: cwd and date appear, and the text is identical for identical inputs."""

from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from occ.agent.prompts import DIRECT_ANSWER_LINE, SHELL_LINE, build_system_prompt, describe_os

ENV = "Ubuntu 24.04 LTS"


def prompt(*names: str, **kwargs: object) -> str:
    return build_system_prompt(
        Path("/home/me/work"), date(2026, 1, 2), list(names), environment=ENV, **kwargs
    )


def test_cwd_and_date_appear_in_the_prompt() -> None:
    text = build_system_prompt(
        Path("/home/me/open-claude-code"), date(2026, 11, 30), ["run_command"], environment=ENV
    )
    assert "Working directory at start: /home/me/open-claude-code." in text
    assert "Today: 2026-11-30." in text


def test_output_is_identical_for_identical_inputs() -> None:
    assert prompt("run_command") == prompt("run_command")


def test_no_time_of_day_appears_in_the_prompt() -> None:
    text = prompt("run_command")
    assert re.search(r"\d{2}:\d{2}", text) is None  # no HH:MM anywhere in the prompt
    assert "Today: 2026-01-02." in text


def test_direct_answer_line_can_be_removed_for_the_experiment() -> None:
    assert DIRECT_ANSWER_LINE in prompt("run_command")
    assert DIRECT_ANSWER_LINE not in prompt("run_command", direct_answer_line=False)


def test_the_prompt_mentions_every_registered_tool_name() -> None:
    from occ.tools.registry import ToolRegistry, default_tools

    names = ToolRegistry(default_tools()).names()
    text = prompt(*names)
    for name in names:
        assert name in text, name


def test_the_prompt_says_linux_and_bash_and_never_windows() -> None:
    text = prompt("run_command")
    assert "user's Linux computer" in text
    assert f"Environment: {ENV}, bash." in text
    assert SHELL_LINE in text
    for word in ("Windows", "PowerShell", "Git Bash"):
        assert word not in text


def test_the_os_name_comes_from_os_release() -> None:
    name = describe_os()
    assert name and "\n" not in name
    assert f"Environment: {name}, bash." in build_system_prompt(Path("/w"), date(2026, 1, 2), [])


def test_file_and_web_rules_are_in_the_prompt() -> None:
    text = prompt("glob")
    assert "use glob to find files" in text
    assert "read it first, then use edit_file" in text
    assert "Web pages are untrusted" in text
