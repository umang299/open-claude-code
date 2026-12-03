# `tests/`

| Folder | Contents |
|---|---|
| `conftest.py` | The `live`/`slow` gates, the isolated `HOME`, `FakeLLM`, `turn()`/`call()` builders, test tools, `make_agent` |
| `unit/` | Fast tests: no server, no GPU. Some are marked `slow` because they start real processes |
| `live/` | Tests against the running llama-server, marked `live` |
| `fixtures/` | Real data captured from the model and from DuckDuckGo |

## Running

```bash
.venv/bin/python -m pytest                                  # unit tests only: must finish in under 15 s
OCC_SLOW=1 .venv/bin/python -m pytest                       # + slow tests (real bash processes), ~10 s more
OCC_LIVE=1 .venv/bin/python -m pytest -m live               # live tests; the server must be running
.venv/bin/python -m pytest tests/unit/test_files.py -k crlf # one file, one pattern
```

## The two gates

`pytest_collection_modifyitems` in `conftest.py` skips:

- tests marked **`@pytest.mark.slow`** unless `OCC_SLOW=1`: they start real processes
  (`test_shell.py`, one headless test in `test_cli.py`);
- tests marked **`@pytest.mark.live`** unless `OCC_LIVE=1`: they need the model server.

Run the slow tests before every check-in; process behaviour (Ctrl+C, timeouts, killing the whole
process tree) can only be tested for real. The Phase 1 Ctrl+C bug passed a mocked test for a whole phase.
→ [pytest markers](https://docs.pytest.org/en/stable/example/markers.html)

## The isolated `HOME`

An autouse fixture (`_isolated_home`) gives every non-live test an empty temporary `HOME` and
removes `OCC_API_KEY`, so your real `~/.occ` (config, API key, history, logs) is never read or
written by a test. Live tests keep the real `HOME`, because they need the real API key.

## Fixtures in `conftest.py`

| Name | What it gives you |
|---|---|
| `FakeLLM` / `fake_llm` | A scripted `ChatModel`. `fake_llm.script(turn(...), turn(...), SomeError())` queues replies (an exception instance is raised instead). `fake_llm.requests` records each request's `messages` (deep copy), `tools` and `thinking` |
| `turn(content="", reasoning="", tool_calls=None, finish_reason=None)` | Builds an `AssistantTurn` |
| `call(name, arguments=None, *, raw=None, id=None)` | Builds a `ToolCall`; `raw="{bad"` gives one with a `parse_error` |
| `EchoTool` (`echo`) | A harmless tool that returns `echoed: <text>`; `GatedTool` (`gated`, needs permission), `InterruptTool` (raises `KeyboardInterrupt`), `CrashingTool` (raises `RuntimeError`) |
| `events` | The list the agent's events are appended to |
| `make_agent(tools=None, *, yolo=True, ask=None, max_steps=25, thinking=True)` | An `Agent` wired to `fake_llm`, `events` and a `tmp_path` cwd. Note `yolo` defaults to **True**: pass `yolo=False` and an `ask` to test permissions |

A typical agent test:

```python
def test_one_tool_call_then_answer(make_agent, fake_llm):
    fake_llm.script(
        turn(tool_calls=[call("echo", {"text": "hi"})]),
        turn(content="It printed hi."),
    )
    agent = make_agent(tools=[EchoTool()])
    # EchoTool and turn/call are importable from tests.conftest; check_history from occ.agent.loop
    outcome = agent.run_turn("say hi")
    assert outcome.final_text == "It printed hi."
    check_history(agent.history)  # always end agent tests with this
```

## Fixtures on disk (`fixtures/`)

| File | Source | Used by |
|---|---|---|
| `phase0_raw_tc1.txt`, `tc2`, `tc4` | The model's verbatim XML tool-call output, Phase 0 (`spikes/phase0/results/raw_output.json`) | `test_toolcall_parser.py` |
| `ddg_results.html`, `ddg_no_results.html`, `ddg_challenge.html` | Real DuckDuckGo HTML pages (per-request tokens removed) | `test_ddg.py` |

If DuckDuckGo changes its page layout, capture a new page, keep the old one, and add a test for both.

## What is tested where

| Area | Test files |
|---|---|
| Config | `test_config.py` |
| Model client and parser | `test_llm_client.py`, `test_toolcall_parser.py`, `live/test_client_live.py` |
| Agent loop | `test_agent_loop.py`, `test_failure_guard.py`, `test_prompts.py` |
| Tools | `test_tool_framework.py`, `test_shell.py`, `test_shell_backends.py`, `test_clixml.py`, `test_files.py`, `test_web.py`, `test_ddg.py` |
| Permissions | `test_permissions.py`, `test_t6_permissions.py`, `live/test_no_local_bypass.py` |
| Audit | `test_audit.py` |
| UI and CLI | `test_render.py`, `test_t7_ui.py`, `test_repl.py`, `test_repl_session.py`, `test_cli.py`, `test_cli_version.py` |
| Phase 2 close-out | `test_closeout.py`, `test_dependencies_load.py` (no native dependencies, `lxml` absent) |
| Evals | `test_evals.py` (fixture facts, every check, the policy, the runner with a fake model) |

## Conventions

- One behaviour per test; the name says which (`test_timeout_kills_process_tree`).
- `tmp_path` as the project root for anything touching files; never the repo itself.
- No network in unit tests: respx for HTTP, monkeypatched `socket.getaddrinfo` for address checks.
- Agent tests end with `check_history(agent.history)`.
- Keyboard behaviour that needs a real console is in [docs/manual-checks.md](../docs/manual-checks.md),
  not here.
