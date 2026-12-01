"""The tool framework: schema output, the registry, and output truncation."""

from __future__ import annotations

import json
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel, Field

from occ.tools.base import Tool, ToolContext, ToolResult, truncate
from occ.tools.registry import ToolRegistry


class SearchArgs(BaseModel):
    query: str = Field(description="What to search for")
    title: str | None = Field(default=None, description="An argument that is named 'title'")
    limit: int = 10


class SearchTool(Tool):
    name: ClassVar[str] = "search"
    description: ClassVar[str] = "Search the notes. Returns matching lines."
    Args: ClassVar[type[BaseModel]] = SearchArgs
    needs_permission: ClassVar[bool] = False

    def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        return ToolResult(output="ok")


def _has_key(node: Any, key: str) -> bool:
    """True if `key` appears as a dict key anywhere in a nested structure."""
    if isinstance(node, dict):
        return key in node or any(_has_key(value, key) for value in node.values())
    if isinstance(node, list):
        return any(_has_key(item, key) for item in node)
    return False


def test_schema_has_openai_shape_with_description_passed_through() -> None:
    schema = SearchTool().schema()

    assert schema["type"] == "function"
    assert schema["function"]["name"] == "search"
    assert schema["function"]["description"] == "Search the notes. Returns matching lines."


def test_schema_lists_required_arguments() -> None:
    parameters = SearchTool().schema()["function"]["parameters"]

    assert parameters["required"] == ["query"]
    assert parameters["properties"]["query"]["description"] == "What to search for"


class PlainArgs(BaseModel):
    query: str
    limit: int = 10


class PlainTool(SearchTool):
    name: ClassVar[str] = "plain"
    Args: ClassVar[type[BaseModel]] = PlainArgs


def test_schema_strips_pydantic_title_keys_everywhere() -> None:
    """Pydantic adds a 'title' to the model and to every field. None of them may reach the model."""
    schema = PlainTool().schema()

    assert '"title"' not in json.dumps(schema)
    assert _has_key(schema, "properties")


def test_schema_keeps_an_argument_that_is_named_title() -> None:
    properties = SearchTool().schema()["function"]["parameters"]["properties"]

    assert "title" in properties
    assert properties["title"]["description"] == "An argument that is named 'title'"


def test_registry_returns_tool_by_name_and_none_for_unknown() -> None:
    registry = ToolRegistry([SearchTool()])

    assert isinstance(registry.get("search"), SearchTool)
    assert registry.get("no_such_tool") is None
    assert registry.names() == ["search"]
    assert [s["function"]["name"] for s in registry.schemas()] == ["search"]


def test_registry_rejects_duplicate_names() -> None:
    with pytest.raises(ValueError, match="duplicate tool name"):
        ToolRegistry([SearchTool(), SearchTool()])


def test_truncate_leaves_short_text_unchanged() -> None:
    assert truncate("hello", 100) == "hello"
    assert truncate("x" * 50, 50) == "x" * 50


def test_truncate_keeps_head_and_tail_with_marker() -> None:
    text = "H" * 500 + "M" * 500 + "T" * 500  # 1,500 characters, budget 1,000

    result = truncate(text, 1000)

    # Keep the first 400 characters (40%) and the last 600 (60%). The 500 omitted characters are
    # 100 H's and 400 M's, so the expected output can be spelled out exactly.
    expected = "H" * 400 + "\n[... 500 characters omitted ...]\n" + "M" * 100 + "T" * 500
    assert result == expected


def test_truncate_never_exceeds_limit_plus_marker() -> None:
    text = "abcdefghij" * 10_000

    result = truncate(text, 4000)

    marker_len = len(f"\n[... {len(text) - 4000:,} characters omitted ...]\n")
    assert len(result) <= 4000 + marker_len
    assert len(result) == 4000 + marker_len
