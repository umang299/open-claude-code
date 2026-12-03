"""Allows `python -m occ` to run the command-line app."""

from __future__ import annotations


def main() -> None:
    """Import the Typer app and run it. Also the target of the `occ` launcher."""
    from occ.cli import app

    app()


if __name__ == "__main__":
    main()
