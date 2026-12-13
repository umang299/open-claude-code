"""The tool-call audit log: one JSON line per tool call, in ~/.occ/logs/tools.jsonl.

What is written: when the call happened, the session id, the working directory, the tool, its
arguments, the permission decision, whether it failed, the exit code (run_command only) and the
duration. What is never written: file contents. For write_file and edit_file, the text arguments
are replaced by their length and a SHA-256 prefix. Other long strings are cut at 1,000 characters.

A logging failure is logged to occ.log and never stops the agent.

Attributes:
    ARG_TEXT_LIMIT: Longer string arguments are cut to this many characters.
    HASH_PREFIX_LEN: Hex characters of the SHA-256 kept for a hidden argument.
    CONTENT_ARGS: Per tool, the arguments that hold file contents (logged as length and hash).
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

ARG_TEXT_LIMIT: int = 1000
HASH_PREFIX_LEN: int = 16
# Arguments that hold file contents. They are logged as a length and a hash, never as text.
CONTENT_ARGS: dict[str, frozenset[str]] = {
    "write_file": frozenset({"content"}),
    "edit_file": frozenset({"old_string", "new_string"}),
}


def new_session_id() -> str:
    """Make an id for one run of occ, so lines from one session can be grouped.

    Returns:
        16 random hex characters.
    """
    return secrets.token_hex(8)


def summarize_args(tool: str, args: dict[str, Any] | None) -> dict[str, Any]:
    """Make a tool call's arguments safe and short enough to store.

    Args:
        tool: The tool name (selects which arguments hold file contents).
        args: The decoded arguments, or None if they did not parse.

    Returns:
        A copy in which file contents are `{"chars": n, "sha256": "<prefix>"}` and other long
        strings are cut at `ARG_TEXT_LIMIT`.
    """
    if not args:
        return {}
    hidden = CONTENT_ARGS.get(tool, frozenset())
    summary: dict[str, Any] = {}
    for key, value in args.items():
        if key in hidden and isinstance(value, str):
            digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
            summary[key] = {"chars": len(value), "sha256": digest[:HASH_PREFIX_LEN]}
        elif isinstance(value, str) and len(value) > ARG_TEXT_LIMIT:
            summary[key] = value[:ARG_TEXT_LIMIT] + f"...[{len(value) - ARG_TEXT_LIMIT} more]"
        else:
            summary[key] = value
    return summary


class AuditLog:
    """Appends one JSON object per line to the log file. Never raises."""

    def __init__(self, path: Path, session_id: str) -> None:
        """Set up the log. Nothing is written until the first call.

        Args:
            path: The JSONL file (created, with mode 0600, on first write).
            session_id: Groups this run's lines.
        """
        self._path = path
        self._session_id = session_id

    @property
    def path(self) -> Path:
        """The JSONL file this log appends to."""
        return self._path

    def record(
        self,
        *,
        cwd: Path,
        tool: str,
        args: dict[str, Any] | None,
        decision: str | None,
        is_error: bool,
        exit_code: int | None,
        duration_ms: float,
    ) -> None:
        """Write one line for one tool call. A write failure is logged, never raised.

        Args:
            cwd: The working directory when the call ran.
            tool: The tool name.
            args: The decoded arguments (summarised by `summarize_args`).
            decision: The PermissionDecision reason, or None if the call never reached the
                permission check (unknown tool, bad arguments, refused before the prompt).
            is_error: Whether the call failed.
            exit_code: The command's exit code (run_command only).
            duration_ms: How long the call took.
        """
        line = {
            "ts": datetime.now().astimezone().isoformat(timespec="seconds"),
            "session_id": self._session_id,
            "cwd": str(cwd),
            "tool": tool,
            "args": summarize_args(tool, args),
            "decision": decision,
            "is_error": is_error,
            "exit_code": exit_code,
            "duration_ms": round(duration_ms, 1),
        }
        try:
            text = json.dumps(line, ensure_ascii=False) + "\n"
            self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            # 0600: the log lists every command and path the model used.
            descriptor = os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(descriptor, "a", encoding="utf-8") as handle:
                handle.write(text)
        except (OSError, TypeError, ValueError) as exc:
            log.error("cannot write the tool audit log %s: %s", self._path, exc)
