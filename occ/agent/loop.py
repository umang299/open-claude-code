"""The agent loop: history, one turn at a time, tool execution, and the stop rules.

A turn is everything after one user message. The loop asks the model, runs the tools it asks for,
appends the results, and repeats until the model answers without a tool call, or until a limit
stops it. The history is only ever appended to, so the server's prompt cache stays valid.

The agent never prints. It reports through `emit` (see events.py). Every tool call, including a
denied one, is written to the audit log when one is given.

The history invariants this module keeps (checked by `check_history` in every agent test) and the
reasons for them are in occ/agent/README.md and docs/ARCHITECTURE.md section 4. Animated:
docs/animations/agent-loop.html.

Attributes:
    INTERRUPTED_TEXT: The tool answer for a call that was running when Ctrl+C came.
    NOT_RUN_TEXT: The tool answer for a call that never ran because the turn stopped.
    DENIED_TEXT: The tool answer for a call the user denied.
    NO_TERMINAL_NOTICE: Shown when a call needs permission but there is no terminal to ask.
    REPEAT_LIMIT: The same calls this many steps in a row stop the turn.
    DENIAL_REASONS: Permission reasons that count as a denial, not a failure.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from occ.agent.events import (
    Event,
    Notice,
    ReasoningDelta,
    StepStarted,
    StopReason,
    TextDelta,
    ToolCallFinished,
    ToolCallStarted,
    TurnFinished,
)
from occ.agent.prompts import build_system_prompt
from occ.audit import AuditLog
from occ.config import OccConfig
from occ.llm.client import ChatModel, LLMError
from occ.llm.types import AssistantTurn, ToolCall, Usage
from occ.permissions import PermissionManager
from occ.skills.registry import SkillRegistry
from occ.tools.base import ToolContext, ToolResult
from occ.tools.registry import ToolRegistry
from occ.tools.skill import SkillTool

log = logging.getLogger(__name__)

INTERRUPTED_TEXT: str = "ERROR: interrupted by the user"
NOT_RUN_TEXT: str = "ERROR: not run (turn stopped)"
DENIED_TEXT: str = (
    "ERROR: the user denied this action. Do not retry it; ask the user or continue another way."
)
NO_TERMINAL_NOTICE: str = (
    "a tool needs the user's permission, but there is no terminal to ask. "
    "Start occ in a terminal, or use --yolo to allow tool calls without asking."
)
REPEAT_LIMIT: int = 3  # the same call this many steps in a row stops the turn
DENIAL_REASONS: frozenset[str] = frozenset({"denied_by_user", "no_terminal"})


@dataclass
class TurnOutcome:
    """What a turn ended with.

    Attributes:
        final_text: The model's last visible text.
        stop_reason: Why the turn ended.
    """

    final_text: str
    stop_reason: StopReason


@dataclass
class _Executed:
    """One call's result, plus what the audit log and the failure guard need to know.

    Attributes:
        result: The tool result sent to the model.
        reason: The permission decision, or None if the call never reached the check.
    """

    result: ToolResult
    reason: str | None  # the permission decision, or None if the call never reached the check

    @property
    def denied(self) -> bool:
        """Whether the user (or the lack of a terminal) refused the call.

        Denials do not count towards the consecutive-failure limit: the model was told not to
        retry them.

        Returns:
            True for a denial.
        """
        return self.reason in DENIAL_REASONS


class Agent:
    """Holds the conversation and runs turns against a model.

    Dependencies are passed in, so tests can use a fake model and a fake permission prompt.

    Attributes:
        history: The conversation in OpenAI message format; append-only, `history[0]` is the
            system message.
        thinking: Whether the model thinks; `/think` toggles it.
    """

    def __init__(
        self,
        llm: ChatModel,
        registry: ToolRegistry,
        permissions: PermissionManager,
        cfg: OccConfig,
        emit: Callable[[Event], None],
        cwd: Path,
        *,
        system_prompt: str | None = None,
        project_root: Path | None = None,
        audit: AuditLog | None = None,
        skills: SkillRegistry | None = None,
    ) -> None:
        """Wire the agent together and build the system prompt (once per session).

        Args:
            llm: The model (an `LLMClient`, or `FakeLLM` in tests).
            registry: The tools the model may call.
            permissions: Decides whether each call may run.
            cfg: The configuration.
            emit: Receives every event; the UI shows them.
            cwd: The starting working directory.
            system_prompt: Overrides the default prompt. Only the T10 experiment uses it.
            project_root: The project root for the file tools; defaults to `cwd`.
            audit: Where each tool call is logged; None to skip logging.
            skills: The session's skills. When there is at least one, the `skill` tool is added
                to `registry` and the skills index to the system prompt; none (the default)
                adds neither.
        """
        self._llm = llm
        self._base_registry = registry
        self._registry = registry
        self._permissions = permissions
        self._cfg = cfg
        self._emit = emit
        self._audit = audit
        self._start_cwd = cwd
        self._ctx = ToolContext(cwd=cwd, config=cfg, project_root=project_root or cwd)
        self._custom_prompt = system_prompt
        self._skills = skills if skills is not None else SkillRegistry([])
        self._pending_skills: SkillRegistry | None = None
        self._system_prompt = ""
        self._apply_skills()
        self._consecutive_failures = 0
        self.history: list[dict[str, Any]] = [self._system_message()]
        self.thinking: bool = cfg.agent.thinking

    @property
    def permissions(self) -> PermissionManager:
        """The permission manager, for `/permissions`. Decisions stay in the loop."""
        return self._permissions

    @property
    def skills(self) -> SkillRegistry:
        """The skills of the current conversation (what the index and the skill tool offer)."""
        return self._skills

    @property
    def pending_skills(self) -> SkillRegistry | None:
        """Skills reloaded by `/skills reload` that take effect at the next `/clear`, or None."""
        return self._pending_skills

    @property
    def skill_output_limit(self) -> int:
        """How many characters of a skill's body the model sees (the skill tool's limit)."""
        agent = self._cfg.agent
        return agent.tool_output_limits.get("skill", agent.tool_output_max_chars)

    def replace_skills_at_next_clear(self, skills: SkillRegistry) -> None:
        """Queue new skills for the next `/clear`. The current conversation is not changed.

        The skills index is part of the system prompt (`history[0]`) and the skill tool is
        part of every request, so changing either mid-conversation would break the append-only
        rule and the prompt cache.

        Args:
            skills: The reloaded skills.
        """
        self._pending_skills = skills

    def reset(self) -> None:
        """Forget the conversation (`/clear`): only the system message remains.

        If skills were reloaded, they take effect now: the tools and the system prompt are
        rebuilt from them.
        """
        if self._pending_skills is not None:
            self._skills = self._pending_skills
            self._pending_skills = None
            self._apply_skills()
        self.history = [self._system_message()]

    def _apply_skills(self) -> None:
        """Build the tools and the system prompt for the current skills.

        With skills, the `skill` tool is added after the base tools and the index goes into the
        prompt. Called at start-up and by `reset()` only, never mid-conversation.
        """
        if len(self._skills):
            self._registry = ToolRegistry([*self._base_registry.tools(), SkillTool(self._skills)])
        else:
            self._registry = self._base_registry
        index = self._skills.index_text(
            self._cfg.skills.index_max_skills, self._cfg.skills.index_max_desc_chars
        )
        self._system_prompt = self._custom_prompt or build_system_prompt(
            self._start_cwd, date.today(), self._registry.names(), skills_index=index
        )

    def run_turn(self, user_text: str) -> TurnOutcome:
        """Answer one user message, running tools as needed.

        Loops: ask the model, run its tool calls, append the results, until it answers without
        tools or a stop rule fires (step limit, repeated call, too many failures).

        Args:
            user_text: The user's message.

        Returns:
            The final text and the stop reason. Model and tool trouble, and Ctrl+C, end the turn
            with a stop reason instead of raising.
        """
        self.history.append({"role": "user", "content": user_text})
        usage: Usage | None = None
        last_text = ""
        previous: tuple[tuple[str, str], ...] | None = None
        repeats = 0
        self._consecutive_failures = 0
        try:
            for step in range(1, self._cfg.agent.max_steps + 1):
                self._emit(StepStarted(step))
                turn = self._llm.stream_chat(
                    self.history,
                    self._registry.schemas(),
                    thinking=self.thinking,
                    on_text=lambda text: self._emit(TextDelta(text)),
                    on_reasoning=lambda text: self._emit(ReasoningDelta(text)),
                )
                usage = turn.usage or usage
                last_text = turn.content
                if not turn.tool_calls:
                    self.history.append({"role": "assistant", "content": turn.content})
                    return self._finish(turn.content, "answered", usage)

                self.history.append(_assistant_message(turn))
                signature = tuple((c.name, c.raw_arguments) for c in turn.tool_calls)
                repeats = repeats + 1 if signature == previous else 1
                previous = signature

                if self._run_calls(turn.tool_calls):
                    limit = self._cfg.agent.max_consecutive_failures
                    self._emit(
                        Notice(
                            f"Stopped after {limit} failed tool calls in a row. "
                            "Try rephrasing, or give more specific instructions.",
                            "warning",
                        )
                    )
                    return self._finish(last_text, "too_many_failures", usage)

                if repeats >= REPEAT_LIMIT:
                    self._emit(Notice("stopped: the model repeated the same tool call", "warning"))
                    return self._finish(last_text, "repeated_call", usage)

            self._emit(Notice(f"stopped after {self._cfg.agent.max_steps} steps", "warning"))
            return self._finish(last_text, "step_limit", usage)
        except LLMError as exc:
            self._close_pending(NOT_RUN_TEXT, NOT_RUN_TEXT)
            self._emit(Notice(str(exc), "error"))
            return self._finish("", "error", usage)
        except KeyboardInterrupt:
            self._close_pending(INTERRUPTED_TEXT, NOT_RUN_TEXT)
            self._emit(Notice("interrupted by the user", "warning"))
            return self._finish(last_text, "interrupted", usage)

    def _finish(self, text: str, reason: StopReason, usage: Usage | None) -> TurnOutcome:
        """End the turn: emit `TurnFinished` and build the outcome.

        Args:
            text: The final text.
            reason: Why the turn ended.
            usage: Token counts of the last request, if any.

        Returns:
            The turn's outcome.
        """
        self._emit(TurnFinished(text, reason, usage))
        return TurnOutcome(final_text=text, stop_reason=reason)

    def _system_message(self) -> dict[str, Any]:
        """Build the system message.

        Returns:
            `{"role": "system", "content": <the session's prompt>}`.
        """
        return {"role": "system", "content": self._system_prompt}

    def _run_calls(self, calls: list[ToolCall]) -> bool:
        """Run the calls in order, appending one tool message per call.

        When the failure guard stops the turn, the calls after the stopping one get a NOT_RUN
        answer, so the history stays valid. If the user interrupts, the interrupted call and the
        ones after it are answered later by `_close_pending`.

        Args:
            calls: The tool calls of one model reply.

        Returns:
            True when the failure guard stopped the turn.

        Raises:
            KeyboardInterrupt: Ctrl+C during a call (after it is logged and reported).
        """
        limit = self._cfg.agent.max_consecutive_failures
        for position, call in enumerate(calls):
            started = time.monotonic()
            try:
                done = self._execute(call)
            except KeyboardInterrupt:
                self._record(call, None, True, None, started)
                self._emit(ToolCallFinished(call.id, call.name, INTERRUPTED_TEXT, True))
                raise
            result = done.result
            self._record(call, done.reason, result.is_error, result.exit_code, started)
            self._emit(ToolCallFinished(call.id, call.name, result.output, result.is_error))
            self.history.append({"role": "tool", "tool_call_id": call.id, "content": result.output})

            if done.denied:
                continue  # the model was told not to retry a denial, so it does not count
            if result.is_error:
                self._consecutive_failures += 1
            else:
                self._consecutive_failures = 0
            if self._consecutive_failures >= limit:
                for rest in calls[position + 1 :]:
                    self.history.append(
                        {"role": "tool", "tool_call_id": rest.id, "content": NOT_RUN_TEXT}
                    )
                return True
        return False

    def _execute(self, call: ToolCall) -> _Executed:
        """Validate, ask for permission, and run one call.

        Args:
            call: The tool call.

        Returns:
            The result and the permission reason. Unknown tools, bad JSON, invalid arguments,
            refusals, denials and tool crashes all become `ERROR:` results.

        Raises:
            KeyboardInterrupt: The only exception that propagates.
        """
        tool = self._registry.get(call.name)
        if tool is None:
            names = ", ".join(self._registry.names())
            error = f'ERROR: unknown tool "{call.name}". Available tools: {names}'
            return _Executed(ToolResult(error, True), None)
        if call.parse_error is not None or call.arguments is None:
            error = f"ERROR: arguments were not valid JSON: {call.parse_error}"
            return _Executed(ToolResult(error, True), None)
        try:
            args = tool.Args.model_validate(call.arguments)
        except ValidationError as exc:
            return _Executed(
                ToolResult(f"ERROR: invalid arguments: {_short_validation(exc)}", True), None
            )

        problem = tool.validate(args, self._ctx)
        if problem is not None:
            # Refused before the user is asked: a call that cannot succeed is not shown to them.
            return _Executed(ToolResult(f"ERROR: {problem}", True), None)

        self._emit(ToolCallStarted(call.id, call.name, tool.describe_call(args)))
        decision = self._permissions.check(tool, args, self._ctx)
        if not decision.allowed:
            if decision.reason == "no_terminal":
                self._emit(Notice(NO_TERMINAL_NOTICE, "warning"))
            return _Executed(ToolResult(DENIED_TEXT, True), decision.reason)

        try:
            result = tool.run(args, self._ctx)
        except KeyboardInterrupt:
            raise
        except Exception as exc:  # noqa: BLE001 - tool boundary: any failure becomes an ERROR result
            log.exception("tool %s raised an unexpected exception", call.name)
            result = ToolResult(f"ERROR: tool failed: {exc}", True)
        return _Executed(result, decision.reason)

    def _record(
        self,
        call: ToolCall,
        reason: str | None,
        is_error: bool,
        exit_code: int | None,
        started: float,
    ) -> None:
        """Write this call to the audit log. A missing audit log is simply skipped.

        Args:
            call: The tool call.
            reason: The permission reason, or None if the call never reached the check.
            is_error: Whether the call failed.
            exit_code: The command's exit code (run_command only).
            started: `time.monotonic()` when the call started.
        """
        if self._audit is None:
            return
        self._audit.record(
            cwd=self._ctx.cwd,
            tool=call.name,
            args=call.arguments,
            decision=reason,
            is_error=is_error,
            exit_code=exit_code,
            duration_ms=(time.monotonic() - started) * 1000,
        )

    def _close_pending(self, first_text: str, rest_text: str) -> None:
        """Answer the tool calls of this turn that have no tool message yet.

        This keeps the invariant that every tool call gets exactly one answer, even after Ctrl+C
        or a server error.

        Args:
            first_text: The answer for the first unanswered call (the one that was running).
            rest_text: The answer for the others.
        """
        pending = self._pending_call_ids()
        for position, call_id in enumerate(pending):
            text = first_text if position == 0 else rest_text
            self.history.append({"role": "tool", "tool_call_id": call_id, "content": text})

    def _pending_call_ids(self) -> list[str]:
        """Find the current turn's tool calls that have no answer yet.

        Returns:
            Their ids, in order.
        """
        for index in range(len(self.history) - 1, -1, -1):
            message = self.history[index]
            if message["role"] == "user":
                return []  # reached the start of this turn with nothing pending
            if message["role"] == "assistant" and message.get("tool_calls"):
                answered = {
                    m["tool_call_id"] for m in self.history[index + 1 :] if m["role"] == "tool"
                }
                return [c["id"] for c in message["tool_calls"] if c["id"] not in answered]
        return []


def _assistant_message(turn: AssistantTurn) -> dict[str, Any]:
    """Build the assistant message that carries tool calls, in OpenAI format.

    The reasoning is kept: the chat template puts it back into the prompt for tool-call turns.

    Args:
        turn: The model's reply.

    Returns:
        The message, with `reasoning_content` and the tool calls.
    """
    return {
        "role": "assistant",
        "content": turn.content,
        "reasoning_content": turn.reasoning,
        "tool_calls": [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.raw_arguments},
            }
            for call in turn.tool_calls
        ],
    }


def _short_validation(exc: ValidationError) -> str:
    """Describe argument validation errors briefly, for the model.

    Args:
        exc: The pydantic error.

    Returns:
        'field: reason' for each problem, joined with '; '.
    """
    parts = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"]) or "(arguments)"
        parts.append(f"{location}: {error['msg']}")
    return "; ".join(parts)


def check_history(history: list[dict[str, Any]]) -> None:
    """Assert the history invariants from plan section 6.4.

    1. history[0] is the only system message.
    2. Each assistant message with tool_calls is followed by exactly one tool message per call,
       in order, with matching tool_call_id.
    3. (Append-only is checked by the tests, which keep a copy.)
    4. Assistant messages with tool calls have reasoning_content; final answers do not.
    5. Tool calls use the OpenAI shape with a JSON string for arguments.

    Args:
        history: The agent's history.

    Raises:
        AssertionError: An invariant is broken; the message says where.
    """
    assert history, "history is empty"
    assert history[0]["role"] == "system", "history[0] must be the system message"
    for index, message in enumerate(history[1:], start=1):
        assert message["role"] != "system", f"extra system message at {index}"

    index = 1
    while index < len(history):
        message = history[index]
        if message["role"] == "assistant" and message.get("tool_calls"):
            calls = message["tool_calls"]
            assert "reasoning_content" in message, f"tool-call message {index} lost its reasoning"
            for offset, call in enumerate(calls):
                assert call["type"] == "function", f"call {call.get('id')} is not a function"
                assert isinstance(call["function"]["arguments"], str), "arguments must be a string"
                position = index + 1 + offset
                assert position < len(history), f"tool call {call['id']} has no answer"
                answer = history[position]
                assert answer["role"] == "tool", f"message {position} should answer {call['id']}"
                assert answer["tool_call_id"] == call["id"], f"answer order broken at {position}"
            index += 1 + len(calls)
            continue
        if message["role"] == "assistant":
            assert "reasoning_content" not in message, f"final answer {index} stores reasoning"
        assert message["role"] != "tool", f"orphan tool message at {index}"
        index += 1
