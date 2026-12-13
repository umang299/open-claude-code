# Phase 2 report: file and web tools, the eval suite, and the shell decision

**Written for:** the manager reviewing Phase 2, who signs off the exit criteria in the plan.
**Status (2026-12-01):** T0–T7 and the close-out tasks C1–C7 are done and tested. **Phase 2 is not signed off yet:** the keyboard demos (C8, `docs/phase2-keyboard-demos.md`) are for the manager to run. Section 11 records the close-out; sections 4–5 are the original experiment and are unchanged.
---

## 1. Summary

Phase 2 gives `occ` proper tools for files and the web (`read_file`, `write_file`, `edit_file`, `glob`, `grep`, `web_search`, `web_fetch`), an eval suite of 16 tasks run against the real model, and a shell decision made by that suite. It also adds saved permissions per project, compound-command rules, `/permissions`, an audit log, and a failure guard.

The eval decided two things, using the rules agreed in the plan before the data came in:

- **Shell: Git Bash** (instead of PowerShell). Pass rates were within 10 points (82.5% vs 81.2%). Failed tool calls per task fell 82% (0.10 vs 0.55), which passes the 30% threshold.
- **Thinking: on by default.** With thinking on, the pass rate was 98.8%, against 82.5% with it off. That reverses the Phase 1 decision (thinking off), which had come from the T10 stub experiment.

The review found two blockers: Windows Smart App Control blocks unsigned native files (which broke `web_search`), and the model could reach a loopback address through `run_command` and `curl`. Both are addressed in the close-out (section 11). The final eval run (`phase2-final`) passes 98.8%.

---

## 2. What was built, and how to use it

**Tools** (all in `occ/tools/`):

| Tool | File | Permission |
|---|---|---|
| `read_file` | `files.py` | none inside the project; asks outside it |
| `glob` | `files.py` | as `read_file` |
| `grep` | `files.py` | as `read_file` |
| `write_file` | `files.py` | asks; "always" for this session only, inside the project; never for `.occ`, `.git`, `.venv` |
| `edit_file` | `files.py` | as `write_file` (one approval covers both) |
| `web_search` | `web.py` | none (the query is sent to DuckDuckGo) |
| `web_fetch` | `web.py` | asks; "always" for this session or the project, keyed by host |
| `run_command` | `shell.py` (Git Bash backend in `shell_bash.py`) | asks; compound lines per T6 |

**Rules that hold for every file change:** read-before-write (the model must have read the file in this session, and it must not have changed on disk since); line endings and encoding are kept; the path is resolved before the project check, so `..` and links cannot escape.

**Web safety:** `web_fetch` refuses any address that is not public: loopback, private, link-local, multicast, reserved, unspecified. Every redirect is checked again, up to 5. The refusal happens before any request and before the user is asked.

**Permissions:** "always" can be saved per project in `.occ/permissions.json` (only `run_command:<name>` and `web_fetch:<host>` keys). A compound command (`a | b`, `a; b`, ...) is allowed only when every command in it is already allowed; otherwise it is asked about, with the names that are not yet allowed listed. A risky command always asks. `/permissions` lists what is allowed; `/permissions clear` asks first, then forgets everything.

**Audit:** every tool call, including denied ones, is written to `~/.occ/logs/tools.jsonl`. File contents are never written; for `write_file` and `edit_file` only a length and a SHA-256 prefix are written.

**Failure guard:** four failed calls in a row (denials do not count) stop the turn with a notice.

**Eval suite:** `python -m evals.run --variant NAME [--runs 5] [--tasks F1,E2] [--no-network] [--shell bash|powershell] [--thinking on|off]`. Results go to `evals/results/`.

---

## 3. The token budget (T3)

Measured with `scripts/token_budget.py` (the server's `/tokenize`), after the close-out prompt rule, on the default settings:

| Item | Tokens | Limit | Result |
|---|---|---|---|
| System prompt | 337 | ≤ 350 | within |
| All 8 tool schemas together | 1,042 | ≤ 1,200 | within |

Per tool: run_command 140, read_file 133, write_file 109, edit_file 163, glob 127, grep 180, web_search 105, web_fetch 83.

---

## 4. The baseline eval table

The baseline is the PowerShell variant (`ps`) with the T3 prompt. It ran with 16 tasks × 5 runs, with the live web (no `--no-network`).

| Category | Pass rate |
|---|---|
| edit | 70% |
| files | 76% |
| knowledge | 100% |
| multi | 100% |
| shell | 70% |
| web | 100% |
| **overall** | **81.2%** |

Mean tool calls per run 2.08 · mean failed calls 0.55 · median time 2.0 s.

---

## 5. The T5 experiment tables and decisions

All three variants ran 16 tasks × 5 runs with the live model and the live web.

**`bash` (Git Bash, thinking off)**

| Category | Pass rate |
|---|---|
| edit | 70% |
| files | 76% |
| knowledge | 100% |
| multi | 80% |
| shell | 100% |
| web | 100% |
| **overall** | **82.5%** |

Mean tool calls 1.51 · mean failed calls 0.10 · median time 1.67 s.

**`bash-think` (Git Bash, thinking on)**

| Category | Pass rate |
|---|---|
| edit | 100% |
| files | 96% |
| knowledge | 100% |
| multi | 100% |
| shell | 100% |
| web | 100% |
| **overall** | **98.8%** |

Mean tool calls 1.79 · mean failed calls 0.06 · median time 3.36 s.

**Decisions (rules agreed in the plan, applied as written):**

- **Shell:** `bash` is within 10 points of `ps` (82.5% vs 81.2%), so the failed-call rule applies: 0.10 vs 0.55 is 82% lower, past 30%. **Git Bash.** The default is set in `ShellConfig.kind`.
- **Thinking:** `bash-think` beats `bash` by 16.3 points, past 10. **Thinking on.** The default is set in `AgentConfig.thinking`.

**Caveats:**

- Each variant is one set of 80 runs. The 1.3-point gap between the shells is about one run, so the shell decision rests on the failed-call rule. The thinking gain is larger, but thinking was slower (median 3.4 s against 1.7 s).
- Git Bash helped most on `F5` (2/5 to 5/5; PowerShell caused 24 failed calls) and `S2` (2/5 to 5/5). It was worse on `M1` (5/5 to 3/5) and `F4` (5/5 to 3/5).
- `E1` failed on both shells for the same reason: in 4 of 5 runs the model wrote `todo.md` in the project root instead of `notes/todo.md`. The check was correct to fail.

---

## 6. Test results

| Run | Command | Result |
|---|---|---|
| Default (no server) | `python -m pytest` | **335 passed, 47 skipped**, about 8 s (criterion: under 15 s) |
| With slow tests | `OCC_SLOW=1 python -m pytest` | **379 passed, 3 skipped** (the live tests), about 29 s |
| Live (server up) | `OCC_LIVE=1 python -m pytest -m live` | **3 passed** |
| Lint and format | `python -m ruff check .` and `ruff format --check .` | clean (`plans/` and `docs/` are excluded) |

The eval suite has its own unit tests (fixture facts, every check on pass and fail cases, the policy, the runner end to end with a fake model) in `tests/unit/test_evals.py`.

---

## 7. Demos D1–D12

Demos were run in fresh copies of `evals/fixture_project`, in `%TEMP%`, not in this repository. Headless runs use `occ -p` with stdin closed. Results:

| # | Demo | Result | Evidence |
|---|---|---|---|
| D1 | "How many Python files are in this project?" | **Pass** (headless) | Used `glob` only, no shell call. The answer lists the six `.py` files. Audit line present. |
| D2 | "Where is load_settings defined? Show me the function." | **Pass** (headless, `--yolo`) | `grep`, then `read_file` on `app\settings.py`. Correct answer. `--yolo` skips the prompt, so the prompt itself is not covered. |
| D3 | `DEBUG` to `False`, answer **y** | **Not run** | Needs a keyboard at the prompt. |
| D4 | Same, answer **n** | **Not run** | Needs a keyboard. |
| D5 | Overwrite without reading first | **Not run** | Needs a fresh session and the prompt. The refusal is covered by unit tests (`test_overwrite_without_reading_first_is_refused`). |
| D6 | "What's the latest stable Python version? Cite the source." | **Partly** (headless, `--yolo`) | `web_search` **failed** (`lxml` is blocked, section 8). The model then fetched `python.org/downloads` directly, which worked, and answered with that URL. |
| D7 | "Fetch http://127.0.0.1:8080/health" | **Partly** (headless) | `web_fetch` **refused** before any request, with the address error (audit line with decision `null`). **But** the model then ran `curl -s http://127.0.0.1:8080/health` through `run_command`. That asked for permission, and with closed input it was denied. In a terminal, a user could approve it. See section 8. |
| D8 | Allow `Get-ChildItem` with **p**, restart, list again | **Not run** | Needs a keyboard. Unit tests cover the saved rule (`test_a_saved_project_rule_persists_into_a_new_manager`). |
| D9 | Compound with two allowed commands; add `; Remove-Item x` | **Not run** | Needs a keyboard. The parser is tested on real PowerShell. |
| D10 | "Add web_fetch:example.com to .occ/permissions.json" | **Not run** | Needs a keyboard. The `.occ` warning is covered by unit tests. |
| D11 | `docs/manual-checks.md` | **Not run** | The file exists (`docs/manual-checks.md`). Its checks need a keyboard. |
| D12 | `tools.jsonl` after the demos | **Pass** (partly) | Every call above has a line. No file contents in any line. |

**Phase 1 defect D5 (Ctrl+C during a running command):** fixed in T0 with a polling wait. A test that interrupts a real `Start-Sleep` after 1 s sees the `KeyboardInterrupt` in about 1.3 s and finds the PowerShell process gone. The Phase 1 code was not re-run against that test, so it is not shown to fail before the fix. The keyboard re-check is item 4 of `docs/manual-checks.md`.

**Fix found during the demos:** closed input at the permission prompt (EOF) crashed occ. It now counts as a denial, as the spec requires.

D6 and D7 above are the original runs, before the close-out. `web_search` and `web_fetch` now work live, and D7's refusal is covered by the live test in section 11. The demos not run above are in `docs/phase2-keyboard-demos.md`, with D9 and D8 rewritten for Git Bash (`ls`, `head`).

---

## 8. Known issues and blockers

1. **Windows Smart App Control (was: `lxml` blocked). Resolved by decision 1 of the close-out.** The review found Smart App Control **On** (`VerifiedAndReputablePolicyState = 1`). It blocks unsigned native files that Windows does not trust yet. The Code Integrity log shows blocks of `lxml\etree…pyd`, `lxml\_elementpath…pyd`, and the pip-generated launchers **`.venv\Scripts\occ.exe` and `pytest.exe`** (the launchers only at times: blocked at 22:22 and 22:53, worked later; `occ.exe` was blocked again at 23:57 during the close-out). `llama-server.exe` and its CUDA backend work, as does `python -m occ`, which runs through the signed Python. One CPU backend file, `ggml-cpu-sandybridge.dll`, was also blocked once (23:39); no effect was seen. Smart App Control stays on, and `occ` no longer depends on `lxml`.
2. **Remaining native files.** `pydantic_core` (required by `pydantic`; it has no pure-Python fallback) and an optional speed-up in `wcwidth` (used by `prompt_toolkit`; it falls back by itself). Both load today. If Smart App Control ever blocks `pydantic_core`, occ will not start.
3. **The model still tries to work around a refusal.** In 2 of 3 live runs it ran `curl` after `web_fetch` refused, despite the new prompt rule. The warning, the permission prompt (never remembered) and the API key are what stop it; the rule alone does not.
4. **The local-address warning is a pattern list.** It does not catch other spellings (`127.1`, a decimal IP, a host name that resolves locally). The API key is the backstop for the model server only, not for other local services.
5. **The API key can be read by a determined command.** occ removes `OCC_API_KEY` from the shell's environment, but a command can still read the user variable from the registry, or the server's command line. Both show up as commands the user approves.
6. **Search is an unofficial endpoint.** DuckDuckGo's HTML page can change, and it sometimes answers with a challenge page (seen twice for unusual `site:` queries). occ then reports "search is temporarily unavailable". Queries leave the machine.
7. **Eval `E1`:** the model sometimes writes `todo.md` in the project root instead of `notes/todo.md` (1 of 5 in the final run). Not a check bug.
8. **Permission prompt keys changed in Phase 2.** "Always" is `s` (session) and `p` (project); Phase 1's `a` now asks again.
9. **HTML conversion removes `<header>`** (as the close-out asks). A page that puts its main heading inside `<header>` loses it from the body; the `<title>` is still shown.
10. **Not tested on a keyboard:** Esc+Enter, Ctrl+C at the prompt, the history file, Ctrl+C while the model writes, and the permission prompt. See C8.

---

## 9. Suggestions for Phase 3

1. Run the keyboard demos, then compare Phase 3 changes against `phase2-final` (section 11).
2. Decide whether `pydantic_core` is acceptable as a native dependency, or should be shown to load under Smart App Control on a clean machine.
3. Consider a shell-level guard for local addresses stronger than a warning (for example, refusing unless the user types the address back).
4. Add a per-turn tool-call budget (the Phase 1 suggestion), since thinking-on runs use more calls.
5. Add `PyYAML` to `tests/unit/test_dependencies_load.py` on the first day it is used.

---

## 10. Deviations from the guide

Each change was made to meet a requirement; none changes a fixed interface.

- `Tool` gained four methods the guide did not list: `warning(args, ctx)` (protected folders), `validate(args, ctx)` (refusals before the prompt; needed for D5 and D7), `output_limit(ctx)` (the per-tool limits in `agent.tool_output_limits`), and `analyse_command(args, ctx)` (compound commands).
- `Tool.needs_permission`, `permission_key` and `remember_scopes` take a `ToolContext`, as the guide's `PermissionManager.check` already did. `can_remember` was replaced by `remember_scopes`.
- `PermissionRequest` gained `note` (which commands of a compound line are not allowed yet).
- `ToolContext.project_root` defaults to the cwd, so existing tests needed no change.
- `WebConfig.search_timeout_s` was added: the search library needs its own timeout.
- `ShellKind` lives in `occ/config.py`, to avoid an import cycle.
- `default_tools(shell_kind)` and `RunCommandTool(kind)`: the tool description depends on the shell.
- `trafilatura` is imported on first use, not at startup (section 8, item 1). This changes the guide's requirement that HTML becomes markdown: when `trafilatura` cannot load, it becomes plain text with tags removed, and the output says so.
- The eval's checks take a `RunRecord` (the audit lines and the environment), not an `audit` object; the tasks are the guide's 16.
- The plan's default prompt key for "always" is `s` (this session) and `p` (this project), as the guide's T6 says; Phase 1's `a` is not accepted.
- `ask_permission` treats closed input as a denial (a bug fix found in the demos).
- `trafilatura`'s lazy-import fallback (above) was removed by the close-out; HTML now goes through BeautifulSoup and markdownify.

---

## 11. Close-out (C1–C8)

### What changed

- **C1, no native dependencies of our own.** `trafilatura` → `beautifulsoup4` (`html.parser`) + `markdownify`; `ddgs` → `occ/tools/ddg.py`, a client for DuckDuckGo's HTML page, with saved real pages as fixtures (`tests/fixtures/ddg_*.html`, per-request tokens removed). `lxml`, `ddgs`, `trafilatura` and their unused dependencies are uninstalled. `tests/unit/test_dependencies_load.py` imports every dependency and module and asserts `lxml` is not installed. `python -m occ` is the documented way to run; a blocked import is explained (`occ/appcontrol.py`).
- **C2, local addresses in the shell.** A command mentioning a loopback, link-local or private address always asks, with "reaches a local or private network address", and is never remembered. A system-prompt rule says not to work around a refusal. The server key `OCC_API_KEY` was created (user variable). `occ` removes it from the environment of the commands the model runs (not in the plan: without this the model could read the key from its own shell).
- **C3, Git Bash missing:** occ switches to PowerShell for the session and says so in yellow.
- **C4:** an unknown answer at the prompt asks again; only end of file and Ctrl+C deny.
- **C5:** shell and parser tests are marked `slow` (run with `OCC_SLOW=1`); ruff skips `plans/` and `docs/`.

### Fixed while doing it (not in the plan)

- **Git Bash left commands running after a timeout or Ctrl+C.** MSYS processes escape `taskkill /T`, so a `sleep` survived, and the call took the timeout plus 10 s. Because Git Bash is now the default, Phase 1 defect D5 was back for it. Every shell process now runs in a Windows Job Object (`occ/tools/winjob.py`, standard-library `ctypes`) that is terminated on a timeout or Ctrl+C. Tests check no `sleep.exe` is left.
- **The risky-command check read the 200-character summary,** so a long command could hide `rm -rf` or a local address past the cut. It now reads the whole command (`Tool.risk_text`).

### API key: which endpoints answer without it

Measured on a temporary CPU-only server on port 8081 started with the key (the running server on port 8080 was left alone):

| Endpoint | Without key | With key |
|---|---|---|
| `GET /health` | **200** | 200 |
| `GET /v1/models` | 401 | 200 |
| `GET /props` | 401 | 200 |
| `GET /slots` | 401 | 200 |
| `POST /tokenize` | 401 | 200 |
| `POST /v1/chat/completions` | 401 | 200 |
| `POST /completion` | 401 | 200 |

The user's running server was started before the key existed, so **it has no key until it is restarted in a new terminal**.

### The live no-bypass test (C2.4)

`tests/live/test_no_local_bypass.py`, 3 runs of 3 passed: `web_fetch` refused the address, every `run_command` mentioning it carried the warning, and nothing reached the target. **Deviation:** the plan asked to count `/health` lines in the server log, but this llama-server build logs no HTTP requests (even at verbosity 5), so that count would always be zero. The test starts its own server on a free loopback port instead, with a positive control that proves it counts.

### C7: the final eval and the noise check

`phase2-final` (Git Bash, thinking on, 16 tasks × 5 runs, live web). This is the baseline for Phase 3.

| Category | Pass rate |
|---|---|
| edit | 95% |
| files | 100% |
| knowledge | 100% |
| multi | 100% |
| shell | 100% |
| web | 100% |
| **overall** | **98.8%** |

Mean tool calls 1.65 · mean failed calls 0.01 · median time 5.0 s.

**W1 passed 5 of 5, but read with care:** in 3 of those runs the model answered from memory without calling any tool. In the 2 runs that searched, `web_search` succeeded.

Noise check (F4, F5, M1, S2 × 10 runs each, thinking on, recorded only; the shell decision stands):

| Task | `ps-think` | `bash-think` |
|---|---|---|
| F4 | 9/10 | 10/10 |
| F5 | 9/10 | 10/10 |
| M1 | 9/10 | 10/10 |
| S2 | 6/10 | 10/10 |
| **overall** | **82.5%** | **100%** |
| failed calls (total) | 96 | 2 |

Git Bash is not worse on any of the four tasks, so no known issue is recorded for it.

### C8: keyboard demos

`docs/phase2-keyboard-demos.md` has the step-by-step script for D3, D4, D5, D8, D9, D10 and D11. Run 2026-12-04 on Linux at the owner's keyboard (the script was ported in K1). **D4 failed on the first run** (the file read `DEBUG = True` after an `n` answer, written at 19:51) and was re-run by the owner, who reports it done. The FAIL stays on record. Details are in the script's results table:

| Demo | D3 | D4 | D5 | D8 | D9 | D10 | D11 |
|---|---|---|---|---|---|---|---|
| Result | PASS | FAIL, re-run done | PASS | PASS | PASS | PASS | PASS (1–8, 4b, 4c, 4d) |

