"""Fallback parser for tool calls written as text in the reply.

llama-server normally turns the model's output into `tool_calls` itself, so this parser is only a
safety net. It reads the MiniCPM5 format:

    <function name="get_weather"><param name="city">Paris</param></function>

A parameter value may be wrapped in <![CDATA[ ... ]]> and may span several lines. Malformed or
cut-off XML never raises: the broken part is dropped and a warning is logged.

Attributes:
    FUNCTION_OPEN: The text that marks the start of a call block; the client checks for it
        before calling `parse`.
"""

from __future__ import annotations

import json
import logging
import re
import uuid

from occ.llm.types import ToolCall

log = logging.getLogger(__name__)

_FUNCTION_RE = re.compile(r'<function\s+name="([^"]+)"\s*>(.*?)</function>', re.DOTALL)
_PARAM_RE = re.compile(r'<param\s+name="([^"]+)"\s*>(.*?)</param>', re.DOTALL)
_CDATA_RE = re.compile(r"^\s*<!\[CDATA\[(.*)\]\]>\s*$", re.DOTALL)
FUNCTION_OPEN: str = "<function name="


def parse(text: str) -> tuple[list[ToolCall], str]:
    """Extract the tool calls written as text in a reply.

    Text before and after the blocks is kept. A `<function` that is never closed is treated as
    cut-off output: it is dropped, and so is the rest of the text after it.

    Args:
        text: The reply's visible content.

    Returns:
        The tool calls found, and the text with the call blocks removed (stripped).
    """
    if not text:
        return [], ""

    calls: list[ToolCall] = []
    kept: list[str] = []
    position = 0
    for match in _FUNCTION_RE.finditer(text):
        kept.append(text[position : match.start()])
        position = match.end()
        calls.append(_build_call(match.group(1), match.group(2)))

    remainder = text[position:]
    kept.append(remainder)
    cleaned = "".join(kept)

    cut = cleaned.find(FUNCTION_OPEN)
    if cut != -1:
        log.warning("unclosed <function> block in model output; dropped the rest of the text")
        cleaned = cleaned[:cut]

    return calls, cleaned.strip()


def _build_call(name: str, body: str) -> ToolCall:
    """Turn one <function> block into a ToolCall.

    Args:
        name: The function name from the opening tag.
        body: The text between the tags, holding the <param> elements.

    Returns:
        The call, with string parameter values and a generated id.
    """
    arguments: dict[str, str] = {}
    for param_match in _PARAM_RE.finditer(body):
        arguments[param_match.group(1)] = _param_value(param_match.group(2))
    raw_arguments = json.dumps(arguments, ensure_ascii=False)
    return ToolCall(
        id=f"call_{uuid.uuid4().hex[:8]}",
        name=name,
        raw_arguments=raw_arguments,
        arguments=arguments,
        parse_error=None,
    )


def _param_value(raw: str) -> str:
    """Get the value of one parameter.

    Args:
        raw: The text between <param> and </param>.

    Returns:
        The CDATA content exactly as written, otherwise the raw text stripped.
    """
    cdata = _CDATA_RE.match(raw)
    if cdata:
        return cdata.group(1)
    return raw.strip()
