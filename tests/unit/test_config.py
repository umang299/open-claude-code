"""Configuration loading: source order, key-by-key merging, and clear errors."""

from __future__ import annotations

from pathlib import Path

import pytest

from occ.config import ConfigError, OccConfig, load_config


def write_toml(path: Path, text: str) -> Path:
    """Write a TOML file for a test and return its path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_defaults_only_when_no_files_and_no_overrides(tmp_path: Path) -> None:
    cfg = load_config(tmp_path / "missing-user.toml", tmp_path / "missing-project.toml", {})

    assert cfg == OccConfig()
    assert cfg.server.base_url == "http://127.0.0.1:8080"
    assert cfg.agent.max_steps == 25


def test_user_file_overrides_a_default(tmp_path: Path) -> None:
    user = write_toml(tmp_path / "user.toml", "[agent]\nmax_steps = 7\n")

    cfg = load_config(user, None, {})

    assert cfg.agent.max_steps == 7


def test_project_file_overrides_user_file(tmp_path: Path) -> None:
    user = write_toml(tmp_path / "user.toml", "[agent]\nmax_steps = 7\n")
    project = write_toml(tmp_path / "project.toml", "[agent]\nmax_steps = 9\n")

    cfg = load_config(user, project, {})

    assert cfg.agent.max_steps == 9


def test_command_line_override_wins_over_project_file(tmp_path: Path) -> None:
    project = write_toml(tmp_path / "project.toml", "[server]\nbase_url = 'http://a:1'\n")

    cfg = load_config(None, project, {"server": {"base_url": "http://b:2"}})

    assert cfg.server.base_url == "http://b:2"


def test_nested_key_merges_without_wiping_siblings(tmp_path: Path) -> None:
    user = write_toml(tmp_path / "user.toml", "[server]\nread_timeout_s = 60.0\n")

    cfg = load_config(user, None, {"server": {"base_url": "http://x:9"}})

    assert cfg.server.read_timeout_s == 60.0  # from the user file
    assert cfg.server.base_url == "http://x:9"  # from the override
    assert cfg.server.connect_timeout_s == 5.0  # untouched default
    assert cfg.server.model == "MiniCPM5-2B"  # untouched default


def test_bad_toml_names_the_file(tmp_path: Path) -> None:
    broken = write_toml(tmp_path / "config.toml", "[server\nbase_url = ")

    with pytest.raises(ConfigError) as info:
        load_config(broken, None, {})

    message = str(info.value)
    assert str(broken) in message
    assert "not valid TOML" in message


def test_unknown_key_is_an_error_that_names_the_key(tmp_path: Path) -> None:
    project = write_toml(tmp_path / "project.toml", "[server]\nbase_ulr = 'typo'\n")

    with pytest.raises(ConfigError) as info:
        load_config(None, project, {})

    message = str(info.value)
    assert "server.base_ulr" in message
    assert str(project) in message


def test_wrong_type_is_an_error_that_names_the_key(tmp_path: Path) -> None:
    project = write_toml(tmp_path / "project.toml", "[agent]\nmax_steps = 'lots'\n")

    with pytest.raises(ConfigError) as info:
        load_config(None, project, {})

    message = str(info.value)
    assert "agent.max_steps" in message
    assert str(project) in message


def test_unknown_key_on_the_command_line_is_named_as_such() -> None:
    with pytest.raises(ConfigError) as info:
        load_config(None, None, {"sampling": {"temprature": 0.5}})

    assert "sampling.temprature" in str(info.value)
    assert "command line" in str(info.value)
