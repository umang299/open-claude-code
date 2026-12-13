"""Permission checks: whether a tool call may run, and why.

Rules, checked in this order:
  1. a call the tool says needs no permission is allowed;
  2. yolo mode allows everything;
  3. a risky-looking call (a risky pattern, or a tool warning) always asks, even when its key is
     allowed, so a warning is never skipped silently;
  4. a call whose key was allowed for this session (SESSION) or saved in this project (PROJECT),
     and whose tool offers that scope, is allowed;
  5. with no interactive terminal (ask is None) the call is denied ('no_terminal');
  6. otherwise `ask` decides. ONCE allows this call; SESSION and PROJECT allow the key (only if
     the tool offers that scope); DENY refuses.

The decision is returned as a value, not stored on the manager, so it cannot go out of sync.

Why each rule exists, and the per-tool keys and scopes: docs/SECURITY.md. Animated:
docs/animations/permissions.html.

Attributes:
    DecisionReason: Why a call was allowed or refused.
    PERMISSIONS_VERSION: The format version of `.occ/permissions.json`.
    SAVEABLE_PREFIXES: Only keys with these prefixes may be saved to the project.
    RISKY_PATTERNS: Regexes (case-insensitive) that force a prompt with a warning.
    LOCAL_ADDRESS_PATTERNS: Regexes for loopback, link-local and private addresses.
    LOCAL_ADDRESS_WARNING: The warning text for a local or private address.
"""

from __future__ import annotations

import json
import logging
import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from occ.tools.base import Scope, Tool, ToolContext

log = logging.getLogger(__name__)

DecisionReason = Literal[
    "no_permission_needed",
    "yolo",
    "session",
    "project",
    "once",
    "denied_by_user",
    "no_terminal",
    "compound_all_allowed",
]

PERMISSIONS_VERSION: int = 1
# Only these key prefixes may be saved to .occ/permissions.json. Anything else is ignored.
SAVEABLE_PREFIXES: tuple[str, ...] = ("run_command:", "web_fetch:")

# Patterns that look risky. Each is matched case-insensitively against the call's summary. Keep
# the list here, so it is easy to extend. A match adds a warning and forces a prompt.
# A command word at the start of the line or after a separator (;, &, |, (, `, $( or a newline).
_AT_COMMAND = r"(?:^|[;&|(`\n]|\$\()\s*"
RISKY_PATTERNS: tuple[str, ...] = (
    # Deleting a tree, or wiping files and disks.
    r"\brm\s+(?:-[^\s]*\s+)*-[a-z]*r",  # rm -r, -rf, -fr, rm -v -r
    r"\brm\b[^|;&]*--recursive\b",
    r"\brm\b[^|;&]*--no-preserve-root\b",
    r"\bfind\b[^|;&]*\s-delete\b",
    r"\bmkfs(?:\.\w+)?\b",
    r"\bdd\s+[^|;&]*\bof=",
    r"\bshred\b",
    r"\btruncate\s+[^|;&]*-s\s*0\b",
    r">\s*/dev/(?:sd|nvme|hd|vd|xvd)",
    r"\bgit\s+clean\s+-[a-z]*f",
    r"\bgit\s+reset\s+--hard\b",
    r"\bgit\s+push\b[^|;&]*(?:--force\b|-f\b)",
    # Gaining privileges.
    _AT_COMMAND + r"(?:sudo|doas|pkexec|su)\b",
    # Permission and ownership changes on a whole tree, or world-writable files.
    r"\bch(?:mod|own|grp)\s+[^|;&]*-[a-z]*R",
    r"\bchmod\s+[^|;&]*\b(?:0?777|a\+w|o\+w)\b",
    # Stopping the machine or its services.
    _AT_COMMAND + r"(?:shutdown|reboot|poweroff|halt)\b",
    r"\bsystemctl\s+(?:stop|disable|mask|kill|poweroff|reboot|halt)\b",
    r"\bkill(?:all)?\s+[^|;&]*-(?:9|KILL)\b[^|;&]*\s(?:-1|1)\b",
    r"\bcrontab\s+-r\b",
    # Running code downloaded from the network.
    r"\b(?:curl|wget)\b[^;&]*\|\s*(?:sudo\s+)?(?:ba|z|da|k)?sh\b",
    r"\b(?:curl|wget)\b[^;&]*\|\s*(?:sudo\s+)?python[\d.]*\b",
    # Reading another process's environment (where secrets such as the API key live).
    r"/proc/[^\s/]+/environ",
    r"--api-key\b",
    # Any mention of an occ folder (the project's, or ~/.occ with the API key and the logs):
    # the model must never change its own permissions or read the key unseen.
    r"\.occ/",
)
_RISKY_RE: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pattern, re.IGNORECASE) for pattern in RISKY_PATTERNS
)


class Choice(Enum):
    """The user's answer to a permission prompt.

    Attributes:
        ONCE: Allow this call only.
        SESSION: Allow the key for the rest of this session.
        PROJECT: Save the key in `.occ/permissions.json`.
        DENY: Refuse the call.
    """

    ONCE = "once"
    SESSION = "session"
    PROJECT = "project"
    DENY = "deny"


@dataclass
class PermissionRequest:
    """What the permission prompt shows.

    Attributes:
        tool_name: The tool being called.
        summary: The one-line description (`Tool.describe_call`).
        key: What an 'always' answer remembers (`Tool.permission_key`).
        warning: A red warning for risky-looking calls, or None.
        scopes: The 'always' options the prompt may offer.
        preview: A diff or the first lines of a new file, or None.
        note: Extra information, e.g. which commands of a compound line are not allowed yet.
    """

    tool_name: str
    summary: str  # Tool.describe_call(...)
    key: str  # Tool.permission_key(...), e.g. "run_command:git"
    warning: str | None  # set for risky-looking calls
    scopes: frozenset[Scope]  # the UI offers only these 'always' choices
    preview: str | None = None  # a diff or the first lines of a new file
    note: str | None = None  # e.g. which commands of a compound line are not allowed yet


@dataclass(frozen=True)
class PermissionDecision:
    """Whether a call may run, and why.

    Attributes:
        allowed: True if the call may run.
        reason: Why; the agent reads it to choose its message.
    """

    allowed: bool
    reason: DecisionReason


# A mention of a loopback, link-local or private address in a command (close-out C2). The
# model must not reach the model server or the local network through the shell without the user
# seeing a warning. Other spellings (127.1, a decimal IP, a name that resolves locally) are not
# caught; the server's API key is the backstop for the model server.
_OCTET = r"\d{1,3}"
_AFTER = r"(?!\d|\.\d)"
LOCAL_ADDRESS_PATTERNS: tuple[str, ...] = (
    r"\blocalhost\b",
    rf"(?<![\d.])127(?:\.{_OCTET}){{3}}{_AFTER}",
    rf"(?<![\d.])0\.0\.0\.0{_AFTER}",
    r"(?<![\w:])::1(?![\w:])",
    rf"(?<![\d.])169\.254(?:\.{_OCTET}){{2}}{_AFTER}",
    rf"(?<![\d.])10(?:\.{_OCTET}){{3}}{_AFTER}",
    rf"(?<![\d.])192\.168(?:\.{_OCTET}){{2}}{_AFTER}",
    rf"(?<![\d.])172\.(?:1[6-9]|2\d|3[01])(?:\.{_OCTET}){{2}}{_AFTER}",
)
LOCAL_ADDRESS_WARNING: str = "reaches a local or private network address"
_LOCAL_RE: re.Pattern[str] = re.compile("|".join(LOCAL_ADDRESS_PATTERNS), re.IGNORECASE)


def find_warning(text: str) -> str | None:
    """Check text against the risky patterns and the local-address patterns.

    Args:
        text: The text to check (`Tool.risk_text`, e.g. the whole command).

    Returns:
        The warning(s), joined with '; ' (a command that both matches a risky pattern and
        mentions a local address gets both), or None.
    """
    warnings: list[str] = []
    for pattern in _RISKY_RE:
        match = pattern.search(text)
        if match:
            warnings.append(f"matches a risky pattern: {match.group(0)!r}")
            break
    if _LOCAL_RE.search(text):
        warnings.append(LOCAL_ADDRESS_WARNING)
    return "; ".join(warnings) or None


class PermissionStore:
    """The project's saved 'always' keys, in .occ/permissions.json (in the project root).

    The file is separate from config.toml, so writing it never touches the hand-edited config.
    A corrupt file is reported once (`problem`) and then treated as empty; it never crashes occ.

    Attributes:
        problem: Why an existing file could not be used, or None.
    """

    def __init__(self, path: Path) -> None:
        """Set up the store. Nothing is read until `load()`.

        Args:
            path: <project>/.occ/permissions.json; it need not exist yet.
        """
        self._path = path
        self.problem: str | None = None  # set when the file exists but cannot be used

    @property
    def path(self) -> Path:
        """The permissions file."""
        return self._path

    def load(self) -> set[str]:
        """Read the saved keys. A corrupt file sets `problem` and counts as empty.

        Returns:
            The saved keys; an empty set if the file is missing. Keys that cannot be saved are
            ignored (and logged).
        """
        if not self._path.is_file():
            return set()
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("version") != PERMISSIONS_VERSION:
                raise ValueError("unexpected format or version")
            allow = data.get("allow")
            if not isinstance(allow, list) or not all(isinstance(k, str) for k in allow):
                raise ValueError("'allow' must be a list of strings")
        except (OSError, ValueError) as exc:
            self.problem = f"{self._path} could not be read ({exc}); treating it as empty"
            log.warning("permissions file unusable: %s", self.problem)
            return set()
        keys: set[str] = set()
        for key in allow:
            if is_saveable(key):
                keys.add(key)
            else:
                log.warning("ignored a saved permission that cannot be saved: %r", key)
        return keys

    def add(self, key: str) -> None:
        """Save one key. The write is atomic (a 0600 temporary file, then `os.replace`).

        Args:
            key: The permission key.

        Raises:
            ValueError: The key cannot be saved (see `is_saveable`).
            OSError: The file cannot be written; the old file is left whole.
        """
        if not is_saveable(key):
            raise ValueError(f"this kind of permission cannot be saved: {key!r}")
        keys = sorted(self.load() | {key})
        payload = json.dumps({"version": PERMISSIONS_VERSION, "allow": keys}, indent=2)
        self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        temp = self._path.with_name(self._path.name + ".tmp")
        try:
            descriptor = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(payload + "\n")
            os.replace(temp, self._path)
        finally:
            if temp.exists():
                temp.unlink(missing_ok=True)

    def remove_all(self) -> None:
        """Delete the saved keys (the file is removed)."""
        self._path.unlink(missing_ok=True)


def is_saveable(key: str) -> bool:
    """Check whether a key may be saved to the project.

    Args:
        key: The permission key.

    Returns:
        True only for `run_command:<name>` and `web_fetch:<host>`, and never if the key mentions
        `.occ`.
    """
    return key.startswith(SAVEABLE_PREFIXES) and ".occ" not in key.lower()


class PermissionManager:
    """Decides whether a tool call may run, asking the user when needed."""

    def __init__(
        self,
        ask: Callable[[PermissionRequest], Choice] | None,
        yolo: bool,
        store: PermissionStore | None = None,
    ) -> None:
        """Set up the manager and load the project's saved keys.

        Args:
            ask: Shows the prompt and returns the user's choice; None means there is no terminal,
                so anything that would ask is denied.
            yolo: Allow every call without asking.
            store: The project's saved keys; None means nothing is saved.
        """
        self._ask = ask
        self._yolo = yolo
        self._store = store
        self._session_keys: set[str] = set()
        self._project_keys: set[str] = store.load() if store is not None else set()

    def check(self, tool: Tool, args: BaseModel, ctx: ToolContext) -> PermissionDecision:
        """Decide whether one call may run, asking the user if needed.

        The rules, in order, are in the module docstring.

        Args:
            tool: The tool being called.
            args: The validated arguments.
            ctx: The session context.

        Returns:
            Whether the call may run, and why.
        """
        if not tool.needs_permission(args, ctx):
            return PermissionDecision(True, "no_permission_needed")
        if self._yolo:
            return PermissionDecision(True, "yolo")

        key = tool.permission_key(args, ctx)
        summary = tool.describe_call(args)
        warning = find_warning(tool.risk_text(args)) or tool.warning(args, ctx)
        scopes = tool.remember_scopes(args, ctx)
        note: str | None = None

        analysis = tool.analyse_command(args, ctx)
        if analysis is not None and not analysis.simple:
            # A compound command is allowed only when every command in it is already allowed.
            # Otherwise it is asked about, with no 'always' option.
            scopes = frozenset()
            if warning is None and analysis.keys is not None:
                allowed = self._allowed_now()
                missing = [
                    name
                    for name, key in zip(analysis.names, analysis.keys, strict=True)
                    if key not in allowed
                ]
                if not missing:
                    return PermissionDecision(True, "compound_all_allowed")
                note = "not allowed yet: " + ", ".join(missing)
            elif warning is None:
                note = "cannot be analysed safely, so it is not remembered"

        if warning is None:
            if Scope.SESSION in scopes and key in self._session_keys:
                return PermissionDecision(True, "session")
            if Scope.PROJECT in scopes and key in self._project_keys:
                return PermissionDecision(True, "project")
        if self._ask is None:
            return PermissionDecision(False, "no_terminal")

        request = PermissionRequest(
            tool_name=tool.name,
            summary=summary,
            key=key,
            warning=warning,
            scopes=scopes,
            preview=tool.preview(args, ctx),
            note=note,
        )
        choice = self._ask(request)
        if choice is Choice.PROJECT and Scope.PROJECT in scopes and self._store is not None:
            if is_saveable(key):
                self._store.add(key)
                self._project_keys.add(key)
                # Saved for the project; it also applies to the rest of this session.
                return PermissionDecision(True, "project")
            choice = Choice.SESSION  # cannot be saved: fall back to this session
        if choice in (Choice.SESSION, Choice.PROJECT) and Scope.SESSION in scopes:
            self._session_keys.add(key)
            return PermissionDecision(True, "session")
        if choice in (Choice.ONCE, Choice.SESSION, Choice.PROJECT):
            # A choice the tool does not offer is treated as ONCE.
            return PermissionDecision(True, "once")
        return PermissionDecision(False, "denied_by_user")

    def _allowed_now(self) -> set[str]:
        """Collect every key allowed for this session or saved in the project.

        Returns:
            The keys.
        """
        return self._session_keys | self._project_keys

    def allowed_keys(self) -> dict[str, Scope]:
        """List what is allowed beyond a single call, for `/permissions`.

        Returns:
            Each allowed key and its scope; a project key wins over the same session key.
        """
        result: dict[str, Scope] = {key: Scope.SESSION for key in sorted(self._session_keys)}
        for key in sorted(self._project_keys):
            result[key] = Scope.PROJECT
        return result

    def clear(self) -> None:
        """Forget the session keys and delete the saved project keys (`/permissions clear`)."""
        self._session_keys.clear()
        self._project_keys.clear()
        if self._store is not None:
            self._store.remove_all()
