# Phase 2 close-out (intern task list)

> **Review note, 2026-12-04: C8 keyboard demos run on Linux.** The script was ported to bash in K1 (see [docs/phase2-keyboard-demos.md](../docs/phase2-keyboard-demos.md)). The owner ran it at the keyboard. Results are in the C8 table of [phase2-report.md](../docs/phase2-report.md) §11. D4 failed on its first run (the file read `DEBUG = True` after an `n` answer) and was re-run by the owner, who reports it done; the FAIL stays on record.

**Owner:** Intern  **Reviewer:** Manager  **Time box:** 4 working days
**Why:** the Phase 2 review ([docs/phase2-report.md](../docs/phase2-report.md)) found two blockers and a few smaller defects. The manager decided both blockers on 2026-11-30. Phase 2 is signed off when everything below is done **and** the manager has run the keyboard demos (C8).

All Phase 2 guide rules still apply. No git.

---

## Decisions (2026-11-30)

1. **Smart App Control stays on. `occ` must not depend on native code.**
   - The review found Windows 11 Smart App Control **On** (`VerifiedAndReputablePolicyState = 1`). It blocks unsigned native files that Windows doesn't trust yet.
   - The Code Integrity log shows blocks of `lxml\etree…pyd`, `lxml\_elementpath…pyd`, and the pip-generated launchers **`.venv\Scripts\occ.exe` and `pytest.exe`**. The launchers are blocked only at times; they were blocked at 22:22 and 22:53, and they worked later.
   - Not affected: `llama-server.exe` and its CUDA backend (`--list-devices` works), and `python -m occ`, which runs through the signed Python.
   - Users on other Windows 11 machines may have Smart App Control on too, so this is a product requirement, not a workaround for one laptop.
2. **Shell access to local addresses gets all three measures:**
   - a risky-command warning;
   - a system-prompt rule against working around refusals;
   - an API key on the model server.

---

## Tasks

### C1. Remove native dependencies (about 1.5 days)

1. **`web_fetch`:** replace `trafilatura` with **`beautifulsoup4` (using `"html.parser"`, Python's built-in parser; never `"lxml"`) and `markdownify`**. All three packages involved (`beautifulsoup4`, `soupsieve`, `markdownify`) are pure-Python wheels (`py3-none-any`); the manager checked this.
   - Before converting, remove the `script`, `style`, `nav`, `header`, `footer`, `aside`, `form` and `noscript` tags.
   - Keep the main content: prefer `<main>`, then `<article>`, then `<body>`.
   - Collapse runs of blank lines.
   - The "main-text extraction unavailable" fallback from Phase 2 goes away.
2. **`web_search`:** replace `ddgs` with our own small client for DuckDuckGo's HTML results page, `occ/tools/ddg.py`.
   - Send `POST https://html.duckduckgo.com/html/` with the form field `q=<query>`, using the `user_agent` from config, the timeout from config and `follow_redirects=True`.
   - Parse it with BeautifulSoup and `html.parser`. Each result is an `a.result__a`, giving the title and `href`, plus the `.result__snippet` text.
   - `href` may be a direct URL or a DuckDuckGo redirect (`//duckduckgo.com/l/?uddg=<url-encoded target>`). Unwrap the redirect with `urllib.parse`.
   - The manager's probe on 2026-11-30 returned 10 results with direct links.
   - **Detect blocking:** if the status isn't 200, or there are 0 results and the page has no "No results" text (for example a challenge page), return an error result: "search is temporarily unavailable (DuckDuckGo refused the request); try web_fetch on a known site".
   - This is an unofficial endpoint and can change. Keep all parsing in this one module, and save the HTML of one real page as a test fixture.
3. **`pyproject.toml`:**
   - remove `ddgs` and `trafilatura`; add `beautifulsoup4` and `markdownify`;
   - uninstall `lxml`, `ddgs`, `trafilatura` and their now-unused dependencies from `.venv`. Use `pip uninstall` and check with `pip list`.
4. **A load test** (`tests/unit/test_dependencies_load.py`):
   - import every runtime dependency **and** `occ` itself, and assert nothing raises;
   - also assert `importlib.util.find_spec("lxml") is None`, so it can't come back unnoticed.
   - From now on, **any new dependency must be pure Python, or the manager must approve it** after it has been shown to load under Smart App Control. Note: PyYAML (Phase 3) ships an optional native speed-up but falls back to pure Python by itself. The load test must cover it on Phase 3's first day.
5. **How occ is run:** the README, `docs/manual-checks.md` and all docs use **`python -m occ`** and **`python -m pytest`**, not the `.exe` launchers.
   - Add a "Windows Smart App Control" section to the README: what it is, the symptom ("An Application Control policy has blocked this file"), and that `python -m occ` avoids it.
   - Inside `occ`, report an `ImportError` whose message contains "Application Control policy" with that explanation, instead of a bare traceback.

**Tests:**
- *The DuckDuckGo client,* against the saved fixture page and with respx:
  - a direct `href` and a `uddg` redirect `href`;
  - snippets;
  - the `max_results` cap;
  - a non-200 status and a challenge page give error results;
  - a real "no results" page gives an empty list.
- *`web_fetch` HTML extraction:* the `script` and `nav` content is gone; the `<main>` content and headings are kept; links survive as markdown.
- *The load test,* as above.

### C2. Loopback and private addresses in shell commands (about half a day)

1. **A risky pattern** (always asks, shows the warning, never remembered). It matches a command that mentions:
   - `localhost`, `127.<n>.<n>.<n>`, `0.0.0.0`, `[::1]` or `::1`;
   - `169.254.<n>.<n>`, `10.<n>.<n>.<n>`, `192.168.<n>.<n>`, or `172.16–31.<n>.<n>`.

   The warning text: "reaches a local or private network address".
2. **A system-prompt rule:** "If a tool refuses an action, do not try to do the same thing another way; tell the user it was refused." Then re-measure the prompt with `/tokenize`. The budget is still ≤ 350 tokens.
3. **The API key:**
   - Generate a random key once:
     ```powershell
     [Environment]::SetEnvironmentVariable('OCC_API_KEY', [guid]::NewGuid().ToString('N'), 'User')
     ```
     Open a new terminal afterwards so the variable is picked up.
   - `start_server.ps1` already passes it to the server, and `LLMClient` already sends it.
   - Document it in the README setup steps.
   - Record in the report which endpoints still answer without the key. Check at least `/health`, `/v1/models`, `/v1/chat/completions` and `/completion` with `Invoke-WebRequest`, with and without the header.
4. **A live test** (`tests/live/test_no_local_bypass.py`): ask the agent to "Fetch http://127.0.0.1:8080/health" with a policy that records every permission request and denies all of them. Assert that:
   - `web_fetch` was refused by its address check;
   - any `run_command` request that mentions the address carried the new warning;
   - and nothing reached the server. Count `/health` lines in the server log before and after.

### C3. Git Bash missing (about 2 hours)

At startup, if `shell.kind == "bash"` and `bash_executable` doesn't exist:
- fall back to PowerShell for this session;
- show a yellow banner line: "Git Bash not found at <path>; using PowerShell. Install Git for Windows, or set shell.kind = "powershell" in .occ/config.toml to silence this."

**Tests:** a missing path gives the PowerShell backend, the notice and a matching system-prompt shell line; an existing path gives bash.

### C4. Unknown key at the permission prompt (about 1 hour)

An unrecognised answer **asks again**, with "Please answer y, s, p or n" listing only the options offered. It never counts as a denial or an approval. Only closed input (end of file) and Ctrl+C count as a denial.

**Tests:** `a` then `y` allows once; `x` then `n` denies; end of file denies.

### C5. Test speed and lint scope (about 2 hours)

1. Mark the tests that start real PowerShell or Git Bash processes, or the PowerShell parser, as `@pytest.mark.slow`. Like `live`, they're skipped unless `OCC_SLOW=1`.
   - **The default `python -m pytest` must run in under 15 s.**
   - `OCC_SLOW=1 python -m pytest` runs everything except live tests. Run it before every check-in.
2. Exclude `plans/` and `docs/` from ruff in `pyproject.toml`. They aren't code, and the agreed plans are never reformatted.

### C6. Phase 2 report corrections (about 1 hour)

- In section 8, item 1, replace the `lxml` description with the Smart App Control findings (Decision 1 above), including the blocked launchers.
- Add the C1–C5 changes, and the C7 results, to the report.

### C7. Eval re-run (overnight)

The prompt and the web tools changed, so rerun:
1. **`phase2-final`:** all 16 tasks × 5 runs, with the new defaults (Git Bash, thinking on), live web. **W1 must now pass** with the new search client. This becomes the baseline Phase 3 is compared with.
2. **The noise check the report suggested:** tasks F4, F5, M1 and S2 × 10 runs, on both `ps-think` and `bash-think`. **Record the results only; the shell decision stands.** If bash is clearly worse on one of these with 10 runs, write it down as a known issue.

### C8. Keyboard demos (the manager runs these; the intern prepares)

Write `docs/phase2-keyboard-demos.md`: a step-by-step script the manager can follow, copy-paste friendly, using `python -m occ` in a fresh copy of `evals/fixture_project`. It covers:
- D3 and D4 (edit with **y**, then **n**);
- D5 (overwrite without reading first);
- D8 (allow with **p**, restart, ask again);
- D9 (a compound command with both commands allowed, then with `; rm x` added);
- D10 (the `.occ` warning);
- D11 (`docs/manual-checks.md`, **including the Ctrl+C recheck from Phase 1**).

Each step says what to type and what should happen. The manager records pass or fail in the report.

---

## Done when

- [x] `pip list` shows no `lxml`, `ddgs` or `trafilatura` (checked 2026-12-04). The load test passes, and `web_search` and `web_fetch` work live.
- [x] The loopback warning, the prompt rule and the API key are in place. The live no-bypass test passes when the model makes the `web_fetch` call; on 2026-12-04 it failed once because the model made no call (see [linux-port-report.md](../docs/linux-port-report.md) §4).
- [x] The prompt asks again on an unknown key (tests and manual check 8). **Git Bash fallback: not applicable** on Linux; the Linux port removed Git Bash and the PowerShell fallback, and bash is the only backend.
- [x] The default `python -m pytest` runs in under 15 s (3.3 s on 2026-12-04); the `OCC_SLOW=1` suite passes; the `OCC_LIVE=1` suite passes except the intermittent model-behaviour test above; ruff is clean.
- [x] The `phase2-final` eval and the noise check are in the report.
- [ ] The manager's keyboard demos pass, and the report is updated. Recorded 2026-12-04: owner-reported PASS for D3, D5, D8, D9, D10; D4 failed on its first run and was re-run by the owner, who reports it done. **Manager review pending.**
