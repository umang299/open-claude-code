"""Events the agent emits while a turn runs (plan section 6.4).

The agent never prints. It reports what happens with these frozen dataclasses, and the UI
(`occ/ui/render.py`) decides how to show them. Headless mode and the REPL share the same loop.

Attributes:
    StopReason: Why a turn ended: "answered", "step_limit", "repeated_call", "interrupted",
        "error" or "too_many_failures".
    Event: Any of the event types below.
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
    """A piece of the visible answer, as it arrives.

    Attributes:
        text: The new piece.
    """

    text: str


@dataclass(frozen=True)
class ReasoningDelta:
    """A piece of the model's thinking, as it arrives.

    Attributes:
        text: The new piece.
    """

    text: str


@dataclass(frozen=True)
class StepStarted:
    """One request to the model is about to be sent.

    Attributes:
        step: The step number, from 1.
    """

    step: int


@dataclass(frozen=True)
class ToolCallStarted:
    """A tool call was validated and is about to ask for permission and run.

    Attributes:
        call_id: The tool call id.
        name: The tool name.
        summary: The one-line description (`Tool.describe_call`).
    """

    call_id: str
    name: str
    summary: str


@dataclass(frozen=True)
class ToolCallFinished:
    """A tool call ended, whether it ran, was denied, or failed.

    Attributes:
        call_id: The tool call id.
        name: The tool name.
        output: The text sent back to the model.
        is_error: True if the call failed or was refused.
    """

    call_id: str
    name: str
    output: str
    is_error: bool


@dataclass(frozen=True)
class Notice:
    """A message for the user that is not part of the answer.

    Attributes:
        message: The text.
        level: "info", "warning" or "error".
    """

    message: str
    level: Literal["info", "warning", "error"]


@dataclass(frozen=True)
class TurnFinished:
    """The turn is over.

    Attributes:
        final_text: The model's last visible text.
        stop_reason: Why the turn ended.
        usage: Token counts of the last request, if reported.
    """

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
