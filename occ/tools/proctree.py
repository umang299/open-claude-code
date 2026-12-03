"""Kill a shell command and everything it started (Linux).

Each command runs in its own session (`Popen(start_new_session=True)`), so its process group id
and session id equal the shell's pid. That has two effects:
  - the terminal's Ctrl+C (SIGINT) reaches only occ, never the command. occ then kills the command
    on purpose, through `ProcessTree.terminate()`;
  - the command has no controlling terminal, so a program that opens /dev/tty to ask for a
    password (sudo, ssh) fails at once instead of waiting for input the user cannot see.

`terminate()` takes a snapshot of every process that belongs to the command first: the members of
its process group or session, and every descendant found by following parent ids in /proc. That
snapshot also catches a child that called setsid() to leave the group. It then sends SIGTERM to
all of them, waits a short grace period, and sends SIGKILL to whatever is left. Only a program
that both leaves the session and is orphaned before the snapshot (a classic double-forked daemon)
can escape; that limit is documented in docs/SECURITY.md.

A program a command leaves running in the background is NOT killed when the command finishes
normally; only a timeout, Ctrl+C or occ exiting kills it.

`install_exit_handlers()` (called once by the CLI) makes SIGTERM, SIGHUP (terminal closed) and
normal interpreter exit kill any command that is still running, because commands in their own
session would not get the terminal's hangup signal by themselves.

Attributes:
    GRACE_S: Seconds between SIGTERM and SIGKILL.
    POLL_S: How often the grace loop checks whether everything has exited.
    PROC: The proc file system root.
"""

from __future__ import annotations

import atexit
import logging
import os
import signal
import subprocess
import time
from pathlib import Path
from types import FrameType

log = logging.getLogger(__name__)

GRACE_S: float = 2.0  # time between SIGTERM and SIGKILL
POLL_S: float = 0.05
PROC: Path = Path("/proc")

_active: set[ProcessTree] = set()
_handlers_installed: bool = False


class ProcessTree:
    """One shell process started with `start_new_session=True`, and everything it starts."""

    def __init__(self, proc: subprocess.Popen[bytes]) -> None:
        """Track `proc` until `close()`. Call this right after Popen.

        Args:
            proc: The shell, started with `start_new_session=True`, so its pid is also its
                process group id and session id.
        """
        self._proc = proc
        self._root = proc.pid  # also its process group id and session id
        _active.add(self)

    def terminate(self) -> None:
        """Kill the shell and every process that belongs to it.

        Sends SIGTERM to the snapshot of members, waits up to `GRACE_S`, then sends SIGKILL to
        the members (including any started during the grace period). Never raises; processes
        that are already gone are ignored.
        """
        targets = members(self._root)
        targets.add(self._root)
        _signal_all(targets, self._root, signal.SIGTERM)
        deadline = time.monotonic() + GRACE_S
        while time.monotonic() < deadline:
            self._proc.poll()  # reap the shell, so it does not count as alive
            if not any(_alive(pid) for pid in targets):
                break
            time.sleep(POLL_S)
        targets |= members(self._root)  # anything started during the grace period
        _signal_all(targets, self._root, signal.SIGKILL)
        self._proc.poll()

    def close(self) -> None:
        """Stop tracking the command without killing anything."""
        _active.discard(self)


def members(root: int) -> set[int]:
    """Find every live process that belongs to the command whose shell is `root`.

    A process belongs if it is in the same process group or session, or descends from the shell
    (or from such a member) by parent id.

    Args:
        root: The shell's pid (also its process group and session id).

    Returns:
        The pids, never including occ itself. Empty if /proc cannot be read.
    """
    parents: dict[int, int] = {}
    found: set[int] = set()
    try:
        entries = list(PROC.iterdir())
    except OSError:
        return found
    for entry in entries:
        if not entry.name.isdigit():
            continue
        stat = _read_stat(entry / "stat")
        if stat is None:
            continue
        pid = int(entry.name)
        ppid, pgrp, session = stat
        parents[pid] = ppid
        if pgrp == root or session == root:
            found.add(pid)
    children: dict[int, list[int]] = {}
    for pid, ppid in parents.items():
        children.setdefault(ppid, []).append(pid)
    queue = [root, *found]
    while queue:
        for child in children.get(queue.pop(), []):
            if child not in found:
                found.add(child)
                queue.append(child)
    found.discard(os.getpid())  # never occ itself
    return found


def _read_stat(path: Path) -> tuple[int, int, int] | None:
    """Read a process's parent, process group and session from its stat file.

    Args:
        path: `/proc/<pid>/stat`.

    Returns:
        `(ppid, pgrp, session)`, or None if the process is gone or the file is unreadable.
    """
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    # The command name is in parentheses and may contain spaces or ')', so split at the last ')'.
    fields = text.rsplit(")", 1)[-1].split()
    try:
        return int(fields[1]), int(fields[2]), int(fields[3])
    except (IndexError, ValueError):
        return None


def _signal_all(pids: set[int], group: int, sig: signal.Signals) -> None:
    """Send a signal to a process group and to each pid. Missing processes are ignored.

    Args:
        pids: The processes to signal.
        group: The process group to signal.
        sig: The signal.
    """
    try:
        os.killpg(group, sig)
    except (ProcessLookupError, PermissionError):
        pass
    for pid in pids:
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError):
            pass


def _alive(pid: int) -> bool:
    """Check whether a process exists and is not a zombie.

    Args:
        pid: The process id.

    Returns:
        True if it is still running.
    """
    try:
        state = (PROC / str(pid) / "stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    fields = state.rsplit(")", 1)[-1].split()
    return bool(fields) and fields[0] != "Z"


def terminate_all() -> None:
    """Kill every command that is still running. Used when occ exits."""
    for tree in list(_active):
        tree.terminate()
        tree.close()


def install_exit_handlers() -> None:
    """Kill running commands when occ exits, is terminated, or loses its terminal.

    Registers `terminate_all` with `atexit` and handlers for SIGTERM and SIGHUP. Safe to call more
    than once; only the first call installs anything.
    """
    global _handlers_installed
    if _handlers_installed:
        return
    _handlers_installed = True
    atexit.register(terminate_all)
    for sig in (signal.SIGTERM, signal.SIGHUP):
        try:
            signal.signal(sig, _on_signal)
        except (ValueError, OSError):  # not the main thread, or not allowed here
            log.info("cannot install a handler for %s", sig.name)


def _on_signal(signum: int, _frame: FrameType | None) -> None:
    """Kill running commands, then exit (signal handler).

    Args:
        signum: The signal number.
        _frame: The interrupted frame (unused).

    Raises:
        SystemExit: Always, with the usual code 128 + signal number.
    """
    terminate_all()
    raise SystemExit(128 + signum)
