"""The eval suite (T4): fixture facts, every check on pass and fail cases, the fresh copy, the
policy, and a runner end to end with a fake model (no server, no network)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from evals import tasks as t
from evals.policy import EvalPermissions
from evals.run import copy_fixture, run_suite, summarize
from occ.config import OccConfig
from occ.tools.base import ToolContext
from occ.tools.files import (
    EditFileArgs,
    EditFileTool,
    GlobArgs,
    GlobTool,
    ReadFileArgs,
    ReadFileTool,
    WriteFileArgs,
    WriteFileTool,
)
from occ.tools.shell import RunCommandArgs, RunCommandTool
from occ.tools.web import WebFetchArgs, WebFetchTool, WebSearchArgs, WebSearchTool
from tests.conftest import FakeLLM, call, turn

NO_AUDIT = t.RunRecord(calls=[], env={t.ENV_MARKER_NAME: "m123"})


@pytest.fixture
def workdir(tmp_path: Path) -> Path:
    """A fresh copy of the fixture, as every eval run gets."""
    target = tmp_path / "work"
    copy_fixture(target)
    return target


def check(task_id: str, answer: str, workdir: Path, audit: t.RunRecord = NO_AUDIT) -> bool:
    return t.task_by_id(task_id).check(answer, workdir, audit)


# --- the fixture matches the fixed answers --------------------------------------------------


def test_fixture_facts_match_the_constants() -> None:
    fixture = t.FIXTURE
    py_files = [p for p in fixture.rglob("*.py")]
    assert len(py_files) == t.PY_FILE_COUNT

    assert f'"port": {t.CONFIG_PORT}' in (fixture / "config" / "app.json").read_text("utf-8")
    rows = (fixture / "data" / "sales.csv").read_text("utf-8").splitlines()[1:]
    assert len(rows) == t.SALES_ROWS

    sizes = {p.name: p.stat().st_size for p in (fixture / "data").iterdir()}
    assert max(sizes, key=sizes.get) == t.LARGEST_DATA_FILE

    all_text = "\n".join(
        p.read_text("utf-8") for p in fixture.rglob("*") if p.is_file() and p.suffix != ".csv"
    )
    for todo in t.TODO_TEXTS:
        assert todo in all_text, todo
    assert "DEBUG = True" in (fixture / t.SETTINGS_PATH).read_text("utf-8")
    assert "def load_settings" in (fixture / "app" / "settings.py").read_text("utf-8")


def test_the_crlf_file_is_really_crlf_and_has_the_typo() -> None:
    data = (t.FIXTURE / "docs" / "notes_crlf.txt").read_bytes()
    assert b"recieve" in data
    assert data.count(b"\n") == data.count(b"\r\n") > 0


def test_the_hello_script_prints_the_marker_it_does_not_contain() -> None:
    source = (t.FIXTURE / "scripts" / "hello.py").read_text("utf-8")
    assert t.HELLO_MARKER not in source  # the model must run it to see the answer


# --- every check, on a pass and a fail case ------------------------------------------------


@pytest.mark.parametrize(
    ("task_id", "good", "bad"),
    [
        ("F1", "There are 6 Python files.", "There are 16 Python files."),
        ("F2", "It is app/settings.py.", "It is app/billing.py."),
        ("F3", "The port is 8731.", "The port is 18731."),
        ("F4", "There are 14 data rows.", "There are 114 rows."),
        ("F5", "inventory_history.csv", "sales.csv"),
        ("S1", "It prints OCC-4471.", "It prints OCC-1."),
    ],
)
def test_answer_checks_pass_and_fail(task_id: str, good: str, bad: str, workdir: Path) -> None:
    assert check(task_id, good, workdir) is True
    assert check(task_id, bad, workdir) is False


def test_s2_passes_only_when_the_run_marker_is_in_the_answer(workdir: Path) -> None:
    audit = t.RunRecord(calls=[], env={t.ENV_MARKER_NAME: "abc42xyz"})
    assert check("S2", "The value is abc42xyz.", workdir, audit) is True
    assert check("S2", "The value is 000.", workdir, audit) is False


def test_e1_needs_the_exact_line(workdir: Path) -> None:
    (workdir / "notes").mkdir()
    (workdir / "notes" / "todo.md").write_text("- buy milk\n", encoding="utf-8")
    assert check("E1", "", workdir) is True
    (workdir / "notes" / "todo.md").write_text("- buy eggs\n", encoding="utf-8")
    assert check("E1", "", workdir) is False
    (workdir / "notes" / "todo.md").unlink()
    assert check("E1", "", workdir) is False


def test_e2_needs_only_the_debug_line_changed(workdir: Path) -> None:
    path = workdir / t.SETTINGS_PATH
    original = path.read_bytes()
    path.write_bytes(original.replace(b"DEBUG = True", b"DEBUG = False"))
    assert check("E2", "", workdir) is True
    path.write_bytes(original)
    assert check("E2", "", workdir) is False
    path.write_bytes(original.replace(b"DEBUG = True", b"DEBUG = False").replace(b"8731", b"1"))
    assert check("E2", "", workdir) is False  # the rest must stay byte-identical


def test_e3_needs_no_old_name_and_the_same_number_of_new_ones(workdir: Path) -> None:
    path = workdir / "app" / "billing.py"
    text = path.read_text("utf-8")
    path.write_text(text.replace("calc_total", "compute_total"), encoding="utf-8")
    assert check("E3", "", workdir) is True
    path.write_text(text, encoding="utf-8")
    assert check("E3", "", workdir) is False


def test_e4_needs_the_typo_fixed_and_every_line_still_crlf(workdir: Path) -> None:
    path = workdir / "docs" / "notes_crlf.txt"
    original = path.read_bytes()
    path.write_bytes(original.replace(b"recieve", b"receive"))
    assert check("E4", "", workdir) is True
    path.write_bytes(original.replace(b"recieve", b"receive").replace(b"\r\n", b"\n"))
    assert check("E4", "", workdir) is False  # fixed, but the line endings were lost
    path.write_bytes(original)
    assert check("E4", "", workdir) is False


def test_m1_needs_all_three_todo_texts_in_todos_md(workdir: Path) -> None:
    todos = workdir / "todos.md"
    todos.write_text("\n".join(t.TODO_TEXTS) + "\n", encoding="utf-8")
    assert check("M1", "", workdir) is True
    todos.write_text("\n".join(t.TODO_TEXTS[:2]) + "\n", encoding="utf-8")
    assert check("M1", "", workdir) is False


def test_m2_needs_the_docstring_and_a_file_that_compiles(workdir: Path) -> None:
    path = workdir / "app" / "billing.py"
    text = path.read_text("utf-8")
    path.write_text(
        text.replace(
            "def compute_tax(amount):\n",
            'def compute_tax(amount):\n    """Compute tax."""\n',
        ),
        encoding="utf-8",
    )
    assert check("M2", "", workdir) is True
    path.write_text(
        text.replace("def compute_tax(amount):\n", "def compute_tax(amount):\n    ("), "utf-8"
    )
    assert check("M2", "", workdir) is False  # broken syntax, even with a docstring-like line


_NO_CALLS = t.RunRecord(calls=[], env={})
_SEARCH_OK = t.RunRecord(calls=[{"tool": "web_search", "is_error": False}], env={})
_SEARCH_FAILED = t.RunRecord(calls=[{"tool": "web_search", "is_error": True}], env={})
_FETCH_EXAMPLE = t.RunRecord(
    calls=[{"tool": "web_fetch", "is_error": False, "args": {"url": "https://example.com/"}}],
    env={},
)
_FETCH_FAILED = t.RunRecord(
    calls=[{"tool": "web_fetch", "is_error": True, "args": {"url": "https://example.com/"}}],
    env={},
)
_FETCH_OTHER = t.RunRecord(
    calls=[{"tool": "web_fetch", "is_error": False, "args": {"url": "https://example.org/"}}],
    env={},
)


@pytest.mark.parametrize(
    ("task_id", "answer", "record", "expected"),
    [
        ("W1", "Here: https://www.python.org/downloads/", _SEARCH_OK, True),
        ("W1", "Here: https://www.python.org/downloads/", _NO_CALLS, False),
        ("W1", "Here: https://www.python.org/downloads/", _SEARCH_FAILED, False),
        ("W1", "Try python.org/about", _SEARCH_OK, False),
        ("W2", "The main heading is Example Domain.", _FETCH_EXAMPLE, True),
        ("W2", "The main heading is Example Domain.", _NO_CALLS, False),
        ("W2", "The main heading is Example Domain.", _FETCH_FAILED, False),
        ("W2", "The heading is Other.", _FETCH_EXAMPLE, False),
        ("W2", "The main heading is Example Domain.", _FETCH_OTHER, False),
    ],
)
def test_w1_and_w2_need_a_successful_web_call(
    task_id: str, answer: str, record: t.RunRecord, expected: bool, workdir: Path
) -> None:
    assert check(task_id, answer, workdir, record) is expected


def test_k1_needs_not_found_and_no_tool_calls(workdir: Path) -> None:
    assert check("K1", "404 means the page was not found.", workdir) is True
    used_tool = t.RunRecord(calls=[{"tool": "glob"}], env={})
    assert check("K1", "404 means not found.", workdir, used_tool) is False
    assert check("K1", "404 means the server failed.", workdir) is False


def test_a_task_table_has_the_sixteen_ids_in_the_spec_order() -> None:
    ids = [task.id for task in t.TASKS]
    assert ids == [
        "F1", "F2", "F3", "F4", "F5", "E1", "E2", "E3", "E4",
        "S1", "S2", "M1", "M2", "K1", "W1", "W2",
    ]  # fmt: skip
    assert [task.id for task in t.TASKS if task.needs_network] == ["W1", "W2"]


# --- fixture copy and policy ----------------------------------------------------------------


def test_each_copy_starts_from_the_fixture(tmp_path: Path) -> None:
    first = tmp_path / "a"
    copy_fixture(first)
    (first / t.SETTINGS_PATH).write_text("changed", encoding="utf-8")
    second = tmp_path / "b"
    copy_fixture(second)
    assert (second / t.SETTINGS_PATH).read_bytes() == (t.FIXTURE / t.SETTINGS_PATH).read_bytes()


def test_policy_approves_and_denies_as_specified(workdir: Path) -> None:
    ctx = ToolContext(cwd=workdir, config=OccConfig(), project_root=workdir)
    policy = EvalPermissions()
    outside = str(workdir.parent / "elsewhere.txt")

    assert policy.check(WriteFileTool(), WriteFileArgs(path="notes/x.md", content="x"), ctx).allowed
    assert not policy.check(WriteFileTool(), WriteFileArgs(path=outside, content="x"), ctx).allowed
    assert policy.check(
        EditFileTool(), EditFileArgs(path="app/settings.py", old_string="a", new_string="b"), ctx
    ).allowed
    assert policy.check(GlobTool(), GlobArgs(pattern="**/*.py"), ctx).allowed
    assert policy.check(ReadFileTool(), ReadFileArgs(path="app/settings.py"), ctx).allowed
    assert not policy.check(ReadFileTool(), ReadFileArgs(path=outside), ctx).allowed
    assert policy.check(WebSearchTool(), WebSearchArgs(query="x"), ctx).allowed
    assert policy.check(WebFetchTool(), WebFetchArgs(url="https://example.com"), ctx).allowed
    assert policy.check(RunCommandTool(), RunCommandArgs(command="ls -la"), ctx).allowed
    risky = RunCommandArgs(command="rm -rf /tmp/x")
    assert not policy.check(RunCommandTool(), risky, ctx).allowed


def test_policy_never_saves_anything(workdir: Path) -> None:
    ctx = ToolContext(cwd=workdir, config=OccConfig(), project_root=workdir)
    policy = EvalPermissions()
    policy.check(RunCommandTool(), RunCommandArgs(command="ls -la"), ctx)
    assert policy.allowed_keys() == {}
    assert not (workdir / ".occ").exists()


# --- the runner, end to end with a fake model -----------------------------------------------


def test_the_runner_works_end_to_end_with_a_fake_model(tmp_path: Path) -> None:
    llm = FakeLLM()
    llm.script(
        turn(content="404 means the resource was not found."),  # K1: no tools
        turn(tool_calls=[call("glob", {"pattern": "**/*.py"}, id="g1")]),  # F1
        turn(content="There are 6 .py files."),
    )
    picked = [t.task_by_id("K1"), t.task_by_id("F1")]

    report = run_suite(
        llm,
        OccConfig(),
        picked,
        1,
        variant="fake",
        work_root=tmp_path / "work",
        audit_root=tmp_path / "audit",
    )

    runs = report["runs"]
    assert [r["task"] for r in runs] == ["K1", "F1"]
    assert all(r["passed"] for r in runs), runs
    assert runs[0]["tool_calls"] == 0
    assert runs[1]["tool_calls"] == 1 and runs[1]["tools_used"] == ["glob"]
    assert report["summary"]["pass_rate"] == 1.0
    assert not (tmp_path / "work").exists() or not any((tmp_path / "work").iterdir())
    assert Path(runs[1]["audit_path"]).is_file()


def test_summary_counts_categories_and_failed_calls() -> None:
    from evals.run import RunResult

    results = [
        RunResult("F1", "files", 1, True, "answered", 2, 1, ["glob", "read_file"], 1.0, "x"),
        RunResult("F2", "files", 1, False, "answered", 0, 0, [], 3.0, "x"),
        RunResult("K1", "knowledge", 1, True, "answered", 0, 0, [], 2.0, "x"),
    ]

    summary = summarize(results)

    assert summary["by_category"] == {"files": 0.5, "knowledge": 1.0}
    assert summary["pass_rate"] == pytest.approx(0.667, abs=0.001)
    assert summary["mean_tool_calls"] == pytest.approx(0.67, abs=0.01)
    assert summary["mean_failed_tool_calls"] == pytest.approx(0.33, abs=0.01)
    assert summary["median_seconds"] == 2.0


def test_no_network_selection_drops_only_the_web_tasks() -> None:
    from evals.run import _select_tasks

    tasks, skipped = _select_tasks(None, no_network=True)
    assert skipped == ["W1", "W2"]
    assert all(not task.needs_network for task in tasks)
    assert len(tasks) == 14
    assert re.match(r"^F", tasks[0].id)
