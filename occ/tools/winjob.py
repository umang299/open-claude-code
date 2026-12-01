"""A Windows Job Object that holds a shell and everything it starts, so all of it can be killed.

`taskkill /T` follows parent process ids. Git Bash (MSYS) breaks that chain when it forks, so a
`sleep` inside a bash command survived a timeout or Ctrl+C and kept the output pipe open. Every
process a job member starts joins the job too, whatever its parent id is.

The job does not kill its processes when closed: a program a command leaves running in the
background stays, as before. Only `terminate()` kills. Uses the standard library's ctypes.

Microsoft's overview: https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects
Animated: docs/animations/process-tree.html.
"""

from __future__ import annotations

import ctypes
import logging
import subprocess
import sys

log = logging.getLogger(__name__)


class ProcessJob:
    """One job for one shell process. On other systems, or on failure, it does nothing."""

    def __init__(self, proc: subprocess.Popen[bytes]) -> None:
        """Create a job and put `proc` in it. Call this right after Popen, so that every child
        the process starts joins the job too. Failures are logged, and the job then does nothing
        (taskkill /T remains as the backstop)."""
        self._handle: int | None = None
        if sys.platform != "win32":
            return
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel32 = kernel32
        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            log.warning("cannot create a job object: error %s", ctypes.get_last_error())
            return
        if not kernel32.AssignProcessToJobObject(handle, int(proc._handle)):  # type: ignore[attr-defined]
            log.warning("cannot add pid %s to a job: error %s", proc.pid, ctypes.get_last_error())
            kernel32.CloseHandle(handle)
            return
        self._handle = handle

    def terminate(self) -> None:
        """Kill every process in the job. Does nothing if there is no job."""
        if self._handle is not None and not self._kernel32.TerminateJobObject(self._handle, 1):
            log.warning("cannot terminate the job: error %s", ctypes.get_last_error())

    def close(self) -> None:
        """Release the handle without killing anything."""
        if self._handle is not None:
            self._kernel32.CloseHandle(self._handle)
            self._handle = None
