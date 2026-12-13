"""Command-name extraction for compound bash lines (Phase 2, T6).

`command_names` lists the commands a bash line would run, so that a compound line such as
`ls -la | grep x` can be allowed when every command in it is allowed.

It only PARSES: the `bashlex` package turns the text into a tree, and nothing is executed. When the
answer is not certain, the result is None ("cannot analyse"): the caller then asks the user.
Fail closed. The result is cached by command text.

Attributes:
    DYNAMIC: Placeholder name for a command whose name is computed (`$CMD`, a backtick).
    FORBIDDEN_NAMES: Commands that run other code or run their arguments as a command; a line
        containing one is never allowed by name.
    BASH_ALLOWED_KINDS: The bashlex node kinds a line may contain and still be analysed.
"""

from __future__ import annotations

import os
from typing import Any

DYNAMIC: str = "<dynamic>"
# Names that run other code, or run their arguments as another command. "Always allow sudo" would
# allow `sudo rm -rf /`, so a line containing one of these is never allowed by name. Matched on
# the base name, so /usr/bin/sudo counts too.
FORBIDDEN_NAMES: frozenset[str] = frozenset(
    {
        # shells and code runners
        "bash", "sh", "dash", "zsh", "ksh", "fish", "csh", "tcsh", "busybox",
        "eval", "exec", "source", ".", "command", "builtin",
        # privilege changes
        "sudo", "su", "doas", "pkexec", "runuser", "setpriv",
        # wrappers that run their arguments as a command
        "env", "xargs", "nohup", "timeout", "nice", "ionice", "stdbuf", "setsid", "chroot",
        "unshare", "nsenter", "flock", "watch", "time", "strace", "ltrace", "systemd-run",
        "script", "parallel",
    }
)  # fmt: skip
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

_cache: dict[str, list[str] | None] = {}


def is_forbidden(name: str) -> bool:
    """Check whether a command runs other code, so it can never be allowed by name.

    Args:
        name: A command name or path, e.g. `sudo` or `/usr/bin/sudo`.

    Returns:
        True if its base name (or the name itself, for `.`) is in `FORBIDDEN_NAMES`.
    """
    return os.path.basename(name) in FORBIDDEN_NAMES or name in FORBIDDEN_NAMES


def command_names(command: str) -> list[str] | None:
    """List the command names a bash line would run, in order.

    Nothing is executed. The result is cached per command text.

    Args:
        command: A bash command line.

    Returns:
        The names, or None if they cannot be known safely: the line does not parse, or contains
        a dynamic name, a redirection, a substitution or a forbidden name. None means: ask the
        user, and do not remember the answer.
    """
    if not command.strip():
        return None
    if command not in _cache:
        _cache[command] = _bash_names(command)
    return _cache[command]


def _clean(names: list[str]) -> list[str] | None:
    """Reject dynamic and forbidden names.

    Args:
        names: The names collected from the parse tree.

    Returns:
        The names unchanged, or None if any is dynamic or forbidden, or if there are none.
    """
    if not names:
        return None
    for name in names:
        if name == DYNAMIC or is_forbidden(name):
            return None
    return names


def _bash_names(command: str) -> list[str] | None:
    """Parse a bash line with bashlex and collect its command names.

    Args:
        command: A bash command line.

    Returns:
        The cleaned names (see `_clean`), or None if the line cannot be analysed.
    """
    try:
        import bashlex  # imported here: parse errors of any kind must not crash

        trees = bashlex.parse(command)
    except Exception:  # noqa: BLE001 - any parse failure means "cannot analyse"
        return None
    names: list[str] = []
    for tree in trees:
        if not _walk_bash(tree, names):
            return None
    return _clean(names)


def _walk_bash(node: Any, names: list[str]) -> bool:
    """Collect command names from a bashlex node and its children.

    Args:
        node: A bashlex node.
        names: Receives the command names, in order (`DYNAMIC` for a computed name).

    Returns:
        False if the node, or any child, is a kind outside `BASH_ALLOWED_KINDS`.
    """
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
    """Get the command name of a bashlex 'command' node: the first word after any assignments.

    Args:
        command_node: A bashlex node of kind 'command'.

    Returns:
        The name; None if there is no word (only assignments); or False if the first part is not
        a plain word (for example a substitution), which makes the line unanalysable.
    """
    for part in command_node.parts:
        if part.kind == "assignment":
            continue
        if part.kind == "word":
            return str(part.word)
        return False
    return None
