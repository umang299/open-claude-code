"""Command-name extraction for compound commands (Phase 2, T6).

`command_names` lists the commands a shell line would run, so that a compound line such as
`Get-ChildItem | Select-Object -First 3` can be allowed when every command in it is allowed.

It only PARSES. Nothing is executed:
  - PowerShell: the user's text is passed only in the environment variable OCC_PARSE_INPUT. The
    script that runs is a fixed constant and never contains the user's text, so the text can
    never become code. The script calls the PowerShell parser (Parser.ParseInput) and prints the
    name of every command it finds.
  - Bash: the `bashlex` package parses the text into a tree.

When the answer is not certain, the result is None ("cannot analyse"): the caller then asks the
user. Fail closed. The result is cached by (shell, command text).
"""

from __future__ import annotations

import base64
import logging
import os
import subprocess
import sys
from typing import Any

from occ.config import ShellKind

log = logging.getLogger(__name__)

PARSE_TIMEOUT_S: float = 20.0
POWERSHELL_EXE: str = "powershell.exe"
DYNAMIC: str = "<dynamic>"
REDIRECT: str = "<redirect>"
PARSE_ERROR: str = "PARSE_ERROR"
INPUT_ENV: str = "OCC_PARSE_INPUT"
# Names that run other code: a name in this set means the line cannot be allowed by name.
FORBIDDEN_NAMES: frozenset[str] = frozenset(
    {"iex", "invoke-expression", "eval", "bash", "sh", "powershell", "pwsh", "cmd"}
)
# Bash node kinds that bashlex may produce for plain commands, lists and simple control flow.
# Anything else (substitutions, redirections, functions, heredocs) makes the line unanalysable.
BASH_ALLOWED_KINDS: frozenset[str] = frozenset(
    {
        "list",
        "pipe",
        "pipeline",
        "command",
        "word",
        "parameter",
        "operator",
        "reservedword",
        "compound",
        "if",
        "for",
        "while",
        "until",
        "assignment",
    }
)

# The fixed script. It is the only PowerShell code this module runs.
_PS_SCRIPT: str = r"""
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$t = $null
$e = $null
$ast = [System.Management.Automation.Language.Parser]::ParseInput(
    $env:OCC_PARSE_INPUT, [ref]$t, [ref]$e)
if ($e -and $e.Count -gt 0) { 'PARSE_ERROR'; exit 0 }
$cmds = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.CommandAst] }, $true)
foreach ($c in $cmds) {
    $name = $c.GetCommandName()
    if ($null -eq $name) { '<dynamic>' } else { $name }
}
$redirType = [System.Management.Automation.Language.RedirectionAst]
$redirs = $ast.FindAll({ param($n) $n -is $redirType }, $true)
foreach ($r in $redirs) { '<redirect>' }
""".strip()

_cache: dict[tuple[str, str], list[str] | None] = {}


def command_names(command: str, kind: ShellKind) -> list[str] | None:
    """The command names in a shell line, in order, or None if they cannot be known safely.

    None means: ask the user, and do not remember the answer. It is returned when the line does
    not parse, contains a dynamic name, a redirection or a forbidden name, or when the shell
    parser is unavailable.
    """
    if not command.strip():
        return None
    key = (kind, command)
    if key not in _cache:
        _cache[key] = _powershell_names(command) if kind == "powershell" else _bash_names(command)
    return _cache[key]


def _clean(names: list[str]) -> list[str] | None:
    """Reject dynamic names, redirections and forbidden names. An empty list is not safe either."""
    if not names:
        return None
    for name in names:
        if name in (DYNAMIC, REDIRECT) or name.lower() in FORBIDDEN_NAMES:
            return None
    return names


def _powershell_names(command: str) -> list[str] | None:
    if sys.platform != "win32":
        return None  # no PowerShell parser here: cannot analyse, so ask
    encoded = base64.b64encode(_PS_SCRIPT.encode("utf-16-le")).decode("ascii")
    env = {**os.environ, INPUT_ENV: command}
    try:
        result = subprocess.run(
            [POWERSHELL_EXE, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            capture_output=True,
            timeout=PARSE_TIMEOUT_S,
            env=env,
            stdin=subprocess.DEVNULL,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("cannot run the PowerShell parser: %s", exc)
        return None
    if result.returncode != 0:
        return None
    lines = [line.strip() for line in result.stdout.decode("utf-8", "replace").splitlines()]
    lines = [line for line in lines if line]
    if not lines or lines[0] == PARSE_ERROR:
        return None
    return _clean(lines)


def _bash_names(command: str) -> list[str] | None:
    try:
        import bashlex  # imported here: only needed for bash, and parse errors must not crash

        trees = bashlex.parse(command)
    except Exception:  # noqa: BLE001 - any parse failure means "cannot analyse"
        return None
    names: list[str] = []
    for tree in trees:
        if not _walk_bash(tree, names):
            return None
    return _clean(names)


def _walk_bash(node: Any, names: list[str]) -> bool:
    """Collect command names from a bashlex node. False if the node is not safe to analyse."""
    kind = getattr(node, "kind", None)
    if kind not in BASH_ALLOWED_KINDS:
        return False
    if kind == "command":
        name = _first_word(node)
        if name is False:
            return False
        if name is not None:
            if "$" in name or "`" in name:
                names.append(DYNAMIC)
            else:
                names.append(name)
    # A compound (for, while, if, ...) keeps its children in `list`; anything else in `parts`.
    children = list(getattr(node, "parts", []) or []) + list(getattr(node, "list", []) or [])
    return all(_walk_bash(child, names) for child in children)


def _first_word(command_node: Any) -> str | None | bool:
    """The command name of a bashlex 'command' node: the first word after any assignments.

    Returns None if there is no word (only assignments), or False if the first part is not a
    plain word (for example a substitution), which makes the line unanalysable.
    """
    for part in command_node.parts:
        if part.kind == "assignment":
            continue
        if part.kind == "word":
            return str(part.word)
        return False
    return None
