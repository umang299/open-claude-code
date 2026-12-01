"""Every runtime dependency and every occ module loads on this machine (close-out C1.4).

A new dependency must be pure Python, or the manager must approve it after it has been shown to
load under Windows Smart App Control. Add it to RUNTIME_DEPENDENCIES (Phase 3: PyYAML, which has
an optional native speed-up but falls back to pure Python, goes here on its first day).

Known native files that remain, and load today: pydantic_core (required by pydantic, no
fallback) and wcwidth's optional speed-up (used by prompt_toolkit, falls back by itself).
"""

from __future__ import annotations

import importlib
import importlib.util
import pkgutil
import tomllib
from pathlib import Path

import pytest

import occ

# import name -> distribution name in pyproject.toml
RUNTIME_DEPENDENCIES: dict[str, str] = {
    "typer": "typer",
    "rich": "rich",
    "prompt_toolkit": "prompt_toolkit",
    "httpx": "httpx",
    "pydantic": "pydantic",
    "bs4": "beautifulsoup4",
    "markdownify": "markdownify",
    "bashlex": "bashlex",
}


@pytest.mark.parametrize("name", sorted(RUNTIME_DEPENDENCIES))
def test_runtime_dependency_loads(name: str) -> None:
    importlib.import_module(name)


def test_every_occ_module_loads() -> None:
    for module in pkgutil.walk_packages(occ.__path__, prefix="occ."):
        importlib.import_module(module.name)


def test_the_list_matches_pyproject() -> None:
    root = Path(__file__).resolve().parents[2]
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    declared = {line.split(">")[0].split("=")[0].strip() for line in project["dependencies"]}
    assert declared == set(RUNTIME_DEPENDENCIES.values())


def test_lxml_is_not_installed() -> None:
    assert importlib.util.find_spec("lxml") is None
