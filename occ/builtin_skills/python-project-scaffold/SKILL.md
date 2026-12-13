---
name: python-project-scaffold
description: Create a new minimal Python project with a package, a test and a pyproject.toml. Use when the user asks to start or scaffold a Python project.
---

# Python project scaffold

1. Get the project name from the request. If there is none, ask the user and stop.
   Make it a valid package name: lowercase, `-` and spaces become `_`. Below, NAME means it.
2. The project folder is `NAME/` inside the working directory. If it already exists, ask the
   user before writing anything.
3. Write these four files with `write_file`, replacing NAME everywhere:

`NAME/pyproject.toml`:
```toml
[build-system]
requires = ["setuptools>=69"]
build-backend = "setuptools.build_meta"

[project]
name = "NAME"
version = "0.1.0"
requires-python = ">=3.10"

[tool.pytest.ini_options]
testpaths = ["tests"]
```

`NAME/NAME/__init__.py`:
```python
"""NAME: a new Python package."""

__version__ = "0.1.0"


def hello(who: str = "world") -> str:
    """Return a greeting."""
    return f"Hello, {who}!"
```

`NAME/tests/test_basic.py`:
```python
from NAME import __version__, hello


def test_version() -> None:
    assert __version__ == "0.1.0"


def test_hello() -> None:
    assert hello("you") == "Hello, you!"
```

`NAME/README.md`:
```markdown
# NAME

A new Python package.

Run the tests: `python3 -m pytest -q`
```

4. Run the tests with `run_command`: `cd NAME && python3 -m pytest -q`
5. Report the files you created and the test result. If pytest is not installed, say so and
   suggest `python3 -m pip install pytest`; do not install anything yourself.
