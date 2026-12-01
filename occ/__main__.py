"""Allows `python -m occ` to run the command-line app, and explains Smart App Control blocks."""

from __future__ import annotations

import sys

from occ.appcontrol import explain_import_error


def main() -> None:
    """Import the app and run it. A blocked native file gives advice instead of a traceback."""
    try:
        from occ.cli import app

        app()
    except ImportError as exc:
        advice = explain_import_error(exc)
        if advice is None:
            raise
        print(advice, file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
