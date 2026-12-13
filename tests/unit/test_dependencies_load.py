"""Every runtime dependency and every occ module loads on this machine (close-out C1.4).

Add any new dependency to RUNTIME_DEPENDENCIES.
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
    "yaml": "pyyaml",
}


@pytest.mark.parametrize("name", sorted(RUNTIME_DEPENDENCIES))
def test_runtime_dependency_loads(name: str) -> None:
    importlib.import_module(name)


def test_yaml_safe_load_works() -> None:
    import yaml

    assert yaml.safe_load("a: 1") == {"a": 1}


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
