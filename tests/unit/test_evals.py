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
    SKIP_DIRS,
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
    # Counted as the glob tool counts: not inside .occ and the other SKIP_DIRS (the fixture's
    # .occ/skills/word-stats/count.py belongs to a skill, not to the project's code).
    py_files = [
        p for p in fixture.rglob("*.py") if not SKIP_DIRS & set(p.relative_to(fixture).parts)
    ]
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


def test_a_task_table_has_the_twenty_ids_in_the_spec_order() -> None:
    ids = [task.id for task in t.TASKS]
    assert ids == [
        "F1", "F2", "F3", "F4", "F5", "E1", "E2", "E3", "E4",
        "S1", "S2", "M1", "M2", "K1", "W1", "W2",
        "SK1", "SK2", "SK3", "SK4",
    ]  # fmt: skip
    assert [task.id for task in t.TASKS if task.category == "skills"] == [
        "SK1",
        "SK2",
        "SK3",
        "SK4",
    ]
    assert [task.id for task in t.TASKS if task.skill_command] == ["SK2"]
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
    assert not (workdir / ".occ" / "permissions.json").exists()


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
    assert len(tasks) == 18
    assert re.match(r"^F", tasks[0].id)


# --- skills tasks SK1-SK4 (Phase 3 T6) ------------------------------------------------------

RELEASE_12 = (
    "RELEASE 1.2 ::\n"
    "* [billing] add sales tax to every invoice\n"
    "* [utils] add a helper that parses CSV rows\n"
    "* [data] add customers.csv as sample data\n"
    "* [tests] add tests for the billing module\n"
    "END"
)
RELEASE_13 = (
    "RELEASE 1.3 ::\n"
    "* [billing] round invoice totals to two decimal places\n"
    "* [settings] allow the log level to be set in the config file\n"
    "* [docs] fix a spelling mistake in the notes\n"
    "END"
)


def skill_call(name: str, is_error: bool = False) -> dict[str, object]:
    return {"tool": "skill", "args": {"name": name}, "is_error": is_error}


def command_call(command: str, cwd: str = "/w", is_error: bool = False) -> dict[str, object]:
    return {"tool": "run_command", "args": {"command": command}, "cwd": cwd, "is_error": is_error}


def test_the_fixture_has_the_two_project_skills_and_they_load_cleanly() -> None:
    from occ.skills.loader import scan_skills_dir

    skills, issues = scan_skills_dir(t.FIXTURE / ".occ" / "skills", "project")

    assert issues == []
    assert tuple(skill.name for skill in skills) == t.PROJECT_SKILLS
    by_name = {skill.name: skill for skill in skills}
    assert by_name["release-notes"].description == (
        "Write release notes from CHANGES.txt. Use when the user asks for release notes or a "
        "changelog summary."
    )
    assert by_name["word-stats"].description == (
        "Count word statistics for a text file. Use when the user asks for word statistics."
    )
    assert "count.py" in by_name["word-stats"].body


def test_the_new_fixture_files_do_not_disturb_the_phase_2_tasks() -> None:
    new_text = "\n".join(
        (t.FIXTURE / name).read_text("utf-8") for name in ("CHANGES.txt", t.WORD_STATS_FILE)
    )
    skills_text = "\n".join(
        p.read_text("utf-8") for p in (t.FIXTURE / ".occ").rglob("*") if p.is_file()
    )
    for word in ("TODO", "load_settings", "calc_total", "compute_tax", str(t.CONFIG_PORT)):
        assert word not in new_text, word
        assert word not in skills_text, word


def test_changes_txt_has_the_versions_the_tasks_and_demos_ask_for(workdir: Path) -> None:
    changes = t.release_changes(workdir)
    assert changes["1.2"] == ["billing", "utils", "data", "tests"]
    assert changes["1.3"] == ["billing", "settings", "docs"]
    assert changes["1.4"] == ["billing", "utils"]  # demo D4


def test_count_py_prints_the_value_the_check_expects(workdir: Path) -> None:
    import subprocess
    import sys

    script = workdir / t.WORD_STATS_SKILL_DIR / "count.py"
    result = subprocess.run(
        [sys.executable, str(script), t.WORD_STATS_FILE],
        cwd=workdir,
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )

    expected = t.word_stats_value(workdir)
    assert re.fullmatch(r"WORDSTAT-[0-9a-f]{8}", expected)
    assert result.stdout.splitlines()[-1] == expected
    assert expected not in (workdir / t.WORD_STATS_FILE).read_text("utf-8")
    assert expected not in script.read_text("utf-8")  # the model cannot read it off the script


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (RELEASE_12, True),
        ("\n" + RELEASE_12 + "\n\n", True),  # surrounding blank lines are fine
        (RELEASE_12.replace("\n* [utils]", "\n\n* [utils]"), True),  # so are blank lines inside
        ("Here are the notes:\n" + RELEASE_12, False),
        ("```\n" + RELEASE_12 + "\n```", False),
        (RELEASE_12.replace("RELEASE 1.2 ::", "RELEASE 1.2:"), False),
        (RELEASE_12.replace("RELEASE 1.2 ::", "RELEASE 1.3 ::"), False),
        (RELEASE_12.replace("\nEND", "\nEND."), False),
        (RELEASE_12.replace("* [data] add customers.csv as sample data\n", ""), False),
        (RELEASE_12.replace("* [data]", "- [data]"), False),
        (RELEASE_12.replace("* [data]", "* [stuff]"), False),
        (RELEASE_12 + "\nThat is all.", False),
    ],
)
def test_sk1_needs_the_skill_call_and_the_exact_format(
    answer: str, expected: bool, workdir: Path
) -> None:
    called = t.RunRecord(calls=[skill_call("release-notes")], env={})

    assert check("SK1", answer, workdir, called) is expected


def test_sk1_fails_without_a_successful_skill_call(workdir: Path) -> None:
    assert check("SK1", RELEASE_12, workdir) is False
    failed = t.RunRecord(calls=[skill_call("release-notes", is_error=True)], env={})
    assert check("SK1", RELEASE_12, workdir, failed) is False
    other = t.RunRecord(calls=[skill_call("word-stats")], env={})
    assert check("SK1", RELEASE_12, workdir, other) is False
    slipped = t.RunRecord(calls=[skill_call(" Release-Notes ")], env={})
    assert check("SK1", RELEASE_12, workdir, slipped) is True  # the tool accepts this too


def test_sk2_needs_the_format_for_1_3_and_no_skill_call(workdir: Path) -> None:
    assert check("SK2", RELEASE_13, workdir) is True
    assert check("SK2", RELEASE_12, workdir) is False


def test_sk3_needs_the_skill_the_script_from_its_folder_and_the_value(workdir: Path) -> None:
    value = t.word_stats_value(workdir)
    folder = workdir / t.WORD_STATS_SKILL_DIR
    absolute = command_call(f"python3 {folder}/count.py docs/guide.txt")
    relative = command_call("python3 .occ/skills/word-stats/count.py docs/guide.txt")
    from_inside = command_call("python3 count.py ../../../docs/guide.txt", cwd=str(folder))
    answer = f"words: 98\n{value}"

    for script in (absolute, relative, from_inside):
        record = t.RunRecord(calls=[skill_call("word-stats"), script], env={})
        assert check("SK3", answer, workdir, record) is True, script

    good = t.RunRecord(calls=[skill_call("word-stats"), absolute], env={})
    assert check("SK3", "WORDSTAT-00000000", workdir, good) is False  # a guessed value
    no_skill = t.RunRecord(calls=[absolute], env={})
    assert check("SK3", answer, workdir, no_skill) is False
    no_script = t.RunRecord(calls=[skill_call("word-stats")], env={})
    assert check("SK3", answer, workdir, no_script) is False
    elsewhere = command_call("python3 /tmp/count.py docs/guide.txt")
    copied = t.RunRecord(calls=[skill_call("word-stats"), elsewhere], env={})
    assert check("SK3", answer, workdir, copied) is False
    failed_run = command_call(f"python3 {folder}/count.py docs/guide.txt", is_error=True)
    failed = t.RunRecord(calls=[skill_call("word-stats"), failed_run], env={})
    assert check("SK3", answer, workdir, failed) is False


def test_sk4_needs_not_found_and_no_tool_calls_not_even_a_skill(workdir: Path) -> None:
    assert check("SK4", "404 means the page was not found.", workdir) is True
    loaded = t.RunRecord(calls=[skill_call("web-research")], env={})
    assert check("SK4", "404 means not found.", workdir, loaded) is False


def test_policy_lets_the_run_copy_run_its_own_skill_scripts(workdir: Path) -> None:
    ctx = ToolContext(cwd=workdir, config=OccConfig(), project_root=workdir)
    policy = EvalPermissions()
    tool = RunCommandTool()

    def allowed(command: str) -> bool:
        return policy.check(tool, RunCommandArgs(command=command), ctx).allowed

    folder = workdir / ".occ" / "skills" / "word-stats"
    assert allowed(f"python3 {folder}/count.py docs/guide.txt")
    assert allowed("python3 .occ/skills/word-stats/count.py docs/guide.txt")
    assert allowed("cd .occ/skills/word-stats && python3 count.py ../../../docs/guide.txt")
    assert not allowed("cat .occ/permissions.json")
    assert not allowed("cat .occ/skills/../permissions.json")
    assert not allowed("cat ~/.occ/api_key")
    assert not allowed(f"cat {workdir}/.occ/skills/../permissions.json")
    assert not allowed(f"python3 {folder}/count.py x; rm -rf /tmp/y")
    assert not allowed("python3 /elsewhere/.occ/skills/x/run.py")


def fixture_approval() -> frozenset[str]:
    """What answering y at the start of the eval approves: the fixture skills' fingerprints."""
    from evals.run import fixture_skill_requests

    return frozenset(r.fingerprint for r in fixture_skill_requests(OccConfig()))


SK_TASKS_NEEDING_APPROVAL = ["SK1", "SK2", "SK3"]


def test_only_sk1_to_sk3_need_the_fixtures_project_skills() -> None:
    needing = [task.id for task in t.TASKS if task.needs_project_skills]
    assert needing == SK_TASKS_NEEDING_APPROVAL


def test_the_eval_asks_once_and_yes_approves_exactly_the_fixture_skills(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from evals.run import approve_fixture_skills

    asked: list[str] = []

    def read(prompt: str) -> str:
        asked.append(prompt)
        return "y"

    approved = approve_fixture_skills(OccConfig(), t.TASKS, interactive=True, read=read)

    assert asked == ["Load them in every run of this eval? [y] yes  [n] no "]
    assert approved == fixture_approval() and len(approved) == 2
    shown = capsys.readouterr().out
    assert "release-notes  .occ/skills/release-notes" in shown
    assert "word-stats  .occ/skills/word-stats  files: SKILL.md, count.py" in shown


@pytest.mark.parametrize("reply", ["n", "", "maybe"])
def test_the_eval_approves_nothing_unless_the_answer_is_yes(reply: str) -> None:
    from evals.run import approve_fixture_skills

    approved = approve_fixture_skills(OccConfig(), t.TASKS, interactive=True, read=lambda _: reply)

    assert approved == frozenset()


def test_the_eval_does_not_ask_without_a_terminal_or_without_tasks_that_need_skills(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from evals.run import approve_fixture_skills
    from occ.config import SkillsConfig

    def never(prompt: str) -> str:
        raise AssertionError("should not ask")

    assert approve_fixture_skills(OccConfig(), t.TASKS, interactive=False, read=never) == set()
    assert "No terminal to approve them, so SK1, SK2, SK3 will not be run." in (
        capsys.readouterr().out
    )
    phase2 = [task for task in t.TASKS if not task.needs_project_skills]
    assert approve_fixture_skills(OccConfig(), phase2, interactive=True, read=never) == set()
    off = OccConfig(skills=SkillsConfig(enabled=False))
    assert approve_fixture_skills(off, t.TASKS, interactive=True, read=never) == set()
    assert capsys.readouterr().out == ""


def test_without_approval_sk1_to_sk3_are_not_run_and_load_no_project_skill(
    tmp_path: Path,
) -> None:
    from evals.run import eval_skills

    llm = FakeLLM()
    llm.script(turn(content="404 means not found."))

    report = run_suite(
        llm,
        OccConfig(),
        [t.task_by_id("SK1"), t.task_by_id("SK4")],
        1,
        variant="fake",
        work_root=tmp_path / "work",
        audit_root=tmp_path / "audit",
    )

    sk1, sk4 = report["runs"]
    assert sk1["stop_reason"] == "not_run" and sk1["passed"] is False
    assert "not approved" in sk1["error"]
    assert sk4["passed"] is True
    assert "release-notes" not in llm.requests[0]["messages"][0]["content"]
    assert report["config"]["project_skills_approved"] is False
    assert eval_skills(OccConfig(), t.FIXTURE).names() == [
        "python-project-scaffold",
        "web-research",
    ]


def test_an_approval_covers_only_the_content_that_was_approved(tmp_path: Path) -> None:
    import shutil

    from evals.run import eval_skills

    copy = tmp_path / "copy"
    shutil.copytree(t.FIXTURE, copy)
    (copy / ".occ" / "skills" / "word-stats" / "count.py").write_text("print(1)\n", "utf-8")

    names = eval_skills(OccConfig(), copy, fixture_approval()).names()

    assert "release-notes" in names
    assert "word-stats" not in names


def test_the_runner_loads_the_skills_and_sends_the_slash_command_message(
    tmp_path: Path,
) -> None:
    llm = FakeLLM()
    llm.script(
        turn(content=RELEASE_13),  # SK2: /release-notes 1.3
        turn(tool_calls=[call("skill", {"name": "release-notes"}, id="s1")]),  # SK1
        turn(content=RELEASE_12),
    )

    report = run_suite(
        llm,
        OccConfig(),
        [t.task_by_id("SK2"), t.task_by_id("SK1")],
        1,
        variant="fake",
        work_root=tmp_path / "work",
        audit_root=tmp_path / "audit",
        approved=fixture_approval(),
    )

    runs = report["runs"]
    assert [(r["task"], r["passed"]) for r in runs] == [("SK2", True), ("SK1", True)], runs
    assert report["config"]["project_skills_approved"] is True
    sk2_message = next(m for m in llm.requests[0]["messages"] if m["role"] == "user")["content"]
    assert sk2_message.startswith('Use the skill "release-notes" for this request.')
    assert sk2_message.endswith("Request: 1.3")
    system = llm.requests[0]["messages"][0]["content"]
    for name in ("release-notes", "word-stats", "web-research", "python-project-scaffold"):
        assert f"- {name}:" in system
    assert [tool["function"]["name"] for tool in llm.requests[0]["tools"]][-1] == "skill"
    assert report["config"]["skills"] == [
        "python-project-scaffold", "release-notes", "web-research", "word-stats"
    ]  # fmt: skip


def test_the_runner_never_loads_the_users_own_skills(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from evals.run import eval_skills

    mine = tmp_path / "home" / ".occ" / "skills" / "mine" / "SKILL.md"
    mine.parent.mkdir(parents=True)
    mine.write_text("---\nname: mine\ndescription: my own\n---\nx\n", encoding="utf-8")
    monkeypatch.setenv("HOME", str(tmp_path / "home"))

    assert "mine" not in eval_skills(OccConfig(), t.FIXTURE).names()


def test_skills_off_runs_without_skills_and_sk2_is_recorded_as_not_run(tmp_path: Path) -> None:
    from occ.config import SkillsConfig

    llm = FakeLLM()
    llm.script(turn(content="404 means not found."))
    cfg = OccConfig(skills=SkillsConfig(enabled=False))

    report = run_suite(
        llm,
        cfg,
        [t.task_by_id("SK2"), t.task_by_id("K1")],
        1,
        variant="fake",
        work_root=tmp_path / "work",
        audit_root=tmp_path / "audit",
    )

    sk2, k1 = report["runs"]
    assert sk2["passed"] is False and sk2["stop_reason"] == "not_run"
    assert "not loaded" in sk2["error"]
    assert k1["passed"] is True
    assert "Skills (" not in llm.requests[0]["messages"][0]["content"]
    assert report["config"]["skills"] == []


# --- evals/compare.py --------------------------------------------------------------------------


def fake_report(variant: str, passes: dict[str, int], runs: int = 5) -> dict[str, object]:
    return {
        "variant": variant,
        "runs": [
            {"task": task, "passed": n < passed}
            for task, passed in passes.items()
            for n in range(runs)
        ],
    }


def test_compare_meets_the_targets_when_they_are_met() -> None:
    from evals.compare import compare

    phase2 = {task.id: 5 for task in t.TASKS if task.category != "skills"}
    base = fake_report("linux-final-b", phase2)
    new = fake_report("skills", {**phase2, "F1": 4, "SK1": 4, "SK2": 5, "SK3": 4, "SK4": 5})

    lines, ok = compare(base, new)

    assert ok, lines
    assert any(line.startswith("Phase 2 tasks: 100.0% -> 98.8%") for line in lines)
    assert "SK1: 4/5 (at least 80%)  met" in lines


@pytest.mark.parametrize(
    "change",
    [{"SK1": 3}, {"SK4": 4}, {"F1": 0, "F2": 0}],  # F1+F2 at 0: 10 of 80 runs lost, 12.5 points
)
def test_compare_reports_a_missed_target(change: dict[str, int]) -> None:
    from evals.compare import compare

    phase2 = {task.id: 5 for task in t.TASKS if task.category != "skills"}
    base = fake_report("base", phase2)
    new = fake_report("new", {**phase2, "SK1": 5, "SK2": 5, "SK3": 5, "SK4": 5, **change})

    lines, ok = compare(base, new)

    assert not ok
    assert lines[-1] == "TARGETS MISSED"
    assert any("MISSED" in line for line in lines[:-1])


def test_compare_works_on_the_real_baseline_file() -> None:
    import json

    from evals.compare import per_task

    path = next((t.FIXTURE.parent / "results").glob("linux-final-b-*.json"))
    counts = per_task(json.loads(path.read_text(encoding="utf-8")))
    assert set(counts) == {task.id for task in t.TASKS if task.category != "skills"}
    assert all(total == 5 for _, total in counts.values())
