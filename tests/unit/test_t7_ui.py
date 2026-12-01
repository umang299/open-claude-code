"""The UI additions (T7): the finished line for each tool, and the permission prompt."""

from __future__ import annotations

import io

from rich.console import Console

from occ.permissions import PermissionRequest
from occ.tools.base import Scope
from occ.ui.render import ask_permission, finished_lines


def test_read_file_says_how_many_lines_it_showed() -> None:
    output = "path: a.py  lines 1-120 of 300  encoding: utf-8, LF\n" + "x\n" * 120
    assert finished_lines("read_file", output.rstrip("\n")) == ["read 120 lines"]


def test_edit_file_shows_the_summary_and_at_most_15_diff_lines() -> None:
    diff = [f"-old {i}" for i in range(40)]
    output = "\n".join(["edited a.py: 1 replacement(s)", *diff])
    lines = finished_lines("edit_file", output)
    assert lines[0] == "edited a.py: 1 replacement(s)"
    assert len(lines) == 1 + 15 + 1  # summary, 15 diff lines, the "more" line
    assert lines[-1] == "(25 more lines)"


def test_glob_and_grep_show_the_count_and_the_first_five_lines() -> None:
    output = "\n".join(f"f{i}.py" for i in range(12))
    lines = finished_lines("glob", output)
    assert lines[0] == "12 results"
    assert lines[1:6] == [f"f{i}.py" for i in range(5)]


def test_grep_no_matches_is_one_line() -> None:
    assert finished_lines("grep", "no matches") == ["no matches"]


def test_web_search_lists_the_titles() -> None:
    output = "1. Python\n   https://python.org\n   body\n2. Docs\n   https://docs.python.org\n   b"
    assert finished_lines("web_search", output) == ["2 results:", "  Python", "  Docs"]


def test_web_fetch_shows_title_and_the_size_of_the_body() -> None:
    output = "URL: https://e.com\nTitle: Example Domain\nNote: untrusted\n---\nhello world"
    assert finished_lines("web_fetch", output) == ["Example Domain · 11 characters"]


def test_an_error_shows_the_first_lines_whatever_the_tool() -> None:
    lines = finished_lines("edit_file", "ERROR: nope\nmore", is_error=True)
    assert lines == ["ERROR: nope", "more"]


def _prompt(scopes: frozenset[Scope], preview: str | None = None) -> str:
    console = Console(record=True, width=120, file=io.StringIO())
    request = PermissionRequest(
        tool_name="write_file",
        summary="write_file a.py",
        key="files:edit",
        warning=None,
        scopes=scopes,
        preview=preview,
    )
    ask_permission(console, request, lambda _prompt: "n")
    return console.export_text()


def test_the_prompt_shows_only_the_options_in_scopes() -> None:
    session_only = _prompt(frozenset({Scope.SESSION}))
    assert "[s] this session" in session_only
    assert "[p] always in this project" not in session_only

    none = _prompt(frozenset())
    assert "[s] this session" not in none and "[p]" not in none
    assert "[y] once" in none and "[n] no" in none


def test_the_prompt_shows_a_diff_preview() -> None:
    text = _prompt(frozenset({Scope.SESSION}), preview="-DEBUG = True\n+DEBUG = False")
    assert "-DEBUG = True" in text and "+DEBUG = False" in text


def test_the_prompt_shows_the_note_for_a_compound_line() -> None:
    console = Console(record=True, width=120, file=io.StringIO())
    request = PermissionRequest(
        tool_name="run_command",
        summary="ls | grep x",
        key="run_command:ls",
        warning=None,
        scopes=frozenset(),
        note="not allowed yet: grep",
    )
    ask_permission(console, request, lambda _prompt: "n")
    assert "not allowed yet: grep" in console.export_text()
