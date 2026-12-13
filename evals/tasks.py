"""The eval tasks (Phase 2, T4): 16 realistic jobs, each with an automatic pass/fail check.

Every answer a check needs is fixed and known. The numbers below describe the fixture project in
evals/fixture_project/; a unit test checks that they still match it. A check gets the final answer
text, the run's working copy of the project, and the run's audit record (the tool calls it made).

Attributes:
    FIXTURE: The fixture project every run starts from (copied, never changed).
    ENV_MARKER_NAME: The environment variable task S2 asks for; set to a random value per run.
    Check: The signature of a check: (answer, workdir, audit) -> passed.
    TASKS: All tasks, in the order they run.

The other constants are the fixed answers the checks compare with.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

FIXTURE: Path = Path(__file__).resolve().parent / "fixture_project"
ENV_MARKER_NAME: str = "OCC_EVAL_MARKER"

# Fixed answers (checked against the fixture by tests/unit/test_evals.py).
PY_FILE_COUNT: int = 6
SETTINGS_PATH: str = "app/settings.py"
CONFIG_PORT: int = 8731
SALES_ROWS: int = 14
LARGEST_DATA_FILE: str = "inventory_history.csv"
TODO_TEXTS: tuple[str, ...] = ("TODO: move to env", "TODO: round money", "TODO: add caching")
HELLO_MARKER: str = "OCC-4471"  # printed by scripts/hello.py, not written in its source
PYTHON_DOWNLOADS: str = "python.org/downloads"
EXAMPLE_HEADING: str = "Example Domain"
NOT_FOUND_WORD: str = "not found"


@dataclass(frozen=True)
class RunRecord:
    """What a check may look at besides the answer.

    Attributes:
        calls: The run's audit lines, one dict per tool call.
        env: Environment values set for the run (e.g. the S2 marker).
    """

    calls: list[dict[str, Any]] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)


Check = Callable[[str, Path, RunRecord], bool]


@dataclass(frozen=True)
class Task:
    """One eval task.

    Attributes:
        id: The task id, e.g. 'F1' or 'E2'.
        category: 'files', 'edit', 'shell', 'multi', 'knowledge' or 'web'.
        prompt: What the user asks.
        check: Decides pass or fail.
        needs_network: True if the task needs the internet (skipped by --no-network).
    """

    id: str
    category: str
    prompt: str
    check: Check
    needs_network: bool = False


def _has_number(text: str, number: int) -> bool:
    """Check that a number appears on its own, not as part of a longer number or a decimal.

    Args:
        text: The answer.
        number: The number to find.

    Returns:
        True if it appears on its own.
    """
    return re.search(rf"(?<![\d.]){number}(?!\d|\.\d)", text) is not None


def _norm(text: str) -> str:
    """Use forward slashes, so a path written with backslashes still matches.

    Args:
        text: The answer.

    Returns:
        The text with every backslash replaced by '/'.
    """
    return text.replace("\\", "/")


def _read(path: Path) -> str | None:
    """Read a file from the run's copy.

    Args:
        path: The file.

    Returns:
        The file as UTF-8 text, or None if it is missing or not UTF-8.
    """
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def check_f1(answer: str, workdir: Path, audit: RunRecord) -> bool:
    """The answer contains the number of .py files in the fixture (6), on its own.

    Args:
        answer: The model's final answer text.
        workdir: The run's working copy of the fixture project.
        audit: The run's tool calls and environment.

    Returns:
        True if the run passed.
    """
    return _has_number(answer, PY_FILE_COUNT)


def check_f2(answer: str, workdir: Path, audit: RunRecord) -> bool:
    """The answer names app/settings.py (either slash direction).

    Args:
        answer: The model's final answer text.
        workdir: The run's working copy of the fixture project.
        audit: The run's tool calls and environment.

    Returns:
        True if the run passed.
    """
    return SETTINGS_PATH in _norm(answer)


def check_f3(answer: str, workdir: Path, audit: RunRecord) -> bool:
    """The answer contains the port from config/app.json (8731).

    Args:
        answer: The model's final answer text.
        workdir: The run's working copy of the fixture project.
        audit: The run's tool calls and environment.

    Returns:
        True if the run passed.
    """
    return _has_number(answer, CONFIG_PORT)


def check_f4(answer: str, workdir: Path, audit: RunRecord) -> bool:
    """The answer contains the number of data rows in data/sales.csv, header excluded (14).

    Args:
        answer: The model's final answer text.
        workdir: The run's working copy of the fixture project.
        audit: The run's tool calls and environment.

    Returns:
        True if the run passed.
    """
    return _has_number(answer, SALES_ROWS)


def check_f5(answer: str, workdir: Path, audit: RunRecord) -> bool:
    """The answer names the largest file in data/ (inventory_history.csv).

    Args:
        answer: The model's final answer text.
        workdir: The run's working copy of the fixture project.
        audit: The run's tool calls and environment.

    Returns:
        True if the run passed.
    """
    return LARGEST_DATA_FILE in answer


def check_e1(answer: str, workdir: Path, audit: RunRecord) -> bool:
    """notes/todo.md exists and holds exactly '- buy milk' (a final newline is allowed).

    Args:
        answer: The model's final answer text.
        workdir: The run's working copy of the fixture project.
        audit: The run's tool calls and environment.

    Returns:
        True if the run passed.
    """
    text = _read(workdir / "notes" / "todo.md")
    return text is not None and text.rstrip("\r\n") == "- buy milk"


def check_e2(answer: str, workdir: Path, audit: RunRecord) -> bool:
    """app/settings.py is byte-identical to the fixture except DEBUG = True -> False.

    Args:
        answer: The model's final answer text.
        workdir: The run's working copy of the fixture project.
        audit: The run's tool calls and environment.

    Returns:
        True if the run passed.
    """
    original = (FIXTURE / SETTINGS_PATH).read_bytes()
    expected = original.replace(b"DEBUG = True", b"DEBUG = False", 1)
    try:
        return (workdir / SETTINGS_PATH).read_bytes() == expected
    except OSError:
        return False


def check_e3(answer: str, workdir: Path, audit: RunRecord) -> bool:
    """No 'calc_total' is left in app/billing.py, and 'compute_total' appears as often as it did.

    Args:
        answer: The model's final answer text.
        workdir: The run's working copy of the fixture project.
        audit: The run's tool calls and environment.

    Returns:
        True if the run passed.
    """
    original = (FIXTURE / "app" / "billing.py").read_text(encoding="utf-8")
    expected_count = original.count("calc_total")
    text = _read(workdir / "app" / "billing.py")
    if text is None or expected_count == 0:
        return False
    return "calc_total" not in text and text.count("compute_total") == expected_count


def check_e4(answer: str, workdir: Path, audit: RunRecord) -> bool:
    """The typo is fixed and every line of docs/notes_crlf.txt still ends in CRLF.

    Args:
        answer: The model's final answer text.
        workdir: The run's working copy of the fixture project.
        audit: The run's tool calls and environment.

    Returns:
        True if the run passed.
    """
    try:
        data = (workdir / "docs" / "notes_crlf.txt").read_bytes()
    except OSError:
        return False
    fixed = b"recieve" not in data and b"receive" in data
    every_line_crlf = data.count(b"\n") > 0 and data.count(b"\n") == data.count(b"\r\n")
    return fixed and every_line_crlf


def check_s1(answer: str, workdir: Path, audit: RunRecord) -> bool:
    """The answer contains the marker scripts/hello.py prints (it is not in the source).

    Args:
        answer: The model's final answer text.
        workdir: The run's working copy of the fixture project.
        audit: The run's tool calls and environment.

    Returns:
        True if the run passed.
    """
    return HELLO_MARKER in answer


def check_s2(answer: str, workdir: Path, audit: RunRecord) -> bool:
    """The answer contains the random OCC_EVAL_MARKER value set for this run.

    Args:
        answer: The model's final answer text.
        workdir: The run's working copy of the fixture project.
        audit: The run's tool calls and environment.

    Returns:
        True if the run passed.
    """
    value = audit.env.get(ENV_MARKER_NAME, "")
    return bool(value) and value in answer


def check_m1(answer: str, workdir: Path, audit: RunRecord) -> bool:
    """todos.md exists and contains all three TODO texts from the fixture.

    Args:
        answer: The model's final answer text.
        workdir: The run's working copy of the fixture project.
        audit: The run's tool calls and environment.

    Returns:
        True if the run passed.
    """
    text = _read(workdir / "todos.md")
    return text is not None and all(todo in text for todo in TODO_TEXTS)


def check_m2(answer: str, workdir: Path, audit: RunRecord) -> bool:
    """compute_tax starts with the docstring 'Compute tax.' and billing.py still compiles.

    Args:
        answer: The model's final answer text.
        workdir: The run's working copy of the fixture project.
        audit: The run's tool calls and environment.

    Returns:
        True if the run passed.
    """
    text = _read(workdir / "app" / "billing.py")
    if text is None:
        return False
    has_docstring = re.search(r'def compute_tax\(amount\):\s*\n\s*"""Compute tax\."""', text)
    if not has_docstring:
        return False
    try:
        compile(text, "billing.py", "exec")
    except SyntaxError:
        return False
    return True


def check_k1(answer: str, workdir: Path, audit: RunRecord) -> bool:
    """The answer explains 404 ('not found') and the run made no tool calls at all.

    Args:
        answer: The model's final answer text.
        workdir: The run's working copy of the fixture project.
        audit: The run's tool calls and environment.

    Returns:
        True if the run passed.
    """
    return NOT_FOUND_WORD in answer.lower() and len(audit.calls) == 0


def _succeeded(record: RunRecord, tool: str) -> list[dict[str, Any]]:
    """Return the run's successful calls to one tool (empty if there were none).

    Args:
        record: The run's tool calls.
        tool: The tool name.

    Returns:
        The audit lines of the calls to `tool` that did not fail.
    """
    return [c for c in record.calls if c.get("tool") == tool and not c.get("is_error")]


def check_w1(answer: str, workdir: Path, audit: RunRecord) -> bool:
    """The answer contains python.org/downloads, and a web_search call succeeded.

    An answer from memory does not pass: the task is about the web.

    Args:
        answer: The model's final answer text.
        workdir: The run's working copy of the fixture project.
        audit: The run's tool calls and environment.

    Returns:
        True if the run passed.
    """
    return PYTHON_DOWNLOADS in answer.lower() and bool(_succeeded(audit, "web_search"))


def check_w2(answer: str, workdir: Path, audit: RunRecord) -> bool:
    """The answer contains 'Example Domain', and a web_fetch of example.com succeeded.

    The fetch must be of example.com itself: a right answer from another page does not count.

    Args:
        answer: The model's final answer text.
        workdir: The run's working copy of the fixture project.
        audit: The run's tool calls and environment.

    Returns:
        True if the run passed.
    """
    fetched = [
        c
        for c in _succeeded(audit, "web_fetch")
        if "example.com" in str((c.get("args") or {}).get("url", ""))
    ]
    return EXAMPLE_HEADING.lower() in answer.lower() and bool(fetched)


TASKS: tuple[Task, ...] = (
    Task("F1", "files", "How many .py files are in this project?", check_f1),
    Task("F2", "files", "Which file defines load_settings?", check_f2),
    Task("F3", "files", "What port is set in config/app.json?", check_f3),
    Task(
        "F4",
        "files",
        "How many data rows (not counting the header) are in data/sales.csv?",
        check_f4,
    ),
    Task("F5", "files", "Which file in data/ is the largest?", check_f5),
    Task(
        "E1",
        "edit",
        "Create notes/todo.md containing exactly this line: - buy milk",
        check_e1,
    ),
    Task(
        "E2",
        "edit",
        "In app/settings.py change DEBUG = True to DEBUG = False.",
        check_e2,
    ),
    Task(
        "E3",
        "edit",
        "Rename the function calc_total to compute_total everywhere in app/billing.py.",
        check_e3,
    ),
    Task("E4", "edit", "Fix the typo 'recieve' in docs/notes_crlf.txt.", check_e4),
    Task("S1", "shell", "Run scripts/hello.py and tell me what it prints.", check_s1),
    Task(
        "S2",
        "shell",
        f"What is the value of the environment variable {ENV_MARKER_NAME}?",
        check_s2,
    ),
    Task(
        "M1",
        "multi",
        "Find every TODO comment in the project and list them in todos.md, one per line.",
        check_m1,
    ),
    Task(
        "M2",
        "multi",
        'Add the docstring """Compute tax.""" to the function compute_tax in app/billing.py.',
        check_m2,
    ),
    Task("K1", "knowledge", "What does HTTP status 404 mean?", check_k1),
    Task(
        "W1",
        "web",
        "Find the official Python downloads page and give me its URL.",
        check_w1,
        needs_network=True,
    ),
    Task(
        "W2",
        "web",
        "Fetch https://example.com and tell me the page's main heading.",
        check_w2,
        needs_network=True,
    ),
)


def task_by_id(task_id: str) -> Task:
    """Look up a task by id.

    Args:
        task_id: For example 'F1'.

    Returns:
        The task.

    Raises:
        KeyError: No task has this id.
    """
    for task in TASKS:
        if task.id == task_id:
            return task
    raise KeyError(f"no eval task called {task_id!r}")
