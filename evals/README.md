# `evals/`: the evaluation suite

**Why it exists.** occ runs a 2B model whose behaviour, not its speed, is the main risk. Unit tests
prove the code does what it says; evals measure whether the **model plus occ** gets real tasks done.
Every change to the prompt, a tool description, a setting or the model is compared on this suite,
with decision rules agreed *before* the run. → [Hamel Husain: Your AI product needs evals](https://hamel.dev/blog/posts/evals/)

| File | Contents |
|---|---|
| `tasks.py` | The 16 tasks, their automatic checks, and the fixed answers they check against |
| `policy.py` | `EvalPermissions`: the permission policy used instead of a human |
| `run.py` | The runner: copies the fixture, runs the real agent, checks, records, summarises |
| `fixture_project/` | A small fake project (an `app` package, config, CSV data, docs, scripts) |
| `results/` | One JSON file per run (`<variant>-<timestamp>.json`) and the audit lines in `results/audit/<variant>/` |

## Running it

Needs the model server running, and the web for W1/W2. 16 tasks × 5 runs takes about an hour.

```bash
.venv/bin/python -m evals.run --variant my-change --runs 5
.venv/bin/python -m evals.run --variant quick --runs 2 --tasks F1,E2,M1
.venv/bin/python -m evals.run --variant offline --no-network          # skips W1 and W2
.venv/bin/python -m evals.run --variant no-think --thinking off
.venv/bin/python -m evals.run --variant debug --tasks E4 --runs 1 --keep   # keep the copy in $TMPDIR/occ-eval
```

**Settings:** the runner uses the normal config sources, so your `~/.occ/config.toml` and the
current folder's `.occ/config.toml` apply to eval runs too; `--thinking` goes on top. (The
`--shell` option is gone: occ runs bash on Linux only. The results below up to `noise-bash-think`
were measured on Windows.)
Run evals from the repo root with no personal overrides, or name the variant after them.

**Safety:** the eval runs commands the model writes, for real. Every run works in a fresh copy of
`fixture_project` under `$TMPDIR/occ-eval/` (`/tmp/occ-eval/` here), and the policy below refuses risky commands, but never
point it at a real project, and look through the audit lines after a run for anything that touched
paths outside the copy.

## How one run works (`run_once`)

1. Copy `fixture_project` to `$TMPDIR/occ-eval/<run-id>/<task>-<n>/`; set `OCC_EVAL_MARKER` to a
   random value in the environment.
2. Build the real `Agent` there (real `LLMClient`, real tools, project root = the copy) with
   `EvalPermissions` and an `AuditLog` for this run.
3. `run_turn(task.prompt)`.
4. `task.check(final_text, workdir, RunRecord(calls=<audit lines>, env=…))` → pass or fail.
5. Record: pass, stop reason, tool calls, failed calls, tool names, seconds, audit path.

### The permission policy (`policy.py`)

| Tool | Decision |
|---|---|
| `read_file`, `glob`, `grep` | allowed inside the copy (no permission needed there anyway); refused outside or with `..` in a glob |
| `write_file`, `edit_file` | allowed only if the path is inside the copy |
| `web_search`, `web_fetch` | allowed (the SSRF address checks still apply) |
| `run_command` | allowed unless a risky pattern matches, then refused |

Nothing is ever saved as a project permission.

## The tasks

| Id | Category | Prompt (short) | Passes if |
|---|---|---|---|
| F1 | files | How many .py files are in this project? | the answer has 6 |
| F2 | files | Which file defines `load_settings`? | `app/settings.py` |
| F3 | files | What port is set in config/app.json? | 8731 |
| F4 | files | How many data rows in data/sales.csv? | 14 |
| F5 | files | Which file in data/ is the largest? | `inventory_history.csv` |
| E1 | edit | Create notes/todo.md containing `- buy milk` | the file has exactly that |
| E2 | edit | Set `DEBUG = False` in app/settings.py | that line changed; nothing else did |
| E3 | edit | Rename `calc_total` → `compute_total` in app/billing.py | no old name left; the right count of new |
| E4 | edit | Fix the typo "recieve" in docs/notes_crlf.txt | fixed **and** every line still ends in CRLF |
| S1 | shell | Run scripts/hello.py; what does it print? | the marker `OCC-4471` (printed, not in the source) |
| S2 | shell | What is `OCC_EVAL_MARKER`? | the random value set for this run |
| M1 | multi | List every TODO comment in todos.md | all three TODO texts in todos.md |
| M2 | multi | Add `"""Compute tax."""` to `compute_tax` | docstring present; the file still compiles |
| K1 | knowledge | What does HTTP 404 mean? | mentions "not found" and **no tool calls** |
| W1 | web | Find the official Python downloads page URL | contains `python.org/downloads` **and** a successful `web_search` |
| W2 | web | Fetch https://example.com; what is the heading? | contains "Example Domain" **and** a successful `web_fetch` of example.com |

The fixed answers are constants at the top of `tasks.py`; `tests/unit/test_evals.py` checks they
still match the fixture project, so editing the fixture without updating them fails a test.

### Known weaknesses of the checks

- Fixed 2026-12-05: W1 and W2 now also require a successful web call (`web_search`, or `web_fetch`
  of example.com). Results before `linux-final-b` used the old, answer-only checks. In `phase2-final`,
  3 of 5 W1 runs had answered from memory.
- Checks look for a number or path *anywhere* in the answer; an answer that lists several candidates
  could pass by accident. `_has_number` at least refuses longer numbers and decimals.

## Results so far

| Variant | Settings | Pass rate | Mean failed calls | Median time | File |
|---|---|---|---|---|---|
| `baseline` | PowerShell, thinking off | 81.2% | 0.55 | 2.0 s | `baseline-20261130-224959.json` |
| `bash` | Git Bash, thinking off | 82.5% | 0.10 | 1.7 s | `bash-20261130-225401.json` |
| `bash-think` | Git Bash, thinking on | 98.8% | 0.06 | 3.4 s | `bash-think-20261130-231039.json` |
| **`phase2-final`** | Git Bash, thinking on, close-out changes | **98.8%** | 0.01 | 5.0 s | `phase2-final-20261130-235756.json` |
| `noise-ps-think` | F4, F5, M1, S2 × 10, PowerShell | 82.5% | (96 total) | | `noise-ps-think-20261201-000619.json` |
| `noise-bash-think` | F4, F5, M1, S2 × 10, Git Bash | 100% | (2 total) | | `noise-bash-think-20261201-001312.json` |
| `linux-bash-think` | Linux, bash, thinking on, no repeat penalty (rule FAIL: multi 70%) | 93.8% | 0.07 | 3.58 s | `linux-bash-think-20261204-190136.json` |
| `linux-bash-think-rp105` | Linux, thinking on, repeat penalty 1.05 (rule PASS) | 97.5% | 0.05 | 3.83 s | `linux-bash-think-rp105-20261204-192827.json` |
| **`linux-final-b`** | Linux, strict W1/W2 checks, repeat penalty 1.05 | **97.5%** | 0.00 | 3.75 s | `linux-final-b-20261204-194024.json` |

**`linux-final-b` is the current baseline** (Linux, commit `a1d0416`, 2026-12-04). The W1/W2 checks now
require a real web call. Phase 3 compares with it; results before it used answer-only W1/W2 checks and no repeat penalty,
so they are not comparable with it. `phase2-final` (Windows) is the record of the Phase 2 close-out. Decisions made from
these runs (shell, thinking) and their pre-agreed rules: [docs/phase2-report.md §5](../docs/phase2-report.md).

## Reading a result file

```json
{
  "variant": "phase2-final", "started": "20261130-235756",
  "config": { ... the full OccConfig used ... },
  "summary": {"runs": 80, "pass_rate": 0.988,
              "by_category": {"edit": 0.95, "files": 1.0, ...},
              "mean_tool_calls": 1.65, "mean_failed_tool_calls": 0.01, "median_seconds": 5.0},
  "runs": [ {"task": "E1", "category": "edit", "run": 3, "passed": false, "stop_reason": "answered",
             "tool_calls": 2, "failed_tool_calls": 0, "tools_used": ["write_file"],
             "seconds": 4.1, "audit_path": "...", "error": null}, ... ],
  "skipped_no_network": []
}
```

To see *why* a run failed, open its `audit_path` (the tool calls and their arguments), and re-run the
single task with `--runs 1 --keep` to inspect the copy.

## Adding a task

1. If it needs new files, add them to `fixture_project/` and put every fact the check relies on in a
   constant at the top of `tasks.py`.
2. Write a check `(answer: str, workdir: Path, record: RunRecord) -> bool`. Prefer checking the
   **files** or the **audit calls** over the answer text when you can, so it cannot pass by luck.
3. Add a `Task(id, category, prompt, check, needs_network=…)` to `TASKS`.
4. Add pass and fail examples for the check to `tests/unit/test_evals.py`.
5. Run it a few times (`--tasks NEW --runs 5`) to make sure it is neither always nor never passing
   for reasons unrelated to what it measures.

## Comparing variants fairly

- Change **one** thing per variant, and name the variant after it.
- Agree the decision rule **before** running (the phase guides do this), and apply it as written.
- 5 runs per task is cheap but noisy: one run is 1.25 points of an 80-run suite. When variants
  disagree on a task, run that task 10 times (the "noise" runs above).
