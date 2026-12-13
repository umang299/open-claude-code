"""Streaming client for llama-server's OpenAI-compatible chat endpoint.

The agent depends only on the `ChatModel` protocol, so tests can pass a fake model. `LLMClient`
is the real implementation. Every network call has a timeout taken from the config.

Tool calls arrive as fragments: the first one for an `index` carries the id and the name, the
rest carry pieces of the JSON arguments. They are joined per index and decoded only after the
stream ends (measured in Phase 1: spikes/phase1/results/t1_stream_TC4.json). Details and the
server-sent events format: occ/llm/README.md.

Attributes:
    SSE_PREFIX: The prefix of a server-sent-events data line.
    WRITE_TIMEOUT_S: Timeout for sending a request body.
    POOL_TIMEOUT_S: Timeout for getting a connection from the pool.
    START_HINT: Advice appended when the server cannot be reached.
    UNAUTHORIZED_HINT: The message for HTTP 401 (occ and the server use different keys).
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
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
    "start it with scripts/start_server.sh in another terminal, "
    "or set server.base_url in the config if it runs elsewhere"
)


UNAUTHORIZED_HINT: str = (
    "the model server refused occ's API key (HTTP 401). occ and the server must use the same key: "
    "both read ~/.occ/api_key first and fall back to $OCC_API_KEY. Restart the server after "
    "changing the key (scripts/start_server.sh), or check server.api_key_file in the config"
)


def read_api_key(cfg: ServerConfig) -> str | None:
    """Find the model server's API key, in the same order scripts/start_server.sh uses.

    The order matters: if the two sources differ and occ picked the other one than the server, every
    request would get HTTP 401. A disagreement is logged as a warning (the keys never are).

    Args:
        cfg: The server config (`api_key_file` and `api_key_env`).

    Returns:
        The first non-empty, non-comment line of `api_key_file` if that file exists, otherwise the
        env var named by `api_key_env`, otherwise None.
    """
    from_file = _key_from_file(cfg.api_key_file) if cfg.api_key_file else None
    from_env = os.environ.get(cfg.api_key_env, "").strip() if cfg.api_key_env else ""
    if from_file is not None:
        if from_env and from_env != from_file:
            log.warning(
                "$%s is set but differs from %s; using the file (as the server does)",
                cfg.api_key_env,
                cfg.api_key_file,
            )
        return from_file
    return from_env or None


def _key_from_file(name: str) -> str | None:
    """Read the key from a key file. Warns if other users can read the file.

    Args:
        name: The file path; `~` is expanded.

    Returns:
        The first non-empty, non-comment line, or None if the file is missing, unreadable or empty.
    """
    path = Path(name).expanduser()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except FileNotFoundError:
        return None
    except OSError as exc:
        log.warning("cannot read the API key file %s: %s", path, exc)
        return None
    if path.stat().st_mode & 0o077:
        log.warning("the API key file %s is readable by other users; chmod 600 it", path)
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#"):
            return stripped
    return None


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

        Args:
            messages: The conversation, as OpenAI chat messages.
            tools: The tool schemas (`ToolRegistry.schemas()`); may be empty.
            thinking: Whether the model should think before answering.
            on_text: Called with each piece of visible text as it arrives.
            on_reasoning: Called with each piece of thinking as it arrives.

        Returns:
            The complete reply.

        Raises:
            LLMError: The server reported an error or the reply could not be completed.
            ServerUnavailable: The server cannot be reached.
            KeyboardInterrupt: Passed through unchanged.
        """
        ...


@dataclass
class _PendingCall:
    """A tool call while its fragments are still arriving.

    Attributes:
        id: The call id, from the first fragment.
        name: The tool name, from the first fragment.
        pieces: The pieces of the JSON arguments, in order.
    """

    id: str | None = None
    name: str | None = None
    pieces: list[str] = field(default_factory=list)


class LLMClient:
    """Calls llama-server over HTTP. Use `close()` (or a `with` block) to release the connection."""

    def __init__(self, cfg: ServerConfig, sampling: SamplingConfig | None = None) -> None:
        """Open an HTTP client for `cfg.base_url` with the configured timeouts.

        Args:
            cfg: The server config. If an API key is configured (`read_api_key`), every request
                carries it as a Bearer token.
            sampling: Temperature, top_p, min_p and max_tokens. Defaults to `SamplingConfig()`.
        """
        self._cfg = cfg
        self._sampling = sampling or SamplingConfig()
        headers: dict[str, str] = {}
        api_key = read_api_key(cfg)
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
        """Use as `with LLMClient(...) as client:`; the connection is closed at the end.

        Returns:
            This client.
        """
        return self

    def __exit__(self, *exc_info: object) -> None:
        """Close the connection pool.

        Args:
            *exc_info: The exception details, if any (not suppressed).
        """
        self.close()

    def close(self) -> None:
        """Close the underlying HTTP connection pool."""
        self._http.close()

    def server_info(self) -> ServerInfo:
        """Check that the server is up and read its model alias and context size.

        Returns:
            The model alias and the context size (`n_ctx`).

        Raises:
            ServerUnavailable: The server cannot be reached.
            LLMError: The server is not ready, refused the API key (HTTP 401), or sent an
                unexpected `/props` answer.
        """
        health = self._get("/health")
        if health.status_code != 200:
            raise LLMError(f"model server is not ready (HTTP {health.status_code}): {health.text}")
        response = self._get("/props")
        if response.status_code == 401:
            raise LLMError(UNAUTHORIZED_HINT)
        if response.status_code != 200:
            raise LLMError(_server_error_text(response))
        try:
            props = response.json()
            n_ctx = int(props["default_generation_settings"]["n_ctx"])
        except (ValueError, KeyError, TypeError) as exc:
            raise LLMError(f"unexpected /props answer from the model server: {exc!r}") from exc
        return ServerInfo(model_alias=str(props.get("model_alias", self._cfg.model)), n_ctx=n_ctx)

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

        Tool-call fragments are joined per index and decoded only after the stream ends. If the
        server returned a tool call as raw `<function …>` text, the fallback parser extracts it.

        Args:
            messages: The conversation, as OpenAI chat messages.
            tools: The tool schemas; omitted from the request when empty.
            thinking: Whether the model should think before answering.
            on_text: Called with each piece of visible text as it arrives.
            on_reasoning: Called with each piece of thinking as it arrives.

        Returns:
            The complete reply: content, reasoning, tool calls, finish reason and usage.

        Raises:
            LLMError: An HTTP error (with a clear message for 401), an error in the stream, or a
                read timeout.
            ServerUnavailable: The server cannot be reached.
        """
        body = self._request_body(messages, tools, thinking)
        content_parts: list[str] = []
        reasoning_parts: list[str] = []
        pending: dict[int, _PendingCall] = {}
        finish_reason: str | None = None
        usage: Usage | None = None

        try:
            with self._http.stream("POST", "/v1/chat/completions", json=body) as response:
                if response.status_code == 401:
                    raise LLMError(UNAUTHORIZED_HINT)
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
        """Build the JSON body of one chat request. Sampling values come from the config.

        Args:
            messages: The conversation.
            tools: The tool schemas; left out when empty.
            thinking: Passed as `chat_template_kwargs.enable_thinking`.

        Returns:
            The request body (streaming, with usage reporting).
        """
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
        """Send a GET with the same error mapping as streaming.

        Args:
            path: The endpoint, e.g. `/health`.

        Returns:
            The response, whatever its status code.

        Raises:
            ServerUnavailable: The server cannot be reached.
            LLMError: The request timed out.
        """
        try:
            return self._http.get(path)
        except httpx.ConnectError as exc:
            raise ServerUnavailable(self._unavailable_text()) from exc
        except httpx.ConnectTimeout as exc:
            raise ServerUnavailable(self._unavailable_text()) from exc
        except httpx.TimeoutException as exc:
            raise LLMError(f"model server timed out on {path} ({exc})") from exc

    def _unavailable_text(self) -> str:
        """Build the 'cannot connect' message.

        Returns:
            The message, with the server address and how to start it.
        """
        return f"cannot connect to the model server at {self._cfg.base_url}; {START_HINT}"


def _parse_sse_line(line: str) -> dict[str, Any] | None:
    """Decode one server-sent-events line into a chunk.

    Args:
        line: One line of the stream.

    Returns:
        The decoded JSON object, or None for blank lines, comments, `[DONE]` and malformed JSON
        (which is logged).
    """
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
    """Merge one tool-call fragment into its call. The first fragment carries id and name.

    Args:
        pending: The calls being assembled, by index; updated in place.
        fragment: One entry of `delta.tool_calls`.
    """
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
    """Decode a finished call's arguments.

    Args:
        index: The call's index in the stream (unused except for ordering by the caller).
        call: The assembled fragments.

    Returns:
        The tool call. Bad JSON, or JSON that is not an object, becomes `parse_error`, never an
        exception. A call without an id gets a generated one.
    """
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
    """Read the token counts from a `usage` chunk.

    Args:
        raw: The chunk's `usage` object.

    Returns:
        The counts; missing values count as 0.
    """
    return Usage(
        prompt_tokens=int(raw.get("prompt_tokens", 0)),
        completion_tokens=int(raw.get("completion_tokens", 0)),
    )


def _server_error_text(response: httpx.Response) -> str:
    """Extract the server's error message from a 4xx or 5xx response.

    Args:
        response: The failed response (its body is read here).

    Returns:
        The server's `error.message`, or the status and the first 500 characters of the body.
    """
    response.read()
    try:
        body = response.json()
    except json.JSONDecodeError:
        return f"model server returned HTTP {response.status_code}: {response.text[:500]}"
    if isinstance(body, dict) and "error" in body:
        return _error_message(body["error"])
    return f"model server returned HTTP {response.status_code}: {response.text[:500]}"


def _error_message(error: Any) -> str:
    """Turn a llama-server error object into text.

    Args:
        error: The `error` value; usually `{'message': ...}`.

    Returns:
        The message, or the value as text.
    """
    if isinstance(error, dict) and error.get("message"):
        return str(error["message"])
    return str(error)
