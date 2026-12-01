"""Streaming client for llama-server's OpenAI-compatible chat endpoint.

The agent depends only on the `ChatModel` protocol, so tests can pass a fake model. `LLMClient`
is the real implementation. Every network call has a timeout taken from the config.

Tool calls arrive as fragments: the first one for an `index` carries the id and the name, the
rest carry pieces of the JSON arguments. They are joined per index and decoded only after the
stream ends (measured in Phase 1: spikes/phase1/results/t1_stream_TC4.json). Details and the
server-sent events format: occ/llm/README.md.
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from occ.config import SamplingConfig, ServerConfig
from occ.llm import toolcall_parser
from occ.llm.types import AssistantTurn, ServerInfo, ToolCall, Usage

log = logging.getLogger(__name__)

SSE_PREFIX: str = "data:"
WRITE_TIMEOUT_S: float = 30.0
POOL_TIMEOUT_S: float = 5.0
START_HINT: str = (
    "start it with .\\scripts\\start_server.ps1 in another terminal, "
    "or set server.base_url in the config if it runs elsewhere"
)


class LLMError(Exception):
    """The server answered with an error, or the reply could not be completed.

    The message is the server's own text where there is one, so the user sees what happened.
    """


class ServerUnavailable(LLMError):
    """The server cannot be reached. The message says how to start it."""


class ChatModel(Protocol):
    """What the agent depends on. `LLMClient` implements it, and so does the test fake."""

    def stream_chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        thinking: bool,
        on_text: Callable[[str], None],
        on_reasoning: Callable[[str], None],
    ) -> AssistantTurn:
        """Send `messages` with the `tools` schemas and return the complete reply.

        `on_text` and `on_reasoning` receive each piece of visible text and of thinking as it
        arrives. Raises LLMError (or ServerUnavailable) for server trouble; KeyboardInterrupt
        passes through.
        """
        ...


@dataclass
class _PendingCall:
    """A tool call while its fragments are still arriving."""

    id: str | None = None
    name: str | None = None
    pieces: list[str] = field(default_factory=list)


class LLMClient:
    """Calls llama-server over HTTP. Use `close()` (or a `with` block) to release the connection."""

    def __init__(self, cfg: ServerConfig, sampling: SamplingConfig | None = None) -> None:
        """Open an HTTP client for `cfg.base_url` with the configured timeouts.

        If the environment variable named by `cfg.api_key_env` is set, every request carries it
        as a Bearer token. `sampling` supplies temperature, top_p, min_p and max_tokens.
        """
        self._cfg = cfg
        self._sampling = sampling or SamplingConfig()
        headers: dict[str, str] = {}
        api_key = os.environ.get(cfg.api_key_env) if cfg.api_key_env else None
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"  # never logged
        self._http = httpx.Client(
            base_url=cfg.base_url,
            headers=headers,
            timeout=httpx.Timeout(
                connect=cfg.connect_timeout_s,
                read=cfg.read_timeout_s,
                write=WRITE_TIMEOUT_S,
                pool=POOL_TIMEOUT_S,
            ),
        )

    def __enter__(self) -> LLMClient:
        """Use as `with LLMClient(...) as client:`; the connection is closed at the end."""
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Close the connection pool."""
        self.close()

    def close(self) -> None:
        """Close the underlying HTTP connection pool."""
        self._http.close()

    def server_info(self) -> ServerInfo:
        """Check that the server is up and read its model alias and context size."""
        health = self._get("/health")
        if health.status_code != 200:
            raise LLMError(f"model server is not ready (HTTP {health.status_code}): {health.text}")
        props = self._get("/props").json()
        return ServerInfo(
            model_alias=str(props.get("model_alias", self._cfg.model)),
            n_ctx=int(props["default_generation_settings"]["n_ctx"]),
        )

    def stream_chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        thinking: bool,
        on_text: Callable[[str], None],
        on_reasoning: Callable[[str], None],
    ) -> AssistantTurn:
        """Send one chat request, stream the reply, and return the complete turn.

        `on_text` and `on_reasoning` are called with each piece as it arrives. Tool-call
        fragments are joined per index and decoded only after the stream ends.
        """
        body = self._request_body(messages, tools, thinking)
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        pending: dict[int, _PendingCall] = {}
        finish_reason: str | None = None
        usage: Usage | None = None

        try:
            with self._http.stream("POST", "/v1/chat/completions", json=body) as response:
                if response.status_code >= 400:
                    raise LLMError(_server_error_text(response))
                for line in response.iter_lines():
                    chunk = _parse_sse_line(line)
                    if chunk is None:
                        continue
                    if "error" in chunk:
                        raise LLMError(_error_message(chunk["error"]))
                    if chunk.get("usage"):
                        usage = _usage_from(chunk["usage"])
                    choices = chunk.get("choices") or []
                    if not choices:
                        continue
                    choice = choices[0]
                    if choice.get("finish_reason"):
                        finish_reason = choice["finish_reason"]
                    delta = choice.get("delta") or {}
                    text = delta.get("content")
                    if text:
                        content_parts.append(text)
                        on_text(text)
                    reasoning = delta.get("reasoning_content")
                    if reasoning:
                        reasoning_parts.append(reasoning)
                        on_reasoning(reasoning)
                    for fragment in delta.get("tool_calls") or []:
                        _add_fragment(pending, fragment)
        except httpx.ConnectError as exc:
            raise ServerUnavailable(self._unavailable_text()) from exc
        except httpx.ConnectTimeout as exc:
            raise ServerUnavailable(self._unavailable_text()) from exc
        except httpx.TimeoutException as exc:
            raise LLMError(
                f"model server timed out while answering ({exc}). Check the server log."
            ) from exc

        content = "".join(content_parts)
        tool_calls = [_finish_call(index, pending[index]) for index in sorted(pending)]
        if not tool_calls and toolcall_parser.FUNCTION_OPEN in content:
            tool_calls, content = toolcall_parser.parse(content)
        else:
            content = content.strip()

        return AssistantTurn(
            content=content,
            reasoning="".join(reasoning_parts),
            tool_calls=tool_calls,
            finish_reason=finish_reason,
            usage=usage,
        )

    def _request_body(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], thinking: bool
    ) -> dict[str, Any]:
        """The JSON body of one chat request. Sampling values come from config."""
        body: dict[str, Any] = {
            "model": self._cfg.model,
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True},
            "chat_template_kwargs": {"enable_thinking": thinking},
            "max_tokens": self._sampling.max_tokens,
            "temperature": self._sampling.temperature,
            "top_p": self._sampling.top_p,
            "min_p": self._sampling.min_p,
        }
        if tools:
            body["tools"] = tools
        return body

    def _get(self, path: str) -> httpx.Response:
        """A GET with the same error mapping as streaming."""
        try:
            return self._http.get(path)
        except httpx.ConnectError as exc:
            raise ServerUnavailable(self._unavailable_text()) from exc
        except httpx.ConnectTimeout as exc:
            raise ServerUnavailable(self._unavailable_text()) from exc
        except httpx.TimeoutException as exc:
            raise LLMError(f"model server timed out on {path} ({exc})") from exc

    def _unavailable_text(self) -> str:
        """The 'cannot connect' message, with how to start the server."""
        return f"cannot connect to the model server at {self._cfg.base_url}; {START_HINT}"


def _parse_sse_line(line: str) -> dict[str, Any] | None:
    """Decode one SSE line into a chunk. Returns None for blank lines, comments and [DONE]."""
    if not line.startswith(SSE_PREFIX):
        return None
    payload = line[len(SSE_PREFIX) :].strip()
    if payload == "[DONE]" or not payload:
        return None
    try:
        decoded = json.loads(payload)
    except json.JSONDecodeError:
        log.warning("skipping a malformed stream line (%d characters)", len(payload))
        return None
    return decoded if isinstance(decoded, dict) else None


def _add_fragment(pending: dict[int, _PendingCall], fragment: dict[str, Any]) -> None:
    """Merge one tool-call fragment into its call. The first fragment carries id and name."""
    index = int(fragment.get("index", 0))
    call = pending.setdefault(index, _PendingCall())
    if fragment.get("id"):
        call.id = fragment["id"]
    function = fragment.get("function") or {}
    if function.get("name"):
        call.name = function["name"]
    if function.get("arguments"):
        call.pieces.append(function["arguments"])


def _finish_call(index: int, call: _PendingCall) -> ToolCall:
    """Decode a finished call. Bad JSON becomes parse_error, never an exception."""
    raw = "".join(call.pieces)
    if not raw.strip():
        raw = "{}"  # a tool with no arguments may be sent with none at all
    call_id = call.id or f"call_{uuid.uuid4().hex[:8]}"
    try:
        decoded = json.loads(raw)
    except json.JSONDecodeError as exc:
        return ToolCall(
            id=call_id,
            name=call.name or "",
            raw_arguments=raw,
            arguments=None,
            parse_error=str(exc),
        )
    if not isinstance(decoded, dict):
        return ToolCall(
            id=call_id,
            name=call.name or "",
            raw_arguments=raw,
            arguments=None,
            parse_error="arguments must be a JSON object",
        )
    return ToolCall(
        id=call_id, name=call.name or "", raw_arguments=raw, arguments=decoded, parse_error=None
    )


def _usage_from(raw: dict[str, Any]) -> Usage:
    """The token counts from a `usage` chunk (missing values count as 0)."""
    return Usage(
        prompt_tokens=int(raw.get("prompt_tokens", 0)),
        completion_tokens=int(raw.get("completion_tokens", 0)),
    )


def _server_error_text(response: httpx.Response) -> str:
    """The server's error message from a 4xx or 5xx body, or the raw text if it is not JSON."""
    response.read()
    try:
        body = response.json()
    except json.JSONDecodeError:
        return f"model server returned HTTP {response.status_code}: {response.text[:500]}"
    if isinstance(body, dict) and "error" in body:
        return _error_message(body["error"])
    return f"model server returned HTTP {response.status_code}: {response.text[:500]}"


def _error_message(error: Any) -> str:
    """llama-server errors are {'error': {'message': ...}}. Fall back to the text."""
    if isinstance(error, dict) and error.get("message"):
        return str(error["message"])
    return str(error)
