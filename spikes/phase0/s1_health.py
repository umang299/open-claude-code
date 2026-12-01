"""T4 smoke test 1: is the server up, does it list our model, and is the MiniCPM5 chat template loaded?

Checks:
  - GET /health returns HTTP 200.
  - GET /v1/models lists the model alias (MODEL_ALIAS in common.py).
  - GET /props returns the loaded chat template and context size. The template must contain
    "<function name=", which proves the MiniCPM5 tool-calling template is active.

Saves the raw /props and /v1/models responses to results/s1_health.json.

Usage (from the repo root, with the server running):
    python spikes/phase0/s1_health.py
"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import httpx

sys.path.insert(
    0, str(Path(__file__).resolve().parent)
)  # allow `import common` from any cwd

from common import MODEL_ALIAS, handle_errors, make_client, report, save_result


def get_json(client: httpx.Client, path: str) -> tuple[int, Any]:
    """GET a path and return (status_code, parsed JSON body)."""
    response = client.get(path)
    return response.status_code, response.json()


@handle_errors
def main() -> int:
    """Run the three health checks. Returns 0 when all pass, 1 otherwise."""
    results: dict[str, Any] = {}
    all_ok = True

    with make_client() as client:
        status, health = get_json(client, "/health")
        ok = status == 200
        all_ok &= ok
        report(ok, "GET /health returns 200", f"status={status} body={health}")
        results["health"] = {"status_code": status, "body": health}

        status, models = get_json(client, "/v1/models")
        model_ids = [m.get("id", "") for m in models.get("data", [])]
        ok = status == 200 and MODEL_ALIAS in model_ids
        all_ok &= ok
        report(ok, f"GET /v1/models lists '{MODEL_ALIAS}'", f"ids={model_ids}")
        results["models"] = {"status_code": status, "body": models}

        status, props = get_json(client, "/props")
        template = str(props.get("chat_template", ""))
        n_ctx = props.get("default_generation_settings", {}).get("n_ctx")
        has_tool_format = "<function name=" in template
        ok = status == 200 and has_tool_format
        all_ok &= ok
        report(
            ok,
            "GET /props chat template contains '<function name='",
            f"template_chars={len(template)} n_ctx={n_ctx}",
        )
        results["props"] = {
            "status_code": status,
            "chat_template_chars": len(template),
            "has_function_tag": has_tool_format,
            "n_ctx": n_ctx,
            "body": props,
        }

    path = save_result("s1_health", results)
    print(f"Saved: {path}")
    print("RESULT:", "PASS" if all_ok else "FAIL")
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
