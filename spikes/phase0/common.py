"""Shared helpers for the Phase 0 spike scripts.

Everything the spike scripts have in common lives here: the server base URL, the
HTTP client factory (with timeouts), saving results to JSON, and a top-level error
wrapper that prints a readable message and exits with code 1.

Run the scripts from the repo root, for example:
    python spikes/phase0/s2_chat.py
"""

from __future__ import annotations

import functools
import json
import os
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, TypeVar

import httpx

BASE_URL: str = os.environ.get("OCC_BASE_URL", "http://127.0.0.1:8080")
MODEL_ALIAS: str = "MiniCPM5-2B"
CONNECT_TIMEOUT_S: float = 5.0
READ_TIMEOUT_S: float = 300.0  # generation can be slow on a 4 GB GPU
WRITE_TIMEOUT_S: float = 30.0
POOL_TIMEOUT_S: float = 5.0
RESULTS_DIR: Path = Path(__file__).resolve().parent / "results"

F = TypeVar("F", bound=Callable[..., Any])


def make_client() -> httpx.Client:
    """Return an httpx client for the llama-server at BASE_URL with explicit timeouts."""
    return httpx.Client(
        base_url=BASE_URL,
        timeout=httpx.Timeout(
            connect=CONNECT_TIMEOUT_S,
            read=READ_TIMEOUT_S,
            write=WRITE_TIMEOUT_S,
            pool=POOL_TIMEOUT_S,
        ),
    )


def save_result(name: str, data: dict[str, Any]) -> Path:
    """Write ``data`` as pretty-printed JSON to results/<name>.json, with a UTC timestamp.

    Returns the path written. The file has the shape
    ``{"name": ..., "saved_at_utc": ..., "base_url": ..., "data": {...}}``.
    """
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    path = RESULTS_DIR / f"{name}.json"
    payload = {
        "name": name,
        "saved_at_utc": datetime.now(UTC).isoformat(timespec="seconds"),
        "base_url": BASE_URL,
        "data": data,
    }
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return path


def report(passed: bool, label: str, detail: str = "") -> None:
    """Print a clear PASS or FAIL line for one check."""
    status = "PASS" if passed else "FAIL"
    suffix = f" - {detail}" if detail else ""
    print(f"[{status}] {label}{suffix}")


def die(message: str) -> None:
    """Print a failure message to stderr and exit with code 1."""
    print(f"ERROR: {message}", file=sys.stderr)
    sys.exit(1)


def handle_errors(main: F) -> F:
    """Decorator: turn network and unexpected errors into a readable message and exit code 1."""

    @functools.wraps(main)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        try:
            return main(*args, **kwargs)
        except httpx.ConnectError:
            die(
                f"cannot connect to the model server at {BASE_URL}. "
                "Start it with .\\scripts\\start_server.ps1 in another terminal, "
                "or set OCC_BASE_URL if it runs on a different address."
            )
        except httpx.TimeoutException as exc:
            die(
                f"the server did not respond in time ({exc}). Check the server log and nvidia-smi."
            )
        except httpx.HTTPStatusError as exc:
            die(
                f"server returned HTTP {exc.response.status_code} for {exc.request.url}: "
                f"{exc.response.text[:500]}"
            )
        except KeyboardInterrupt:
            print("Interrupted.", file=sys.stderr)
            sys.exit(130)
        return None

    return wrapper  # type: ignore[return-value]
