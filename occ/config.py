"""Configuration: defaults, then the user file, then the project file, then command-line overrides.

Later sources win, key by key: a file that sets `server.base_url` does not wipe the other keys of
`server`. Every model uses `extra="forbid"`, so a typo in a key name is an error, not a silent
no-op. An error always names the source (file path or "command line") and the key.

The user file is ~/.occ/config.toml and the project file ./.occ/config.toml. Every key, with its
default and meaning, is listed in occ/README.md ("Configuration reference").
"""

from __future__ import annotations

import shutil
import tomllib
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError


class ConfigError(Exception):
    """A configuration file or option is invalid. The message names the source and the key."""


class ServerConfig(BaseModel):
    """Where llama-server is, how to authenticate, and how long to wait for it.

    Attributes:
        base_url: The server address.
        model: The model alias sent in requests.
        api_key_env: The NAME of the environment variable that may hold the API key (never the
            key itself). Used only when `api_key_file` does not exist.
        api_key_file: A file holding the API key (its first non-comment line). Read first, in the
            same order `scripts/start_server.sh` uses, so occ and the server always agree.
        connect_timeout_s: Seconds to wait for a connection.
        read_timeout_s: Seconds to wait between streamed pieces (generation can be slow).
    """

    model_config = ConfigDict(extra="forbid")

    base_url: str = "http://127.0.0.1:8080"
    model: str = "MiniCPM5-2B"
    api_key_env: str = "OCC_API_KEY"  # NAME of the env var, never the key itself
    # A file holding the key (first non-comment line). Read before the env var, the same order
    # scripts/start_server.sh uses; the server gets the same file as --api-key-file.
    api_key_file: str = "~/.occ/api_key"
    connect_timeout_s: float = 5.0
    read_timeout_s: float = 300.0


class SamplingConfig(BaseModel):
    """Sampling parameters sent with every chat request.

    Attributes:
        temperature: Sampling temperature (MiniCPM's recommendation: 1.0).
        top_p: Nucleus sampling threshold.
        min_p: Must stay 0.0: llama.cpp's default 0.05 makes this model repeat itself.
        max_tokens: Cap per reply, including reasoning.
    """

    model_config = ConfigDict(extra="forbid")

    temperature: float = 1.0
    top_p: float = 0.95
    min_p: float = 0.0
    max_tokens: int = 4096


class AgentConfig(BaseModel):
    """Agent loop behaviour.

    Attributes:
        thinking: Whether the model thinks before answering (`--no-think` and `/think` change it).
        max_steps: Model requests allowed in one turn before it stops with `step_limit`.
        max_consecutive_failures: Failed tool calls in a row before the turn stops (denials do
            not count).
        tool_output_max_chars: Default truncation of tool output sent to the model.
        tool_output_limits: Per-tool overrides of `tool_output_max_chars`.
    """

    model_config = ConfigDict(extra="forbid")

    # On by default since Phase 2 T5 (pre-agreed rule, 2026-11-30): with the real tools the eval
    # passed 98.8% with thinking on vs 82.5% off (docs/phase2-report.md §5). This reversed Phase 1's
    # "off", which came from a stub-tool experiment. --no-think or /think turns it off.
    thinking: bool = True
    max_steps: int = 25
    max_consecutive_failures: int = 4  # the turn stops after this many failed calls in a row
    tool_output_max_chars: int = 4000  # default for every tool
    tool_output_limits: dict[str, int] = {"read_file": 8000, "web_fetch": 6000, "skill": 8000}


def _default_bash() -> str:
    """Find the default bash.

    Returns:
        bash from PATH, or /bin/bash if PATH has none.
    """
    return shutil.which("bash") or "/bin/bash"


class ShellConfig(BaseModel):
    """How run_command starts bash and how long a command may run.

    Attributes:
        executable: The bash binary.
        default_timeout_s: Seconds per command, unless the model asks otherwise.
        max_timeout_s: The most a command may ask for.
    """

    model_config = ConfigDict(extra="forbid")

    executable: str = Field(default_factory=_default_bash)  # the bash binary
    default_timeout_s: int = 120
    max_timeout_s: int = 600


class WebConfig(BaseModel):
    """web_search and web_fetch. Every network call takes a timeout from here.

    Attributes:
        search_max_results: Results returned by one search.
        search_timeout_s: Timeout of one search request.
        fetch_timeout_s: Timeout of one page fetch.
        fetch_max_bytes: Page bodies are cut here.
        user_agent: The User-Agent header; deliberately generic.
    """

    model_config = ConfigDict(extra="forbid")

    search_max_results: int = 5
    search_timeout_s: float = 15.0
    fetch_timeout_s: float = 20.0
    fetch_max_bytes: int = 3_000_000
    user_agent: str = "occ/0.2 (local command-line agent)"


class SkillsConfig(BaseModel):
    """Skills: where the user's skills are, and how big the index in the system prompt may get.

    Attributes:
        enabled: Load skills at all. False means no skill tool and no index.
        user_dir: The user's skills folder.
        index_max_skills: Skills listed in the system prompt's index; the rest are counted.
        index_max_desc_chars: Each description in the index is shortened to this many
            characters, on a word boundary.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    user_dir: str = "~/.occ/skills"
    index_max_skills: int = 15
    index_max_desc_chars: int = 160


class OccConfig(BaseModel):
    """The whole configuration. Each section has defaults, so an empty file is valid.

    Attributes:
        server: The model server.
        sampling: Sampling parameters.
        agent: The agent loop.
        shell: run_command.
        web: web_search and web_fetch.
        skills: Skills (Phase 3).
    """

    model_config = ConfigDict(extra="forbid")

    server: ServerConfig = ServerConfig()
    sampling: SamplingConfig = SamplingConfig()
    agent: AgentConfig = AgentConfig()
    shell: ShellConfig = ShellConfig()
    web: WebConfig = WebConfig()
    skills: SkillsConfig = SkillsConfig()


def default_user_config_path() -> Path:
    """Locate the per-user config file.

    Returns:
        ~/.occ/config.toml (it need not exist).
    """
    return Path.home() / ".occ" / "config.toml"


def default_project_config_path(cwd: Path) -> Path:
    """Locate the per-project config file.

    Args:
        cwd: The folder occ was started in.

    Returns:
        <cwd>/.occ/config.toml (it need not exist).
    """
    return cwd / ".occ" / "config.toml"


def load_config(
    user_file: Path | None,
    project_file: Path | None,
    overrides: dict[str, Any],
) -> OccConfig:
    """Merge the config sources and validate the result.

    Each source is validated as it is merged, so an error names the file that caused it.

    Args:
        user_file: The user file, or None to skip it. A missing file is not an error.
        project_file: The project file, or None to skip it. A missing file is not an error.
        overrides: Command-line values, as nested dicts (e.g. `{"agent": {"thinking": False}}`).

    Returns:
        The validated configuration.

    Raises:
        ConfigError: Bad TOML, an unknown key or a wrong type; the message names the source.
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
    """Name a config file in error messages.

    Args:
        path: The file, or None.

    Returns:
        'config file <path>', or just 'config file'.
    """
    return f"config file {path}" if path is not None else "config file"


def _read_toml(path: Path | None) -> dict[str, Any]:
    """Read one TOML file.

    Args:
        path: The file, or None.

    Returns:
        Its contents, or an empty dict if there is no path or the file does not exist.

    Raises:
        ConfigError: The file is not valid TOML or cannot be read.
    """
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
    """Apply one source on top of another. Nested dicts merge; other values replace.

    Args:
        base: The values so far (not modified).
        override: The new source.

    Returns:
        A merged copy.
    """
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _format_validation_error(source_name: str, exc: ValidationError) -> str:
    """Describe the first pydantic error for the user.

    Args:
        source_name: Where the bad value came from.
        exc: The validation error.

    Returns:
        "<source>: invalid value for '<section.key>': <reason>".
    """
    first = exc.errors()[0]
    location = ".".join(str(part) for part in first["loc"]) or "(top level)"
    return f"{source_name}: invalid value for '{location}': {first['msg']}"
