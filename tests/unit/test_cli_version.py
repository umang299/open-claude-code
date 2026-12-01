"""The `occ --version` flag prints the package version and exits cleanly."""

from __future__ import annotations

from typer.testing import CliRunner

from occ import __version__
from occ.cli import app


def test_version_flag_prints_package_version() -> None:
    result = CliRunner().invoke(app, ["--version"])

    assert result.exit_code == 0
    assert result.output.strip() == __version__ == "0.1.0"
