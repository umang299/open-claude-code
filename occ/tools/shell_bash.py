"""The Git Bash backend for run_command (Phase 2, T5). Same behaviour and result format as the
PowerShell backend in shell.py, with these differences:

  - the command is written to a temporary .sh file (UTF-8, LF line endings) and run as
    `bash --noprofile --norc <file>`. The script is never passed as an argument, because Windows
    quoting rules make that unreliable. The file is deleted after the run;
  - the wrapper prints the final directory with `pwd -W`, which is a Windows path, so ctx.cwd can
    be read back from it.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

CWD_MARKER: str = "__OCC_CWD__="
BASH_WRAPPER: str = (
    "{command}\n__occ_ec=$?\nprintf '\\n" + CWD_MARKER + '%s\\n\' "$(pwd -W)"\nexit $__occ_ec\n'
)


def wrap_bash(command: str) -> str:
    """The script text: the user's command, then the exit code and the final directory."""
    return BASH_WRAPPER.format(command=command)


def write_bash_script(command: str) -> Path:
    """Write the wrapped script to a new temporary .sh file and return its path.

    The caller deletes it after the command has finished.
    """
    descriptor, name = tempfile.mkstemp(prefix="occ-", suffix=".sh")
    path = Path(name)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(wrap_bash(command).encode("utf-8"))
    return path
