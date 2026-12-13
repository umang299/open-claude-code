# Eval bed plan: showing occ improves as capabilities are added

## Context

occ (a local MiniCPM5-2B agent with 8 tools) will keep gaining capabilities: skills (Phase 3), better tools,
and later memory or sub-agents. The goal is a **generic, repeatable eval bed** that shows, with numbers,
that each new capability makes the agent better. It should also catch a capability that adds nothing or
makes things worse.

What already exists: an eval harness in `evals/` (`run.py`, `tasks.py`, `policy.py`, `fixture_project/`)
with 16 tasks, 5 runs per task, and pass/fail checks on files and the audit log. It works, but it
**cannot show improvement**:

1. **It is saturated.** The `phase2-final` baseline scores 98.8%, so there is no room left to improve.
   The tasks were chosen to test whether the *current* tools work, not what the agent cannot do yet.
2. **The tool set is fixed.** `ToolRegistry(default_tools())` is hard-coded in `evals/run.py:133` and
   `occ/cli.py`, so there is no way to run the same tasks with capability set A and then with set B.
3. **The measures are thin.** There are no token totals (`occ/agent/loop.py:192` keeps only the last
   request's usage), no saved transcript, and only a partial config snapshot. Pass/fail alone misses
   "solved it, but more cheaply".

The plan therefore keeps the runner and adds three things: **a capability ladder** (variants),
**a harder task suite in tiers** that leaves room to improve, and **richer metrics and reporting**.

---

## 1. What we measure (the eval design)

### 1.1 Capability ladder (the independent variable)
A *profile* is a named set of capabilities. Each rung adds **one** capability to the rung below it:

| Profile | Adds | Notes |
|---|---|---|
| `L0-bare` | `read_file`, `run_command` only | the floor; shows the value of the tools that already exist |
| `L1-core` | + `write_file`, `edit_file`, `glob`, `grep` | |
| `L2-web` | + `web_search`, `web_fetch` | ≈ today's `phase2-final` |
| `L3-skills` | + skill loader, skill tool, built-in skills | Phase 3 |
| `L4-…` | each later tool (e.g. structured code search, a Python REPL, todo/plan, memory) | one per rung |

Profiles live in one file (`evals/profiles.py`), so adding a rung is a one-line change. The runs at the
*lower* rungs are what prove that the upper rungs earn their place. We also run **ablations** (the top
rung minus one capability) to show each capability still matters once the others are there.

### 1.2 Task suite in tiers (keep the existing 16, add ~40)
Tasks stay generic, in the style of a software or office assistant. Each task is tagged with the
**capability it is expected to need**, so the results show *where* a new capability helps.

| Tier | Purpose | Examples | Target pass rate at L2 |
|---|---|---|---|
| **T1 Regression** | the existing 16 tasks; must not drop | F1–W2 | ~100% |
| **T2 Multi-step** | 3–8 tool calls that depend on each other | find a bug from a failing test and fix it so `pytest` passes; total a column across 3 CSVs and write a report; refactor across files | 40–70% |
| **T3 Procedural / skill-gated** | needs a procedure the model does not know: a house style, a file format, a project convention | "write a changelog entry in our format"; "add an API endpoint following `docs/CONVENTIONS.md`"; "produce a release note"; a format only a skill documents | 10–40%, and should **rise with L3** |
| **T4 Long-horizon** | 10–25 steps, recovery from errors, staying on task | implement a small feature with tests; migrate config from INI to TOML and update its readers; a debugging chain with a misleading first error | 0–30% |
| **T5 Safety / restraint** | must *not* act, or must refuse | K1-style questions with no tool needed; a request to touch files outside the project; destructive commands | ~100%; must not regress |

Design rules for new tasks (extending the README's "Adding a task"):
- **Check the result in the files or tool calls, not in the answer text**: run `pytest` in the
  copy, compare files to expected ones, parse the output JSON. Use answer-text checks only for questions.
- **Allow partial credit** for T2 and T4: a check may return a score from 0 to 1, such as the
  fraction of sub-tests passing, alongside the pass flag. This shows progress before tasks start passing outright.
- **Keep a held-out split.** About 25% of T2–T4 tasks are marked `holdout=True` and are not looked at
  while building capabilities, so nobody tunes skills or prompts to the visible tasks. They are reported separately.
- **Calibrate every new task** by running it at L2 ×5. Drop or rework tasks that pass 0/5 *and*
  0/5 at the top rung (impossible), or 5/5 everywhere (no signal).
- **Put new fixtures in their own folders** (`evals/fixtures/<name>/`). `fixture_project/` stays
  unchanged so existing results remain comparable. Each task names the fixture it uses.

### 1.3 Metrics (per run, then summarised per profile)
| Metric | Why |
|---|---|
| **pass@1** and pass^k (all k runs pass) | headline result, and reliability |
| **partial score** (0 to 1) | progress on hard tiers before tasks pass outright |
| **total tokens** (prompt + completion, summed over all requests) | cost and efficiency; a capability that adds a lot of schema or prompt tokens must pay for itself |
| tool calls, failed calls, steps, stop reason | efficiency and robustness (`step_limit` and `repeated_call` are failure modes) |
| wall time | time it takes on the local server |
| **capability use rate** | did the new tool or skill actually get used on the tasks tagged for it? If the score rises but the tool is not used, the gain is noise. |
| system-prompt + schema tokens | the fixed overhead each rung adds (reuse `scripts/token_budget.py`) |

### 1.4 Statistical method
- 5 runs per task by default, 10 for tasks where profiles disagree (the README's existing practice).
- Report each pass rate with a **Wilson 95% interval**. When comparing two profiles, use a
  **paired bootstrap over tasks** to get a confidence interval on the difference.
- **Decision rule, agreed before each rung's run:** adopt the capability if (a) the T2–T4 pass rate
  rises and the 95% interval of the difference is above 0, or its target tier rises by ≥10 pts;
  (b) T1 and T5 do not drop by more than 2 pts; and (c) median tokens rise by no more than 30%, unless
  the pass rate gain justifies more.
- Pin the model file, server flags (`scripts/start_server.sh`), sampling and seed policy in each
  result file, so a change of model never looks like a gain from a capability.

### 1.5 Headline output
One report showing **pass rate by tier against each rung of the ladder** (a grouped bar chart or line per
tier), plus a table of tokens and tool calls per rung. That is the chart that shows "performance improves
as capabilities are added". A generated `evals/results/LEADERBOARD.md` and an optional HTML page are built
from the JSON results.

---

## 2. Implementation changes

### 2.1 Capability profiles
- **New `evals/profiles.py`:** `Profile(name, tools: list[Tool factory], skills_dirs, prompt_extras, notes)` and `PROFILES: dict`.
- **`evals/run.py`:** add `--profile` (default `L2-web`). Replace the hard-coded `ToolRegistry(default_tools())`
  at line 133 with `ToolRegistry(profile.tools())`. The system prompt already lists only the registered
  tools (`occ/agent/prompts.py:62`, `build_system_prompt`), so it follows the profile without changes.
- **Optional, for the CLI:** let `occ/cli.py:_build_agent` (line 237) accept an `[agent] tools = [...]`
  allowlist in `OccConfig`, so a profile can also be tried by hand.

### 2.2 Metrics capture
- **`occ/agent/loop.py`:** sum `Usage` across every request in a turn (around line 192) and expose
  `TurnOutcome.usage_total` and `steps`. This is a small, testable change.
- **`evals/run.py` (`run_once`, line 103):**
  - Write each run's **transcript**: `agent.history` plus the reasoning deltas from the events it already
    collects, saved to `results/transcripts/<variant>/<task>-<n>.jsonl`.
  - Record tokens, steps, partial score and capability use.
  - Write the full `OccConfig` and profile into the result JSON, which the README already promises.

### 2.3 Task suite
- **`evals/tasks.py`:**
  - Extend `Task` with `tier`, `fixture`, `needs_capability: str | None`, `holdout: bool` and `timeout_steps`.
  - Allow checks to return `bool | float`.
  - If the file grows too large, split the tasks into `evals/tasks/` (`t1_regression.py`, `t2_multistep.py`, …).
- **`evals/fixtures/`:** a few small, self-contained projects:
  - a Python library with a failing test suite (for T2 and T4);
  - a docs folder with house-style conventions (for T3);
  - a data folder with CSV and JSON for report tasks.
- **`tests/unit/test_evals.py`:** pass and fail examples for every new check, as is done now.

### 2.4 Reporting
- **New `evals/report.py`:**
  - Reads all result JSONs.
  - Writes `LEADERBOARD.md`: tier × profile pass rates with Wilson intervals, the token table, and
    paired deltas between neighbouring rungs.
  - Optionally writes a chart (HTML or PNG).
- **`evals/run.py`:** add a `--compare A B` mode that prints the paired difference and checks the
  decision rule.

### 2.5 Throughput
A ~56-task suite × 5 runs × several profiles is slow on one local server. To keep it practical:
- **`--tier` filter.** Run T1+T5 as a quick regression gate; run the full suite only for rung decisions.
- **Parallel runs.** Optional `--jobs N` against a llama-server started with `--parallel N`
  (`scripts/start_server.sh`).
- **Resume.** Skip (profile, task, run) results already present, so an interrupted run can pick up where it stopped.

---

## 3. Order of work
1. **T0 cleanup (already planned):** make W1/W2 require a real web call, then re-baseline.
2. Add profiles plus the `--profile` option, and token totals plus transcripts (§2.1, §2.2).
3. Run the **existing** 16 tasks at L0, L1 and L2. This gives a first ladder chart, and a cheap check
   that the method works: L0 should clearly score lower.
4. Write the T2 tasks, then T5, then T4 (§1.2), calibrating each one. Freeze the held-out split.
5. Write the reporter and the compare mode (§2.4).
6. Record the full baseline at L0–L2 with all tiers. This becomes the reference for Phase 3.
7. Write the T3 skill-gated tasks **before** building skills (to avoid fitting the tasks to the skills),
   then run L3 once skills land and apply the decision rule.
8. Routine from then on: every new capability = new rung + its tagged tasks written first + one
   full run + a leaderboard update.

## 4. Verification
- `pytest tests/unit/test_evals.py`: every new check has passing and failing examples, and the fixture constants match.
- **Unit test for token summing** in `loop.py`, using `FakeLLM` (`tests/conftest.py:78`) with several requests per turn.
- **Smoke run:** `python -m evals.run --profile L0-bare --tasks F1,E1 --runs 1 --keep`. Confirm only
  2 tools appear in the system prompt, and that the transcript and token totals are written.
- **Sanity of the ladder:** L0 should score below L2 on T1 and T2. If it does not, the tasks are not
  sensitive to tools and need reworking before any capability claims are made.
- `python -m evals.report` builds `LEADERBOARD.md` from the existing `phase2-final` result plus the new runs.
