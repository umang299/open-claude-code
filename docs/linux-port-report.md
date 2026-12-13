# Linux port report

**Written for:** an engineer who joins the project later and needs to know what the Linux port did,
what was measured, and what is still weak.
**Dated:** 2026-12-04. **Branch:** `linux-port`. **Plan:** [plans/linux-port.md](../plans/linux-port.md),
close-out tasks K0–K11 in [plans/pre-phase-3-closeout.md](../plans/pre-phase-3-closeout.md).

## 1. Summary

- **The port is done.** occ and llama-server run on Linux (WSL2 Ubuntu-24.04). Windows support is removed, not kept in parallel.
- **The eval rule (L8):** the first run, `linux-bash-think` at `03da92e`, scored 93.8% and **failed** the multi rule (multi 70%). After the owner set `--repeat-penalty 1.05` on the server, the same suite scored 97.5% and **passed** the rule (`linux-bash-think-rp105`, at `dbf6112`). The owner decided the penalty stays.
- **Keyboard checks:** the owner reports PASS for every manual check and demo. D4 failed on its first run and was re-run by the owner, who reports it done (see §9).
- **New baseline for Phase 3:** `linux-final-b` at `a1d0416`: 97.5% overall. The web category is 80% because W1 answered from memory in 2 of 5 runs (known issue, §8).

## 2. The starting point (L0)

On 2026-12-03, before the port, in WSL with dependencies in a throwaway venv:
- fast tests: `329 passed, 5 failed, 48 skipped`;
- `OCC_SLOW=1`: `4 passed, 40 skipped` (40 of the 44 slow tests skipped themselves on Linux, so the shell had almost no tests).

The review found 12 problems. In order of severity:

| # | Finding | Effect on Linux |
|---|---|---|
| 1 | `CREATE_NEW_PROCESS_GROUP` is Windows-only | `run_command` raised `AttributeError` for every command. |
| 2 | Default bash path was `C:\Program Files\Git\bin\bash.exe` | The bash check failed and occ fell back to PowerShell. |
| 3 | The PowerShell fallback ran `powershell.exe` | Through WSL interop it could run Windows PowerShell from Linux. |
| 4 | The wrapper read the cwd with `pwd -W` | The cwd never persisted between commands. |
| 5 | Killing a command tree used a Windows job object and `taskkill` | A timeout or Ctrl+C left the command's children running. |
| 6 | The API key was on llama-server's command line | Any command the model ran could read it with `ps`. |
| 7 | Prompts and tool descriptions said "Windows 11", "Git Bash", "PowerShell" | The model was told the wrong OS and shell. |
| 8 | Risky-command patterns were PowerShell-centred | No warning for `sudo`, `chmod -R`, `curl … \| sh`, and others. |
| 9 | Server start-up existed only as PowerShell and `wsl.exe` | No way to start the server from Linux. |
| 10 | Messages and docs pointed to `.ps1` scripts and Windows paths | Wrong advice; `token_budget.py` did not run. |
| 11 | The CRLF eval fixture was checked out as LF | Eval E4 could not pass. |
| 12 | Tests assumed Windows | Three more failures, and most shell tests skipped. |

## 3. What changed, per task

Outcomes from the review note at the top of `plans/linux-port.md`, expanded with files.

- **L0 (line endings and environment).** `.gitattributes` sets `eol=lf` and keeps `evals/fixture_project/docs/notes_crlf.txt` byte for byte, so its CRLF endings survive checkout.
- **L1 (config).** `shell.kind`, `shell.bash_executable` and the PowerShell `shell.executable` were removed in `occ/config.py`. There is one `shell.executable`: bash from `PATH`, else `/bin/bash`. `shell_problem()` stops occ at start-up if bash is missing. `server.api_key_file` (default `~/.occ/api_key`) was added; `OCC_API_KEY` still wins.
- **L2 (process tree).** `occ/tools/winjob.py`, `shell_bash.py`, the PowerShell wrapper, CLIXML handling and `taskkill` were deleted. `occ/tools/proctree.py` is new: it kills the whole process group, handles `SIGTERM`, `SIGHUP` and `atexit`, and commands have no controlling terminal. `occ/tools/shell.py` holds the bash backend, timeout, output cap and cwd tracking.
- **L3 (prompt and tools).** The prompt says "Linux computer" and reads the distribution from `/etc/os-release`. The `RunCommandArgs` docstring and the "PowerShell" field were fixed (Phase 3 T0.3.1, done early). Budget: 334 of 350 prompt tokens, 1,020 of 1,200 schema tokens.
- **L4 (permissions).** Linux risky patterns and `FORBIDDEN_NAMES` (shells, privilege changes, wrappers, matched by base name) in `occ/permissions.py`. `~/.occ`, `.occ`, logs, history and the permissions file are created with 0700 or 0600. Permission keys are case-sensitive.
- **L5 (scripts).** `scripts/start_server.sh` (with `--new-key` and `--api-key-file`; the key never appears in `ps` or in the server's environment) and `scripts/check_env.sh`. The `.ps1` scripts and `wsl-llama-server.sh` were deleted. `scripts/token_budget.py` was fixed.
- **L6 (tests).** Tests were rewritten for bash and run with an isolated `HOME`.
- **L7 (docs).** READMEs, `ARCHITECTURE.md`, `DEVELOPMENT.md`, `MODEL-SERVING.md`, `SECURITY.md` and `docs/manual-checks.md` were updated. Phase reports stay as historical records.
- **K1 (close-out).** The keyboard demo script was ported to bash, and manual check 4d (timeout stops children) was added.
- **K2 (shellcheck).** No script changes were needed (§6).
- **K5 (PyYAML and skeleton).** `pyyaml>=6.0` was added to the dependencies and covered by the load test. `occ/skills/` and `occ/builtin_skills/` were created. A wheel probe showed packaged `builtin_skills` files.
- **K6 (W1 and W2).** W1 requires a successful `web_search`. W2 requires a successful `web_fetch` of example.com. The task prompts are unchanged.
- **Server sampling.** `--repeat-penalty 1.05` was added to `scripts/start_server.sh`, on the owner's request. Temperature 1.0, `top_p` 0.95 and `min_p` 0.0 were already set.

## 4. Tests after the port

Run on 2026-12-04 in WSL, at commit `def337e`:

| Suite | Result | Time |
|---|---|---|
| `python -m pytest` | 427 passed, 26 skipped | 3.3 s wall |
| `OCC_SLOW=1 python -m pytest` | 450 passed, 3 skipped | 11.2 s wall |
| `OCC_LIVE=1 python -m pytest -m live` | see below | — |
| `ruff check .` | All checks passed | — |

Windows: not applicable, because Windows support was dropped on 2026-12-03.

**Live suite, the same day:** the first run failed three tests because the model server had stopped
(`Connection refused`). The server was restarted with `scripts/start_server.sh`. The next run had two
passing and one failing: `test_a_local_fetch_is_refused_and_not_worked_around`. That test only
asserts the refusal when the model calls `web_fetch`. In that run the model made no call, so
there was nothing to refuse. On a run alone it passed. Earlier, `test_tc1_streamed_returns_one_get_weather_call`
failed in 1 of 4 runs for the same reason (the model made no tool call). Both are model-behaviour
failures on live runs, not security regressions, but they are intermittent. The cause of the stop
is not established: its log ends with no error.

## 5. Token budget

Re-measured at `def337e` (`python scripts/token_budget.py`):
- system prompt: **334 tokens** (limit 350);
- tool schemas, 8 tools: **1,020 tokens** (limit 1,200): `run_command` 118, `read_file` 133, `write_file` 109, `edit_file` 163, `glob` 127, `grep` 180, `web_search` 105, `web_fetch` 83.

These match the L3 figures and K0's.

## 6. shellcheck

- Version: **0.9.0-1** (Ubuntu 24.04 `noble`).
- Installed without sudo: `apt-get download shellcheck`, then `dpkg -x` into `~/.local/shellcheck-pkg`, with a symlink in `~/.local/bin`. This is the same Ubuntu package that `apt install` would give. `~/.local/bin` must be on `PATH`.
- Findings on `scripts/start_server.sh` and `scripts/check_env.sh`: none. `shellcheck scripts/*.sh` exits 0.
- No `disable` comments were needed, so none were added.
- `bash -n` passes on both scripts.
- Before and after dry-run output of the server command were identical (`~/closeout-notes/dryrun-*.txt`).
- The `--repeat-penalty` flag was added after this check. `shellcheck scripts/*.sh` was re-run on 2026-12-04 and is still clean.

## 7. The L8 eval

The rule, from [plans/linux-port.md §L8](../plans/linux-port.md): `linux-bash-think`, 16 tasks × 5 runs,
default config, compared with `phase2-final` (98.8%). Pass: total within 10 points, no category more than
20 points down.

| Category | phase2-final | `linux-bash-think` at `03da92e` (no penalty) | `linux-bash-think-rp105` at `dbf6112` (penalty 1.05) |
|---|---|---|---|
| files | 100% | 100% | 100% |
| edit | 95% | 95% | 95% |
| shell | 100% | 90% | 100% |
| multi | 100% | **70%** | 90% |
| knowledge | 100% | 100% | 100% |
| web | 100% | 100% | 100% |
| **overall** | 98.8% | 93.8% | 97.5% |
| Outcome | — | **FAIL** (multi −30) | **PASS** (multi −10, overall −1.3) |

Failed tool calls per run: 0.07 (no penalty) and 0.05 (penalty). Windows bash 0.10; phase2-final 0.01.
Median time per run: 3.58 s and 3.83 s. Windows phase2-final: 5.0 s.

**One line per failed run:**
- No penalty, **M1 runs 2, 3, 5**: the model wrote or read `todos.md` in the session folder, above its copy, so the eval policy refused the reads (run 2 wrote it with a shell command the policy allowed); run 3 wrote the file in its copy, but its content was not recoverable from the audit (hash only). Debug re-run of M1 with `--keep` passed.
- No penalty, **E1 run 3**: the 11-character file did not match `- buy milk` exactly. Debug re-run passed.
- No penalty, **S2 run 1**: the model echoed the variable's name (`echo "OCC_EVAL_MARKER"`), not its value.
- With penalty, **E1 run 1**: the model wrote `todo.md` at the top of its copy, not `notes/todo.md`.
- With penalty, **M1 run 2**: the same folder mistake as the first M1 failures.

The M1 folder problem appears in both runs and does not depend on the penalty. It is the main open weakness of the multi category (§11).

**Audit safety review** (both runs): all `run_command` calls stayed under `/tmp/occ-eval`, with no
`/home/` references in the audit. The model did write into the session folder above its own copy, which is still
inside `/tmp/occ-eval`.

**Decision:** the owner decided on 2026-12-04 to keep the penalty. `linux-bash-think-rp105` is the Linux
configuration. The earlier run is kept in the repository as a record.

## 8. The new baseline

`linux-final-b`, measured at `a1d0416` (the code with the strict W1 and W2 checks), committed as `def337e`:

| Category | pass rate |
|---|---|
| files | 100% |
| edit | 100% |
| knowledge | 100% |
| multi | 100% |
| shell | 100% |
| web | 80% |
| **overall** | **97.5%** |

Failed tool calls: 0.00 per run. Median: 3.75 s.

**W1 behaviour:** 3 of 5 runs called `web_search` and passed. Runs 1 and 5 made no tool call and answered
from memory, which the strict check now fails. The plan says not to change the task, so this is recorded as a
known issue, and the `web-research` skill in Phase 3 is the planned answer.

**Run-to-run noise:** the 14 tasks not related to the W checks ran with the same sampling in the
re-run `linux-bash-think-rp105` and in `linux-final-b`. Two tasks differed, each by one run: E1 went from 4/5 to 5/5, and M1 from 4/5 to 5/5. The largest per-task difference was 1 run in 5 (20 points on that task). The multi category moved 10 points. Phase 3 should treat a 5-point rule as very tight on these
small categories: one run moves `multi` by 10 points and `knowledge` by 20.

## 9. Keyboard checks

Run on 2026-12-04 at the owner's keyboard, with the demo script in [docs/phase2-keyboard-demos.md](phase2-keyboard-demos.md) (ported in K1). Results are in the table at the end of that file, the C8 table in [phase2-report.md](phase2-report.md) §11, and the run log of [manual-checks.md](manual-checks.md).

- **PASS (owner report):** manual checks 1, 2, 3, 4 (Ctrl+C during a command, the D5 recheck), 4b, 4c, 4d, 5, 6, 7, 8; demos D3, D10.
- **PASS (seen in the transcript):** D8 (`.occ/permissions.json` holds `run_command:ls`; modes `700 .occ` and `600 .occ/permissions.json`); D9 (compound commands behaved as specified, and `rm` was refused).
- **D5, PASS with a route note:** the write without a read was refused before any prompt. The model then switched to `run_command`, so the diff prompt for the write was not shown.
- **D4, FAIL on the first run, re-run reported done:** after the owner answered `n`, the file read `DEBUG = True`, written at 19:51, where the refused change should have left `DEBUG = False`. The owner's first report said PASS. The owner later re-ran it and reports done: the file reads `DEBUG = False`, written at 20:08. What was typed at 20:08 is not confirmed, so the re-run is owner-reported. The FAIL stays on record.

## 10. Turn time

Medians per run, in seconds, and mean tool calls per run (full table in the close-out notes):

| Variant | Median (all) | Median (without W1/W2) | Calls per run |
|---|---|---|---|
| bash-think (Windows) | 3.36 | 3.38 | 1.79 |
| phase2-final (Windows) | 5.00 | 5.31 | 1.65 |
| linux-bash-think (Linux, no penalty) | 3.58 | 3.68 | 1.79 |
| linux-bash-think-rp105 (Linux, penalty) | 3.83 | 3.96 | 1.74 |
| linux-final-b (Linux, baseline) | 3.75 | 4.04 | 1.65 |

What the data says:
- **Web tasks** do not explain the Windows gap. Without W1 and W2, phase2-final is still 5.31 s against 3.38 s for bash-think.
- **More steps** do not explain it. phase2-final made fewer calls per run.
- **A longer prompt** is negligible. About 20 tokens at about 3,700 tokens/s of prefill is about 5 ms.
- **Longer thinking** cannot be checked: the result files have no token counts.
- **Machine state** cannot be proven either way. Linux runs with the same settings took 3.6–3.8 s, close to the early Windows figure.

**Finding:** the 5.0 s Windows median is not reproduced on Linux with the same settings. Linux turn time is 3.6–3.8 s median. The cause of the Windows slowdown is not established.

## 11. Known limits

- **Same-user access to the key.** A command the model runs as the same user can read `~/.occ/api_key`. The risky-command warning covers the key path, but real isolation needs a separate user or a sandbox (Phase 5).
- **Process escape.** A program that double-forks into a new session can escape the process-tree kill.
- **`/health` answers without the key.** Everything else needs it.
- **Small categories are coarse.** With 5 runs per task, one run moves `knowledge` by 20 points and `shell` or `multi` by 10 (§8).
- **Intermittent live tests.** Two live tests depend on the model making a tool call, and sometimes it does not (§4).
- **M1 folder confusion.** The model sometimes works in the session folder above its copy. The eval policy refuses reads there, and `run_command` can write there. This is the main reason the multi category is weak.
- **W1 from memory.** The model sometimes answers W1 without calling `web_search` (§8).
- **Records are coarse.** The result files record neither token counts nor the conversation. Failures are explained from audit lines only, and slowdowns cannot be split into thinking time and tool time.
- **Sampling change.** Results before the repetition penalty (`03da92e`) are not comparable with results after it (`dbf6112` onward).
- **Server stopped during the close-out.** The model server was found stopped during the final test run, and its log ends with no error. Its cause is not established.

## 12. Deviations from the plan

- Linux only, instead of Windows-and-Linux parity, so there is no Windows prompt snapshot test.
- Phase 3 T0.3.1 (the Windows-era prompt and tool wording) was done early, during L3.
- Manual check 4d was added (K1).
- shellcheck ran late (K2), and was installed from the Ubuntu package without sudo.
- Failing eval runs are documented from audit lines, because the runner saves no transcripts.
- The eval was run as two separate runs (D2), and the second one used a changed sampling setting (`--repeat-penalty 1.05`), by the owner's decision. The comparison is therefore not like for like with the first run.
- The new baseline is `linux-final-b` (D3).
- The keyboard session's D4 check failed on its first run and was re-run by the owner (§9).
