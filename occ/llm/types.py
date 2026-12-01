"""Plain data types the LLM client returns and the agent works with (plan section 6.1)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolCall:
    """One tool call the model asked for.

    `raw_arguments` is the JSON string exactly as received. `arguments` is that string decoded,
    or None if decoding failed, in which case `parse_error` holds the decoder's message.
    """

    id: str
    name: str
    raw_arguments: str
    arguments: dict[str, Any] | None
    parse_error: str | None = None


@dataclass
class Usage:
    """Token counts reported by the server for one request."""

    prompt_tokens: int
    completion_tokens: int


@dataclass
class AssistantTurn:
    """The complete result of one streamed model request."""

    content: str  # visible text ("" if none)
    reasoning: str  # reasoning_content ("" if none)
    tool_calls: list[ToolCall] = field(default_factory=list)  # empty if none
    finish_reason: str | None = None  # "stop", "tool_calls", "length", ...
    usage: Usage | None = None


@dataclass
class ServerInfo:
    """What the server reports about itself at startup."""

    model_alias: str
    n_ctx: int  # context window per slot, from /props
