"""The tool framework: the base class every tool extends, plus the shared result types.

A tool describes itself to the model with `schema()` (an OpenAI-style function dict) and runs
with `run()`. Tools never raise for expected problems: they return a ToolResult with is_error set,
so the model can read the problem and correct itself.

Permission questions are answered per call (Phase 2): `needs_permission` decides whether a call
asks at all, and `remember_scopes` says which "always" choices the prompt may offer for it.
`validate` runs before the permission prompt, so a call that cannot succeed (for example an
edit to a file the model has not read) is refused without bothering the user.

Attributes:
    TRUNCATION_HEAD_SHARE: The share of a truncated output kept from its start; the rest of the
        budget keeps its end.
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
    """How long an 'always' choice lasts. A tool offers only the scopes it names.

    Attributes:
        SESSION: Until occ exits.
        PROJECT: Saved to `.occ/permissions.json` in the project root.
    """

    SESSION = "session"
    PROJECT = "project"  # saved to .occ/permissions.json


@dataclass
class ToolContext:
    """What a tool may read from the session.

    Attributes:
        cwd: Where relative paths start. `run_command` updates it after a `cd`.
        config: The session's configuration.
        project_root: The folder occ was started in; file tools act freely inside it. Defaults
            to the resolved `cwd`.
        read_state: Maps a resolved absolute path to the file's `st_mtime_ns` when the model last
            read or wrote it (read-before-write).
    """

    cwd: Path
    config: OccConfig
    project_root: Path | None = None
    read_state: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Default `project_root` to the resolved working directory."""
        if self.project_root is None:
            self.project_root = self.cwd.resolve()


@dataclass
class ToolResult:
    """The result of one tool call.

    Attributes:
        output: The text sent back to the model.
        is_error: True if the call failed; the agent counts consecutive failures.
        exit_code: The command's exit code. Set only by `run_command`; the audit log records it.
    """

    output: str
    is_error: bool = False
    exit_code: int | None = None


@dataclass(frozen=True)
class CommandAnalysis:
    """How a shell command splits into commands, for the permission rules (T6).

    Attributes:
        simple: True for one simple command.
        keys: One permission key per command name, or None if the line cannot be analysed
            safely (then it is asked about every time).
        names: The command names, for the permission prompt.
    """

    simple: bool
    keys: tuple[str, ...] | None
    names: tuple[str, ...] = ()


class Tool(ABC):
    """Base class for tools.

    Subclasses set the class attributes and implement `run`. The other hooks have safe defaults:
    ask every time, offer no "always", no preview.

    Attributes:
        name: The tool name the model calls.
        description: One or two short sentences; sent to the model on every request.
        Args: A flat pydantic model whose fields are the arguments the model must send. It must
            not have a class docstring: pydantic would copy it into the schema.
    """

    name: ClassVar[str]
    description: ClassVar[str]  # one or two short sentences; sent on every request
    Args: ClassVar[type[BaseModel]]

    def schema(self) -> dict[str, Any]:
        """Build the OpenAI tool dict sent to the model.

        Returns:
            `{"type": "function", "function": {name, description, parameters}}`, with the `title`
            keys pydantic adds stripped to save tokens.
        """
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
        """Decide whether this call must ask the user.

        Args:
            args: The validated arguments.
            ctx: The session context.

        Returns:
            True to ask (the default: fail closed), False to run without asking.
        """
        return True

    def describe_call(self, args: BaseModel) -> str:
        """Summarise the call in one line for the UI and the permission prompt.

        Args:
            args: The validated arguments.

        Returns:
            A readable one-line summary. Subclasses should override the JSON default.
        """
        return f"{self.name} {json.dumps(args.model_dump(), ensure_ascii=False)}"

    def risk_text(self, args: BaseModel) -> str:
        """Give the text the risky patterns are checked against.

        A tool whose summary may be shortened must return the full text here, or a long call could
        hide a risky part past the cut.

        Args:
            args: The validated arguments.

        Returns:
            The text to check. Default: the one-line summary.
        """
        return self.describe_call(args)

    def permission_key(self, args: BaseModel, ctx: ToolContext) -> str:
        """Give the key an 'always' answer remembers.

        Args:
            args: The validated arguments.
            ctx: The session context.

        Returns:
            The key. The default is the tool name, so all its calls share it.
        """
        return self.name

    def remember_scopes(self, args: BaseModel, ctx: ToolContext) -> frozenset[Scope]:
        """List the 'always' choices the prompt may offer for this call.

        Args:
            args: The validated arguments.
            ctx: The session context.

        Returns:
            The offered scopes. An empty set (the default) means ask every time.
        """
        return frozenset()

    def warning(self, args: BaseModel, ctx: ToolContext) -> str | None:
        """Give an extra warning for the prompt, for example a protected folder.

        The permission manager also checks `risk_text` against the risky patterns.

        Args:
            args: The validated arguments.
            ctx: The session context.

        Returns:
            The warning text, or None for no warning.
        """
        return None

    def analyse_command(self, args: BaseModel, ctx: ToolContext) -> CommandAnalysis | None:
        """Split a shell command into its commands, for the compound-command rules.

        Args:
            args: The validated arguments.
            ctx: The session context.

        Returns:
            The analysis, or None if this is not a shell command (the normal single-key rules
            then apply).
        """
        return None

    def preview(self, args: BaseModel, ctx: ToolContext) -> str | None:
        """Build text shown in the permission prompt, such as a diff. Changes nothing.

        Args:
            args: The validated arguments.
            ctx: The session context.

        Returns:
            The preview text, or None for no preview.
        """
        return None

    def validate(self, args: BaseModel, ctx: ToolContext) -> str | None:
        """Check, before the prompt, whether this call can succeed at all.

        Only checks that change nothing belong here; `run()` must check again.

        Args:
            args: The validated arguments.
            ctx: The session context.

        Returns:
            An error message if the call cannot succeed, else None.
        """
        return None

    def output_limit(self, ctx: ToolContext) -> int:
        """Give the largest output sent to the model, in characters.

        Args:
            ctx: The session context.

        Returns:
            The per-tool override from `agent.tool_output_limits`, else
            `agent.tool_output_max_chars`.
        """
        agent = ctx.config.agent
        return agent.tool_output_limits.get(self.name, agent.tool_output_max_chars)

    @abstractmethod
    def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        """Do the work.

        Args:
            args: The validated arguments.
            ctx: The session context. A tool may update `ctx.cwd` and `ctx.read_state`.

        Returns:
            The result. Expected failures are returned with `is_error=True`, never raised.
        """


def truncate(text: str, max_chars: int) -> str:
    """Shorten text to about `max_chars`, keeping its start and its end.

    The end usually holds the errors and summaries, so it gets 60% of the budget and the start
    gets 40%. The omitted middle is replaced by a marker.

    Args:
        text: The text to shorten.
        max_chars: The character budget.

    Returns:
        The text unchanged if it fits, else head + marker + tail. Never longer than `max_chars`
        plus the marker.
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

    Args:
        node: A JSON schema, or any part of one.

    Returns:
        A cleaned copy.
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
