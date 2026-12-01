"""Configuration: defaults, then the user file, then the project file, then command-line overrides.

Later sources win, key by key: a file that sets `server.base_url` does not wipe the other keys of
`server`. Every model uses `extra="forbid"`, so a typo in a key name is an error, not a silent
no-op. An error always names the source (file path or "command line") and the key.

The user file is ~/.occ/config.toml and the project file ./.occ/config.toml. Every key, with its
default and meaning, is listed in occ/README.md ("Configuration reference").
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError


class ConfigError(Exception):
    """A configuration file or option is invalid. The message names the source and the key."""


class ServerConfig(BaseModel):
    """Where llama-server is and how long to wait for it."""

    model_config = ConfigDict(extra="forbid")

    base_url: str = "http://127.0.0.1:8080"
    model: str = "MiniCPM5-2B"
    api_key_env: str = "OCC_API_KEY"  # NAME of the env var, never the key itself
    connect_timeout_s: float = 5.0
    read_timeout_s: float = 300.0


class SamplingConfig(BaseModel):
    """Sampling parameters sent with every chat request."""

    model_config = ConfigDict(extra="forbid")

    temperature: float = 1.0
    top_p: float = 0.95
    min_p: float = 0.0
    max_tokens: int = 4096


class AgentConfig(BaseModel):
    """Agent loop behaviour."""

    model_config = ConfigDict(extra="forbid")

    # On by default since Phase 2 T5 (pre-agreed rule, 2026-11-30): with the real tools the eval
    # passed 98.8% with thinking on vs 82.5% off (docs/phase2-report.md §5). This reversed Phase 1's
    # "off", which came from a stub-tool experiment. --no-think or /think turns it off.
    thinking: bool = True
    max_steps: int = 25
    max_consecutive_failures: int = 4  # the turn stops after this many failed calls in a row
    tool_output_max_chars: int = 4000  # default for every tool
    tool_output_limits: dict[str, int] = {"read_file": 8000, "web_fetch": 6000}


ShellKind = Literal["powershell", "bash"]


class ShellConfig(BaseModel):
    """How run_command starts its shell and how long a command may run."""

    model_config = ConfigDict(extra="forbid")

    # Git Bash since Phase 2 T5 (pre-agreed rule, 2026-11-30): 82% fewer failed tool calls than
    # PowerShell. Falls back to PowerShell for a run if bash_executable is missing (shell.py).
    kind: ShellKind = "bash"
    executable: str = "powershell.exe"
    bash_executable: str = r"C:\Program Files\Git\bin\bash.exe"
    default_timeout_s: int = 120
    max_timeout_s: int = 600


class WebConfig(BaseModel):
    """web_search and web_fetch. Every network call takes a timeout from here."""

    model_config = ConfigDict(extra="forbid")

    search_max_results: int = 5
    search_timeout_s: float = 15.0
    fetch_timeout_s: float = 20.0
    fetch_max_bytes: int = 3_000_000
    user_agent: str = "occ/0.2 (local command-line agent)"


class OccConfig(BaseModel):
    """The whole configuration. Each section has defaults, so an empty file is valid."""

    model_config = ConfigDict(extra="forbid")

    server: ServerConfig = ServerConfig()
    sampling: SamplingConfig = SamplingConfig()
    agent: AgentConfig = AgentConfig()
    shell: ShellConfig = ShellConfig()
    web: WebConfig = WebConfig()


def default_user_config_path() -> Path:
    """The per-user file, ~/.occ/config.toml."""
    return Path.home() / ".occ" / "config.toml"


def default_project_config_path(cwd: Path) -> Path:
    """The per-project file, ./.occ/config.toml, relative to the working directory."""
    return cwd / ".occ" / "config.toml"


def load_config(
    user_file: Path | None,
    project_file: Path | None,
    overrides: dict[str, Any],
) -> OccConfig:
    """Merge the sources and return a validated OccConfig.

    A missing file is not an error. Each source is validated as it is merged, so an error names
    the file that caused it. Raises ConfigError for bad TOML, an unknown key or a wrong type.
    """
    merged: dict[str, Any] = OccConfig().model_dump()
    sources: list[tuple[str, dict[str, Any]]] = [
        (_describe(user_file), _read_toml(user_file)),
        (_describe(project_file), _read_toml(project_file)),
        ("command line", overrides),
    ]
    for source_name, data in sources:
        candidate = _deep_merge(merged, data)
        try:
            OccConfig.model_validate(candidate)
        except ValidationError as exc:
            raise ConfigError(_format_validation_error(source_name, exc)) from exc
        merged = candidate
    return OccConfig.model_validate(merged)


def _describe(path: Path | None) -> str:
    """Name a config file in error messages."""
    return f"config file {path}" if path is not None else "config file"


def _read_toml(path: Path | None) -> dict[str, Any]:
    """Read one TOML file. A missing file (or no path) means no settings from that source."""
    if path is None or not path.is_file():
        return {}
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path} is not valid TOML: {exc}") from exc
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    return data


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of base with override applied. Nested dicts merge; other values replace."""
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _format_validation_error(source_name: str, exc: ValidationError) -> str:
    """Turn the first pydantic error into 'source: section.key: reason'."""
    first = exc.errors()[0]
    location = ".".join(str(part) for part in first["loc"]) or "(top level)"
    return f"{source_name}: invalid value for '{location}': {first['msg']}"
