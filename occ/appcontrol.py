"""Explain Windows Smart App Control blocks (close-out C1.5).

Smart App Control blocks unsigned native files that Windows does not trust yet. Python then raises
ImportError with "An Application Control policy has blocked this file". This module turns that
into advice. It imports nothing outside the standard library, so it works when other imports fail.
"""

from __future__ import annotations

BLOCK_PHRASE: str = "Application Control policy"
EXPLANATION: str = (
    "Windows Smart App Control blocked a file occ needs (an unsigned native file).\n"
    "Run occ with the signed Python instead of the .exe launcher:  python -m occ\n"
    "See the 'Windows Smart App Control' section of README.md."
)


def explain_import_error(exc: BaseException) -> str | None:
    """The advice to show, or None if this is not an Application Control block."""
    if isinstance(exc, ImportError) and BLOCK_PHRASE.lower() in str(exc).lower():
        return f"{EXPLANATION}\nDetails: {exc}"
    return None
