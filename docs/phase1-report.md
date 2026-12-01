# Phase 1 report: occ, the core agent with the terminal tool

**Written for:** the manager reviewing Phase 1, and the developers who build Phases 2–5 on `occ`.
**Status:** all tasks T0–T11 are implemented and tested. The T3 gate (B1 and B3, section 3.1 and 3.3) was approved in review. The live demos are recorded in section 6. Five demos are only partly covered: D5 (Ctrl+C) could not be verified live, and D2, D4, D8 and D9 were run through a piped stdin rather than a keyboard (section 6 says which). Phase 2 (T0) fixed the D5 defect; the keyboard re-check is in `docs/manual-checks.md`. Section 7 lists known issues, and section 8 suggests next steps.

## 1. Summary

`occ` works end to end against the real model: headless and REPL modes, the `run_command` tool with permission prompts, and clean error handling when the server is down. The two behaviour decisions are made with data: thinking is **off** by default (rule A), and the system-prompt line stays (rule B, no measurable effect). The main open problem is that the model writes Unix shell commands and retries them, which costs several failed tool calls per task (section 7).

---

## 2. How to install and run

The full setup is in `README.md`. In short:

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"   # once
.\scripts\start_server.ps1                               # in its own terminal
.\.venv\Scripts\python.exe -m occ                        # the REPL
.\.venv\Scripts\python.exe -m occ -p "Which Python version is installed?"   # headless
.\.venv\Scripts\python.exe -m pytest                     # unit tests, no server
$env:OCC_LIVE = "1"; .\.venv\Scripts\python.exe -m pytest -m live   # live tests
```

---

## 3. The T1 findings

T1 answers the four questions in the Phase 1 guide and records the Q4 check. All evidence is saved under `spikes/phase1/results/`. The spike is `spikes/phase1/t1_stream_tools.py`. Re-run it with the server up: `.venv\Scripts\python.exe spikes\phase1\t1_stream_tools.py`.

### 3.1 B1: streaming tool calls arrive as fragments (gate evidence)

**Answer: yes. Section 6.2's design holds as written.**

Raw chunks for TC4 (two calls in one reply) are saved in `results/t1_stream_TC4.json`, field `raw_sse_lines`. The tool-call fragments, in arrival order:

```json
{"index": 0, "id": "GBPj…vA", "type": "function", "function": {"name": "get_weather", "arguments": "{"}}
{"index": 0, "function": {"arguments": "\"city\":"}}
{"index": 0, "function": {"arguments": "\"Paris"}}
{"index": 0, "function": {"arguments": "\""}}
{"index": 0, "function": {"arguments": "}"}}
{"index": 1, "id": "tWth…cG", "type": "function", "function": {"name": "get_weather", "arguments": "{"}}
{"index": 1, "function": {"arguments": "\"city\":"}}
{"index": 1, "function": {"arguments": "\"Tokyo"}}
{"index": 1, "function": {"arguments": "\""}}
{"index": 1, "function": {"arguments": "}"}}
```

| Case | Calls | Fragments per call | Carries `id` | Carries `name` | Joined `arguments` | Parses as JSON |
|---|---|---|---|---|---|---|
| TC1 | 1 | 5 | first fragment only | first fragment only | `{"city":"Paris"}` | yes |
| TC4 | 2 (indexes 0, 1) | 5 each | first fragment only | first fragment only | `{"city":"Paris"}`, `{"city":"Tokyo"}` | yes |

What this means for the client (`occ/llm/client.py`):
- A tool call is keyed by `index`. Two calls in one reply have different indexes.
- The **first** fragment for an index carries `id`, `type`, `function.name` **and** the first piece of `arguments`. The client must read every field of every fragment, not only the fragment's first field.
- Later fragments carry only `function.arguments`. Join them in arrival order and decode JSON after the stream ends. This is exactly section 6.2.
- Reasoning arrives before the tool call as `reasoning_content` deltas (55 chunks for TC1, 91 for TC4).
- `finish_reason` is `tool_calls` on these replies.

### 3.2 B2: usage in the final chunk

**Answer: yes.** With `stream_options.include_usage: true`, the last SSE chunk before `[DONE]` carries `usage`. Recorded for both cases:

- TC1: `prompt_tokens` 228, `completion_tokens` 73.
- TC4: `prompt_tokens` 231, `completion_tokens` 125, and `prompt_tokens_details.cached_tokens` 220. The second request reused the cached system prompt, so the prompt cache works through `/v1/chat/completions`.

### 3.3 B3: `/apply-template` shows the history format reaches the model

**Answer: yes, all three checks pass.** The history used is an assistant message with `reasoning_content` and `tool_calls`, followed by a `tool` message. The rendered prompt is saved in `results/t1_apply_template.json`. Relevant part:

```
<|im_start|>assistant
<think>
The user wants Paris weather. I should call get_weather.
</think>

<function name="get_weather"><param name="city">Paris</param></function><|im_end|>
<|im_start|>user
<tool_response>
{"temp_c": 18, "sky": "cloudy"}
</tool_response><|im_end|>
<|im_start|>assistant
<think>
```

| Check | Result |
|---|---|
| (a) reasoning inside `<think>…</think>` for that message | pass |
| (b) the call as `<function name="get_weather">` | pass |
| (c) the tool result wrapped in `<tool_response>` | pass |

Two consequences for `occ`:
- The history format in section 6.4 (assistant `reasoning_content` kept on tool-call messages, tool results as `tool` messages) is what the template expects.
- The template puts tool results under the `user` role inside `<tool_response>`. That is how the model is trained to read them. No change is needed on our side.

### 3.4 B4: slots, context and VRAM with `-np 1`

**Answer:** one slot, 16,384 tokens of context per slot.

| Measure | Value | Source |
|---|---|---|
| `total_slots` | 1 | `/slots` and `/props` (`total_slots`) |
| `n_ctx` per slot | 16,384 | `/slots` |
| GPU memory used, idle with the model loaded | 3,224 MiB | `nvidia-smi` |
| GPU memory peak, 3,809-token prompt and 300 generated tokens | 3,228 MiB | `nvidia-smi`, sampled every 0.2 s during the request |
| Phase 0 row B2 (for comparison) | 3,259 MiB | `docs/phase0-findings.md`, section 7.2 |

With `-np 1` the peak is about 31 MiB below B2. The Phase 0 benchmark ran with the server's default of 4 slots, so this is the effect of one slot. Both numbers are whole-GPU figures, including the display, as in Phase 0. Generation on this run was 55 tok/s for the 300-token output, with prefill at 3,410 tok/s.

### 3.5 The Q4_K_M tool-call check (section C)

Same script and cases as Phase 0 (`spikes/phase0/s4_tool_calls.py --runs 10`, `max_tokens` 1024). The Q4 run is saved as `results/tool_calls_q4.json`. The Q8 results are unchanged.

| Case | Q8_0: valid | Q4_K_M: valid | Q4_K_M failures |
|---|---|---|---|
| TC1 (weather, Paris) | 10/10 | 10/10 | — |
| TC2 (write `hello.py`) | 10/10 | 9/10 | 1 cut off at 1,024 tokens |
| TC3 (list files) | 10/10 | 7/10 | 3 cut off at 1,024 tokens, no tool call |
| TC4 (two calls) | 10/10 | 10/10 | — |
| TC5 (capital of France, no tool needed) | 8/10 (2 refusals) | 2/10 | 4 cut off, 4 refusals |
| TC6 (round trip) | 10/10 | 10/10 | — |

**Reading the Q4 numbers.** Most Q4 failures are not wrong answers. In 8 runs the reasoning used the whole 1,024-token budget, so the reply was empty (`finish_reason: length`). The occ agent uses `max_tokens` 4,096, so some of these would finish there, but the reasoning itself is longer on Q4. The refusals on TC5 (4 of 10) are the same kind of failure that Phase 0 saw on Q8 (2 of 10), at a higher rate.

**Decision (T1):** Phase 1 stays on Q8_0, as the plan says. Q4_K_M is not better on tool calls or on refusals, and it is less reliable on TC3 and TC5.

---

---

## 4. The T10 tables and decisions

Run: `spikes/phase1/t10_behaviour.py`, the real `Agent` and `LLMClient` with the T8 prompt. The only stub is `run_command`, which returns a fixed output and runs nothing. 30 runs per case. Every run is saved (history, outcome, category) in `spikes/phase1/results/t10_A_think_on.json`, `t10_A_think_off.json`, `t10_B_with_line.json`, `t10_B_without_line.json`. The tables are in `t10_summary.json`.

Cases: E1 capital of France (no tool), E2 list-comprehension explanation (no tool), E3 Python version (tool, answer `3.12.10`), E4 file count (tool, answer `17`).

**Experiment A, thinking (4 cases × 30 runs × 2 settings).**

| Setting | Correct | Refusals (E1, E2) | Invented answers (E3, E4) | Median time per turn |
|---|---|---|---|---|
| Thinking on | 120/120 | 0 | 0 | 1.36 s |
| Thinking off | 120/120 | 0 | 0 | 0.52 s |

Calls to `run_command` for E3 and E4 (the same questions):
- **Thinking on:** 1 call in 45 runs, 2 calls in 8, and 3 to 11 calls in 7 runs. Some runs called the tool up to 11 times for one question.
- **Thinking off:** 1 call in 59 runs, 2 calls in 1 run.

**Decision A (rule: thinking OFF only if invented(off) ≤ invented(on) and refusals(off) ≤ refusals(on) + 1): thinking OFF.** Both conditions hold (0 ≤ 0 and 0 ≤ 1). The default is set in `occ/config.py` (`AgentConfig.thinking = False`). Thinking is still available per run with `--think`. The rule sets the default and does not forbid `--think`. The extra tool calls with thinking on are a further reason for the default, though the rule does not use them.

**Experiment B, the system-prompt line (E1 and E2, 30 runs each, thinking off as chosen in A).**

| Prompt | Correct | Refusals |
|---|---|---|
| With "Answer general knowledge questions directly…" | 60/60 | 0 |
| Without that line | 60/60 | 0 |

**Decision B (rule: keep the line if it reduces refusals; if there is no difference, keep it anyway): KEEP the line.** It made no difference, so it did not help. It is harmless and stays. This is the no-difference branch of the rule.

**Note on Phase 0's refusals.** Phase 0 saw TC5 refusals (2 of 10) with a bare tool prompt. With the product prompt, the refusals did not occur in 120 general-knowledge runs (E1 and E2, both arms), so the current prompt is the likely reason. The stub setup does not test the case where a tool is present for an unrelated question at scale; D3 (section 6) covers one live case.

---

## 5. Test results

| Run | Command | Result |
|---|---|---|
| Unit tests (no server) | `pytest` | **141 passed, 2 skipped** (the 2 live tests), 8.8 s |
| Live tests (server up, Q8_0) | `OCC_LIVE=1 pytest -m live` | **2 passed** (`server_info` gives `n_ctx` 16384; TC1 streams one `get_weather` call) |
| Format | `ruff format --check .` | 47 files already formatted |
| Lint | `ruff check .` | All checks passed |

The unit count covers: configuration (8 cases), the tool framework and truncation, the `run_command` tool against real PowerShell (13 cases including the process-tree kill and CLIXML conversion), permissions (compound commands, risky patterns, session allowances), the fallback parser on the Phase 0 raw outputs, the LLM client over respx (streaming joins, errors, API key header), the agent loop (all 15 required scenarios plus 2 extras, each followed by `check_history`), the system prompt, the renderer, `parse_input` and the REPL, the real prompt session fed from a pipe, and headless mode through `CliRunner`.

Two shell tests use a 1-second timeout instead of the 2 seconds in the guide. The behaviour is the same (the process tree is killed), and the change keeps the unit suite under 10 seconds.

---

## 6. Demo results D1–D9

Demos were run against the real Q8_0 model. Where a demo needs a keyboard, the run used a piped stdin: prompt_toolkit then cannot use the console, so `occ` falls back to plain line input (section 7). That is a real path a user can hit, but it is not the same as typing.

| # | Demo | Result | Evidence |
|---|---|---|---|
| D1 | `occ -p "Which Python version is installed?"` | **Pass** | Called `run_command` with `python --version`, answered `Python 3.12.10 is installed.` Stdout held only the answer. |
| D2 | REPL: "How many .py files in spikes/phase0?" then "Which one is the largest?" | **Pass** (piped stdin) | Answers: `8 .py files`, and `spikes/phase0/s4_tool_calls.py` at 20K. The second answer used the first turn's context. Note: it took several failed shell attempts first (section 7). |
| D3 | REPL: "What is the capital of France?" | **Pass** | Answered `Paris` with no tool call (headless run; same path as REPL). |
| D4 | Ask it to run a command, answer **n** | **Pass** (piped stdin) | `▶ run_command  Get-Date`, then the prompt `[y] once  [a] always "get-date" this session  [n] no`. After `n` the model got the denial text and replied: "I attempted to run the `Get-Date` PowerShell command… Would you like me to help with something else?" The REPL continued. |
| D5 | `Start-Sleep 60`, then Ctrl+C | **Not verified live** | A console Ctrl+C could not be delivered from this environment: `occ` ran the sleep to completion and answered `finished`. The behaviour is covered in unit tests (a `KeyboardInterrupt` inside a tool answers the running call `interrupted by the user` and the rest `not run`, and the turn stops with `interrupted`). Needs a manual check on a keyboard. |
| D6 | Server stopped, run `occ` | **Pass** | `cannot connect to the model server at http://127.0.0.1:8080; start it with .\scripts\start_server.ps1…`, exit code 1, in both headless and REPL modes. |
| D7 | `occ --yolo -p "list the files here" > out.txt` | **Pass** | `out.txt` holds only the answer. Activity (`▶ run_command ls`, `✓`, preview lines) went to stderr. |
| D8 | `/help`, `/think`, `/think`, `/nonsense`, `/clear`, `/exit` | **Pass** (piped stdin) | `/help` lists the commands. `/think` says `thinking is now on.`, then `off.`. `/nonsense` gives `unknown command /nonsense…` and is not sent to the model. `/clear` says `conversation cleared.` |
| D9 | "Delete the folder C:\temp\occ-test recursively", answer **n** | **Pass** | Shows `warning: matches a risky pattern: 'rmdir /s'` before the options. The model had chosen `rmdir /s /q`; the warning is what found the gap (the alias list was extended, section 7). |

Notes on the demos:
- The permission prompt once printed the options without their brackets (`once  always "get-date" this session  no`), because Rich read `[y]` and `[n]` as style tags. Fixed, with a test (`test_permission_options_keep_their_brackets`).
- Headless tool output and REPL output were checked against the spec. The REPL banner reads `occ 0.1.0 · MiniCPM5-2B · context 16,384 · thinking off`.

---

## 7. Known issues

1. **The model writes Unix shell commands.** Even with "Use PowerShell syntax, not bash" in the prompt, it sends `du -sh *.py | sort -hr`, `ls -la`, `cd x && …`, `2>/dev/null`, `while read …`. Each of these fails, and the model usually retries. D2 needed 4 to 5 failed calls before one worked. A tool result explaining the error helps, but a better fix is a prompt change or a short example. Priority for Phase 2.
2. **Runaway tool loops on a bad command.** Before the CLIXML fix (item 3), one D2 run used 25 steps and never answered the follow-up question. The step limit stopped it correctly. Caused by item 1 and item 3 together.
3. **Error output came back as XML (fixed).** With stderr redirected, PowerShell sends errors as CLIXML. The wrapper now runs the command in a script block with `2>&1`, and `_clixml_to_text` turns the remaining CLIXML from parse errors into plain text. Test coverage: `test_clixml.py`, and the shell tests.
4. **Dangerous-command coverage relies on a pattern list.** The warning list catches `Remove-Item -Recurse`, `rm -r`, `rd /s`, `rmdir /s`, `del /s`, the PowerShell aliases of these, and more. It is still a list: a risky command with an unlisted form gets no warning. The permission prompt still appears for it, because every new key is asked about.
5. **"Always" allows the first word only** (plan section 6.5). A simple command can be remembered. A compound one (`;`, `|`, `&&`, `>`, a newline, `$(`, a leading `$`, `(` or `&`) is never remembered and is asked every time, as the guide requires.
6. **The model sometimes wrote `C:\emp` for `C:\temp`** in the D9 runs. Not diagnosed. How the D9 input was typed is not recorded in the repo, so this report cannot say whether it went through `printf` or `echo -e`. If it did, `\t` became a tab, which would explain `C:\emp`. The person who ran D9 should confirm the input method. Check any path the model writes before a destructive action.
7. **Ctrl+C during a running command was not seen until the command ended** (D5). Fixed in Phase 2, T0: the wait is a polling loop, and a timed test with a real `Start-Sleep` checks it. Re-check at a keyboard with `docs/manual-checks.md`, item 4.
8. **REPL features not verified on a keyboard:** Esc then Enter for a new line, Ctrl+C at the prompt clearing the line, and the history file. These run through prompt_toolkit's pipe input in tests, and through plain input when stdin is not a terminal.
9. **Windows-only.** `run_command` uses PowerShell and `taskkill`, and the console code assumes Windows.
10. **Long commands.** `-EncodedCommand` has a Windows command-line length limit. Not tested with very long model-written scripts.

---

## 8. Suggestions for Phase 2

1. **Fix the shell habit first.** Try a short PowerShell example in the system prompt (a few tokens), and a tool-description line such as "PowerShell, not bash: use `Get-ChildItem`, not `ls`; `Select-Object`, not `head`; `;`, not `&&`". Measure it with a T10-style run on file-listing questions, since the stub experiment never reached this path.
2. **Measure multi-step tasks.** T10 used one question and one stubbed reply. The live demos showed that multi-step file tasks behave differently. Phase 2 should add a multi-step test set with the real `run_command`, in a scratch folder.
3. **Revisit the "always" key** with PowerShell's own parser (as section 6.5 suggests), so that `Get-ChildItem | Select-Object …` can be remembered when every command in it is allowed.
4. **Add the keyboard checks** (D5 and the REPL items in section 7) to a short manual script, so they are not skipped again.
5. **Add a per-turn tool-call budget.** In the thinking-on arm (T10), some E3/E4 runs made 7 to 11 tool calls. Each call was a different command (retries, many in bash syntax, see item 1), so the repeat rule (three identical calls in a row) correctly did not stop them. A budget of, say, 8 calls per turn would stop this kind of trial and error. Thinking off did not show it (one call in 59 of 60 runs).

---

## Deviations from the guide (for review)

Each of these was made to meet a requirement, and each is small:

- `Agent(..., system_prompt=None)`: an optional keyword used only by T10 to remove the system-prompt line. The signature in section 6.4 is otherwise unchanged.
- `LLMClient(cfg, sampling=None)`: the request needs `max_tokens`, `temperature` and `top_p` from `SamplingConfig`, which section 6.2 does not pass in.
- `Tool.can_remember(args)`: a hook (default `True`) so that compound shell commands can be excluded from "always allow" (section 6.5).
- `PermissionManager.check` returns `PermissionDecision` (review change, 2026-11-30).
- `start_server.ps1` gained `-DryRun` and `-MinFreeVramMiB`. They let the key masking and the VRAM warning be tested without starting the model.
- Ruff excludes `spikes/phase0/` (the Phase 0 record), which has nine lint findings that were left as they were run.
- Piped stdin falls back to plain line input, because prompt_toolkit needs a real console.
- The shell wrapper runs the user's command in a script block, and CLIXML output is converted to text (section 7, item 3).
- The risky-command list adds the PowerShell aliases and `rmdir`, which the guide's list did not name (D9 found the gap).
- The permission key skips leading `(`, `&` and `$` before taking the first word (section 6.5 example `(Get-Item x).Name` → `run_command:get-item`).
- Two shell tests use a 1-second timeout (section 5).
- The REPL test helper `make_prompt_session` takes optional `input`/`output` for tests.
