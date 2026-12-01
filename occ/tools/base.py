"""The tool framework: the base class every tool extends, plus the shared result types.

A tool describes itself to the model with `schema()` (an OpenAI-style function dict) and runs
with `run()`. Tools never raise for expected problems: they return a ToolResult with is_error set,
so the model can read the problem and correct itself.

Permission questions are answered per call (Phase 2): `needs_permission` decides whether a call
asks at all, and `remember_scopes` says which "always" choices the prompt may offer for it.
`validate` runs before the permission prompt, so a call that cannot succeed (for example an
edit to a file the model has not read) is refused without bothering the user.
"""

from __future__ import annotations

import json
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel

from occ.config import OccConfig

TRUNCATION_HEAD_SHARE: float = 0.4  # keep the first 40% of the allowed characters ...


class Scope(Enum):
    """How long an 'always' choice lasts. A tool offers only the scopes it names."""

    SESSION = "session"
    PROJECT = "project"  # saved to .occ/permissions.json


@dataclass
class ToolContext:
    """What a tool may read from the session.

    `cwd` is where relative paths start; run_command updates it. `project_root` is the folder occ
    was started in: file tools act freely inside it. `read_state` maps a normcased absolute path
    to the file's st_mtime_ns when the model last read or wrote it (read-before-write).
    """

    cwd: Path
    config: OccConfig
    project_root: Path | None = None
    read_state: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.project_root is None:
            self.project_root = self.cwd.resolve()


@dataclass
class ToolResult:
    """The result of one tool call. `output` is the text sent back to the model.

    `exit_code` is set only by run_command; the audit log records it.
    """

    output: str
    is_error: bool = False
    exit_code: int | None = None


@dataclass(frozen=True)
class CommandAnalysis:
    """How a shell command splits into commands, for the permission rules (T6).

    `simple` is True for one command. For a compound line `keys` holds one permission key per
    command name (None if the line cannot be analysed safely); `names` holds the names for the
    prompt.
    """

    simple: bool
    keys: tuple[str, ...] | None
    names: tuple[str, ...] = ()


class Tool(ABC):
    """Base class for tools.

    Subclasses set the class attributes and implement `run`. `Args` is a flat pydantic model
    whose fields are the arguments the model must send.
    """

    name: ClassVar[str]
    description: ClassVar[str]  # one or two short sentences; sent on every request
    Args: ClassVar[type[BaseModel]]

    def schema(self) -> dict[str, Any]:
        """Return the OpenAI tool dict. `title` keys pydantic adds are stripped to save tokens."""
        parameters = _strip_schema_titles(self.Args.model_json_schema())
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": parameters,
            },
        }

    def needs_permission(self, args: BaseModel, ctx: ToolContext) -> bool:
        """Whether this call must ask the user. Default True (fail closed)."""
        return True

    def describe_call(self, args: BaseModel) -> str:
        """One line for the UI and the permission prompt. Subclasses should make it readable."""
        return f"{self.name} {json.dumps(args.model_dump(), ensure_ascii=False)}"

    def risk_text(self, args: BaseModel) -> str:
        """The text the risky patterns are checked against. Default: the one-line summary.

        A tool whose summary may be shortened must return the full text here, or a long call could
        hide a risky part past the cut.
        """
        return self.describe_call(args)

    def permission_key(self, args: BaseModel, ctx: ToolContext) -> str:
        """What 'always' remembers. The default is per tool, so all its calls share it."""
        return self.name

    def remember_scopes(self, args: BaseModel, ctx: ToolContext) -> frozenset[Scope]:
        """The 'always' choices offered for this call. Empty set = ask every time (the default)."""
        return frozenset()

    def warning(self, args: BaseModel, ctx: ToolContext) -> str | None:
        """An extra warning for the prompt (for example a protected folder). None = no warning.

        The permission manager also checks the describe_call text against the risky patterns.
        """
        return None

    def analyse_command(self, args: BaseModel, ctx: ToolContext) -> CommandAnalysis | None:
        """Split a shell command into its commands, for compound-command rules. None = not a
        shell command, so the normal single-key rules apply."""
        return None

    def preview(self, args: BaseModel, ctx: ToolContext) -> str | None:
        """Text shown in the permission prompt, such as a diff. Changes nothing."""
        return None

    def validate(self, args: BaseModel, ctx: ToolContext) -> str | None:
        """An error message if this call cannot succeed, else None. Runs before the prompt.

        Only checks that need no change to anything belong here. run() must check again.
        """
        return None

    def output_limit(self, ctx: ToolContext) -> int:
        """Largest output sent to the model, in characters: the per-tool override from the
        config (agent.tool_output_limits), or agent.tool_output_max_chars."""
        agent = ctx.config.agent
        return agent.tool_output_limits.get(self.name, agent.tool_output_max_chars)

    @abstractmethod
    def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        """Do the work. Return a ToolResult; do not raise for expected failures."""


def truncate(text: str, max_chars: int) -> str:
    """Shorten text to about max_chars, keeping its start and its end.

    The end usually holds the errors and summaries, so it gets 60% of the budget and the start
    gets 40%. The omitted middle is replaced by a marker. The result is never longer than
    max_chars plus the marker.
    """
    if len(text) <= max_chars:
        return text
    head_len = int(max_chars * TRUNCATION_HEAD_SHARE)
    tail_len = max_chars - head_len
    omitted = len(text) - head_len - tail_len
    marker = f"\n[... {omitted:,} characters omitted ...]\n"
    tail = text[len(text) - tail_len :] if tail_len > 0 else ""
    return text[:head_len] + marker + tail


def _strip_schema_titles(node: Any) -> Any:
    """Remove pydantic's schema `title` entries, but keep any argument that is named 'title'.

    Property names live under a `properties` map, where 'title' is a field name, not metadata.
    """
    if isinstance(node, dict):
        cleaned: dict[str, Any] = {}
        for key, value in node.items():
            if key == "title" and isinstance(value, str):
                continue
            if key == "properties" and isinstance(value, dict):
                cleaned[key] = {name: _strip_schema_titles(sub) for name, sub in value.items()}
            else:
                cleaned[key] = _strip_schema_titles(value)
        return cleaned
    if isinstance(node, list):
        return [_strip_schema_titles(item) for item in node]
    return node
