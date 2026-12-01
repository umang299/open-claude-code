"""Shared pytest setup: the live-test skip, a scripted FakeLLM, and agent fixtures.

Overview of every fixture, with an example agent test: tests/README.md.

Tests marked `live` need a running llama-server, so they are skipped unless OCC_LIVE=1 is set.
Tests marked `slow` start real shell processes; they are skipped unless OCC_SLOW=1 is set.
The FakeLLM stands in for LLMClient, so agent tests never need the GPU.
"""

from __future__ import annotations

import copy
import json
import os
from collections.abc import Callable
from pathlib import Path
from typing import Any, ClassVar

import pytest
from pydantic import BaseModel

from occ.agent.events import Event
from occ.agent.loop import Agent
from occ.config import AgentConfig, OccConfig
from occ.llm.types import AssistantTurn, ToolCall
from occ.permissions import Choice, PermissionManager, PermissionRequest
from occ.tools.base import Tool, ToolContext, ToolResult
from occ.tools.registry import ToolRegistry


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip live tests unless OCC_LIVE=1, and slow tests unless OCC_SLOW=1."""
    gates = {
        "live": ("OCC_LIVE", "live test: start llama-server and set OCC_LIVE=1"),
        "slow": ("OCC_SLOW", "slow test (starts real processes): set OCC_SLOW=1"),
    }
    for marker, (variable, reason) in gates.items():
        if os.environ.get(variable) == "1":
            continue
        skip = pytest.mark.skip(reason=reason)
        for item in items:
            if item.get_closest_marker(marker) is not None:
                item.add_marker(skip)


class FakeLLM:
    """A scripted ChatModel.

    Each scripted item is an AssistantTurn, or an exception instance to raise instead. Every
    request is recorded with a deep copy of its messages, so tests can check what the model saw.
    """

    def __init__(self) -> None:
        self._script: list[AssistantTurn | BaseException] = []
        self.requests: list[dict[str, Any]] = []

    def script(self, *items: AssistantTurn | BaseException) -> None:
        """Queue replies, one per request, in order. An exception instance is raised instead."""
        self._script.extend(items)

    def stream_chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        thinking: bool,
        on_text: Callable[[str], None],
        on_reasoning: Callable[[str], None],
    ) -> AssistantTurn:
        """Record the request, then return (or raise) the next scripted item, calling
        `on_reasoning` and `on_text` like the real client would."""
        self.requests.append(
            {"messages": copy.deepcopy(messages), "tools": tools, "thinking": thinking}
        )
        if not self._script:
            raise AssertionError("FakeLLM has no scripted turn left for this request")
        item = self._script.pop(0)
        if isinstance(item, BaseException):
            raise item
        if item.reasoning:
            on_reasoning(item.reasoning)
        if item.content:
            on_text(item.content)
        return item


def turn(
    content: str = "",
    reasoning: str = "",
    tool_calls: list[ToolCall] | None = None,
    finish_reason: str | None = None,
) -> AssistantTurn:
    """Build one scripted model reply."""
    return AssistantTurn(
        content=content,
        reasoning=reasoning,
        tool_calls=tool_calls or [],
        finish_reason=finish_reason or ("tool_calls" if tool_calls else "stop"),
        usage=None,
    )


_call_counter = 0


def call(
    name: str,
    arguments: dict[str, Any] | None = None,
    *,
    raw: str | None = None,
    id: str | None = None,  # noqa: A002 - matches the OpenAI field name
) -> ToolCall:
    """Build one tool call. Pass `raw` to send arguments that are not valid JSON."""
    global _call_counter
    _call_counter += 1
    call_id = id or f"call_{_call_counter:04d}"
    if raw is not None:
        try:
            decoded: Any = json.loads(raw)
            return ToolCall(call_id, name, raw, decoded, None)
        except json.JSONDecodeError as exc:
            return ToolCall(call_id, name, raw, None, str(exc))
    text = json.dumps(arguments or {})
    return ToolCall(call_id, name, text, arguments or {}, None)


# Args models get comments, not docstrings (pydantic would put a docstring in the schema).
class EchoArgs(BaseModel):
    text: str


class EchoTool(Tool):
    """Returns its argument. Needs no permission."""

    name: ClassVar[str] = "echo"
    description: ClassVar[str] = "Echo the text back."
    Args: ClassVar[type[BaseModel]] = EchoArgs

    def needs_permission(self, args: BaseModel, ctx: ToolContext) -> bool:
        return False

    def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        assert isinstance(args, EchoArgs)
        return ToolResult(output=f"echoed: {args.text}")


class GatedTool(EchoTool):
    """Like EchoTool, but it needs permission."""

    name: ClassVar[str] = "gated"

    def needs_permission(self, args: BaseModel, ctx: ToolContext) -> bool:
        return True


class InterruptTool(EchoTool):
    """Simulates the user pressing Ctrl+C while this tool runs."""

    name: ClassVar[str] = "interrupt"

    def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        raise KeyboardInterrupt


class CrashingTool(EchoTool):
    """Raises an unexpected exception, to check that the loop turns it into an ERROR result."""

    name: ClassVar[str] = "crash"

    def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult:
        raise RuntimeError("disk on fire")


@pytest.fixture
def fake_llm() -> FakeLLM:
    """A fresh FakeLLM with an empty script; `make_agent` uses the same instance."""
    return FakeLLM()


@pytest.fixture
def events() -> list[Event]:
    """Every event the agent emits, in order."""
    return []


@pytest.fixture
def make_agent(fake_llm: FakeLLM, events: list[Event], tmp_path: Path) -> Callable[..., Agent]:
    """Factory for an Agent wired to the FakeLLM, the event list and a temporary cwd."""

    def factory(
        tools: list[Tool] | None = None,
        *,
        yolo: bool = True,
        ask: Callable[[PermissionRequest], Choice] | None = None,
        max_steps: int = 25,
        thinking: bool = True,
    ) -> Agent:
        """Build the agent. `yolo` defaults to True: pass yolo=False and `ask` to test prompts."""
        cfg = OccConfig(agent=AgentConfig(max_steps=max_steps, thinking=thinking))
        registry = ToolRegistry(tools if tools is not None else [EchoTool()])
        permissions = PermissionManager(ask=ask, yolo=yolo)
        return Agent(fake_llm, registry, permissions, cfg, emit=events.append, cwd=tmp_path)

    return factory
