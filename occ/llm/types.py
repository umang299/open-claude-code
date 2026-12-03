"""Plain data types the LLM client returns and the agent works with (plan section 6.1)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolCall:
    """One tool call the model asked for.

    Attributes:
        id: The call id; the matching `tool` message must carry it.
        name: The tool name.
        raw_arguments: The JSON string exactly as received.
        arguments: `raw_arguments` decoded, or None if decoding failed.
        parse_error: The decoder's message when decoding failed, else None.
    """

    id: str
    name: str
    raw_arguments: str
    arguments: dict[str, Any] | None
    parse_error: str | None = None


@dataclass
class Usage:
    """Token counts reported by the server for one request.

    Attributes:
        prompt_tokens: Tokens in the request (system prompt, schemas, history).
        completion_tokens: Tokens the model generated, including reasoning.
    """

    prompt_tokens: int
    completion_tokens: int


@dataclass
class AssistantTurn:
    """The complete result of one streamed model request.

    Attributes:
        content: The visible text ("" if none).
        reasoning: The thinking, from `reasoning_content` ("" if none).
        tool_calls: The tool calls, in order (empty if none).
        finish_reason: Why the model stopped: "stop", "tool_calls", "length", ...
        usage: Token counts, if the server reported them.
    """

    content: str  # visible text ("" if none)
    reasoning: str  # reasoning_content ("" if none)
    tool_calls: list[ToolCall] = field(default_factory=list)  # empty if none
    finish_reason: str | None = None  # "stop", "tool_calls", "length", ...
    usage: Usage | None = None


@dataclass
class ServerInfo:
    """What the server reports about itself at startup.

    Attributes:
        model_alias: The model name the server reports.
        n_ctx: The context window per slot, from /props.
    """

    model_alias: str
    n_ctx: int  # context window per slot, from /props
