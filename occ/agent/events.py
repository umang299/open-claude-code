"""Events the agent emits while a turn runs (plan section 6.4).

The agent never prints. It reports what happens with these frozen dataclasses, and the UI
(`occ/ui/render.py`) decides how to show them. Headless mode and the REPL share the same loop.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from occ.llm.types import Usage

StopReason = Literal[
    "answered", "step_limit", "repeated_call", "interrupted", "error", "too_many_failures"
]


@dataclass(frozen=True)
class TextDelta:
    """A piece of the visible answer, as it arrives."""

    text: str


@dataclass(frozen=True)
class ReasoningDelta:
    """A piece of the model's thinking, as it arrives."""

    text: str


@dataclass(frozen=True)
class StepStarted:
    """One request to the model is about to be sent. Steps are numbered from 1."""

    step: int


@dataclass(frozen=True)
class ToolCallStarted:
    """A tool call was validated and is about to ask for permission and run."""

    call_id: str
    name: str
    summary: str


@dataclass(frozen=True)
class ToolCallFinished:
    """A tool call ended, whether it ran, was denied, or failed."""

    call_id: str
    name: str
    output: str
    is_error: bool


@dataclass(frozen=True)
class Notice:
    """A message for the user that is not part of the answer."""

    message: str
    level: Literal["info", "warning", "error"]


@dataclass(frozen=True)
class TurnFinished:
    """The turn is over. `stop_reason` says why."""

    final_text: str
    stop_reason: StopReason
    usage: Usage | None


Event = (
    TextDelta
    | ReasoningDelta
    | StepStarted
    | ToolCallStarted
    | ToolCallFinished
    | Notice
    | TurnFinished
)
