# Development guide

**Written for:** a developer about to change occ. It covers the everyday commands, the conventions
the code follows, recipes for common changes, how to debug a bad run, and the Windows details that
have already cost days. Read [ARCHITECTURE.md](ARCHITECTURE.md) first for the big picture.

---

## 1. Everyday commands

All commands run from the repo root. **Always use `python -m …`**, never the `.exe` launchers
(Windows Smart App Control may block them; see [SECURITY.md §7](SECURITY.md#7-windows-smart-app-control)).

```powershell
.\.venv\Scripts\Activate.ps1                    # once per terminal

.\scripts\start_server.ps1                      # the model server, in its own terminal
python -m occ                                   # the REPL
python -m occ -p "question" [--yolo] [--no-think] [--base-url URL]

python -m pytest                                # fast unit tests: < 15 s, no server, no real shells
$env:OCC_SLOW = "1"; python -m pytest           # + tests that start real PowerShell / Git Bash
$env:OCC_LIVE = "1"; python -m pytest -m live   # + tests against the running server
python -m ruff format .
python -m ruff check .

python scripts\token_budget.py                  # prompt and schema token counts (server must run)
python -m evals.run --variant NAME --runs 5     # the eval suite (server + web; ~1 h for 16×5)
```

First-time setup (llama.cpp, model, venv, API key) is in the root [README](../README.md#1-one-time-setup).
Install in editable mode with the dev tools: `python -m pip install -e ".[dev]"`.

**Before every check-in:** `ruff format`, `ruff check`, `python -m pytest`, and `OCC_SLOW=1 python -m pytest`.
Before a phase sign-off, also the live tests and [docs/manual-checks.md](manual-checks.md) at a real keyboard.

---

## 2. Conventions

### Code
- **Python 3.12**, `from __future__ import annotations` in every module, type hints everywhere.
- **Ruff** with `E F I B UP BLE`, line length 100. `plans/`, `docs/` and `spikes/phase0/` are excluded.
- **Docstrings say what and why**, including anything surprising; comments explain *why*, never *what*.
  Every module starts with a docstring explaining its role.
- **Layer rules** ([ARCHITECTURE.md §5](ARCHITECTURE.md#5-layering)): `agent` never imports `ui`;
  `tools` never imports `agent`; only `ui/` and `cli.py` print.
- **Logging:** library code uses `logging.getLogger(__name__)`; output goes to `~/.occ/logs/occ.log`.
  Never `print` outside `ui/` and `cli.py`. Never log file contents, page bodies or API keys.
- **Errors:** no bare `except:`. A broad `except Exception` only at boundaries (`Agent._execute`
  around `tool.run`, and `cli.main`, both with `log.exception`; and `cmdparse._bash_names`, where any
  parse failure simply means "cannot analyse"), always marked `# noqa: BLE001 - <reason>`.
- **Timeouts** on every network call and subprocess, taken from config.
- **Fail closed** in anything security-related.
- **No native-code dependencies** without approval (`tests/unit/test_dependencies_load.py` guards this).

### Things that reach the model (handle with care)
Everything below is sent to the model on **every** request. Changing it changes behaviour:
re-measure with `scripts/token_budget.py` and re-run the evals.

- `occ/agent/prompts.py`: the system prompt (≤ 350 tokens).
- Every tool's `description` class attribute and `Args` model, including `Field(description=…)`
  (all schemas ≤ 1,200 tokens).
- **Never put a docstring on a tool's `Args` class.** Pydantic copies a model's docstring into its
  JSON schema as `description`, so it would be sent to the model. Use a `#` comment instead. (One
  existing violation, `RunCommandArgs`, is scheduled for Phase 3 T0; see
  [occ/tools/README.md](../occ/tools/README.md#the-args-docstring-trap).)

### Interfaces
The public classes and signatures were agreed in the phase guides (`plans/phase-*-intern-guide.md`,
section "Interfaces"). Later phases build on them. Change one only after agreeing it, and record it
in the phase report's "Deviations" section.

### No git (for now)
The project is not under version control yet, by the owner's decision. Do not run `git init`,
commit or push until told otherwise.

---

## 3. Testing

Details and fixtures: [tests/README.md](../tests/README.md). In short:

| Kind | Where | Runs by default? | What it needs |
|---|---|---|---|
| Unit | `tests/unit/` | yes (< 15 s total) | nothing |
| Slow | `tests/unit/`, marked `@pytest.mark.slow` | only with `OCC_SLOW=1` | real PowerShell / Git Bash |
| Live | `tests/live/`, marked `@pytest.mark.live` | only with `OCC_LIVE=1` | the server running |
| Evals | `evals/` (not pytest) | manual | server, web, ~1 hour |

- Agent tests use **`FakeLLM`** (scripted `AssistantTurn`s) and the `make_agent` fixture from
  `tests/conftest.py`, and finish with `check_history(agent.history)`.
- HTTP tests use [respx](https://lundberg.github.io/respx/) to fake the server.
- Test names say the behaviour: `test_timeout_kills_process_tree`, not `test_shell_3`.
- A Windows-only behaviour (Ctrl+C, process trees) needs a **real** process test, not a mock: the
  Phase 1 Ctrl+C bug passed a mocked test for a whole phase.

---

## 4. Recipes

### Add a tool
1. Write the class in the right module of `occ/tools/` (or a new one), subclassing `Tool`
   ([occ/tools/README.md](../occ/tools/README.md#the-tool-contract)):
   - `name`, a one- or two-sentence `description`, and a **flat** pydantic `Args` model with
     `Field(description=…)` for each field (**no class docstring**).
   - `run()` returns `ToolResult`; expected problems become `ERROR: …` results, never exceptions.
   - Decide the permission hooks deliberately: `needs_permission`, `permission_key`,
     `remember_scopes`, `warning`, `validate`, `risk_text`, `preview`, `output_limit`.
2. Register it in `default_tools()` (`occ/tools/registry.py`) or the module's tool tuple.
3. If its output needs a short summary in the terminal, add a summariser to `_SUMMARISERS` in
   `occ/ui/render.py`. If its arguments hold file contents, add them to `CONTENT_ARGS` in `occ/audit.py`.
4. Mention it in the system prompt only if the model needs guidance on when to use it.
5. Tests: the tool itself (`tmp_path` as project root), its permission behaviour, the renderer line.
6. Run `scripts/token_budget.py` (≤ 1,200 tokens for all schemas) and the evals; add an eval task
   that exercises it.
7. Document it in [occ/tools/README.md](../occ/tools/README.md) and, if security-relevant, [SECURITY.md](SECURITY.md).

### Add a configuration key
1. Add the field with a default to the right model in `occ/config.py` (all use `extra="forbid"`).
2. Add a test to `tests/unit/test_config.py` if it has merging or validation rules.
3. Add it to the reference table in [occ/README.md](../occ/README.md#configpy).

### Add a slash command
1. Add a branch in `Repl._command` (`occ/ui/repl.py`) and a line in `HELP_TEXT`.
2. Test it through `Repl.handle_line` (see `tests/unit/test_repl.py`).
3. Add it to [occ/ui/README.md](../occ/ui/README.md) and the root README.

### Add a risky pattern
1. Add a regex to `RISKY_PATTERNS` in `occ/permissions.py` (case-insensitive; matched against the
   whole command).
2. Test that it triggers, and that `ls` / `Get-ChildItem` still do not.

### Add a dependency
1. It must be **pure Python** (a `py3-none-any` wheel). Check with
   `python -m pip download --no-deps --only-binary=:all: <name>`.
2. Otherwise, get approval, and show it loads under Smart App Control on this machine.
3. Add it to `pyproject.toml` and to `tests/unit/test_dependencies_load.py`.

### Change the system prompt or a tool description
1. Edit, then `python scripts\token_budget.py` (server running).
2. Re-run the evals as a new variant and compare with `phase2-final`
   ([evals/README.md](../evals/README.md)). Keep the change only if it helps.

### Add an eval task
See [evals/README.md](../evals/README.md#adding-a-task).

### Add or change a 3D explainer
See [docs/animations/README.md](animations/README.md).

---

## 5. Debugging a run

| What happened | Look at |
|---|---|
| occ crashed or printed "unexpected error" | `~/.occ/logs/occ.log` (full tracebacks) |
| Which tools ran, with what arguments, and what was decided | `~/.occ/logs/tools.jsonl` (one line per call) |
| The model's raw behaviour | the REPL with `/think` on: the spinner shows thinking time; re-run with `-p` and compare |
| What prompt the model really saw | `POST /apply-template` with the same messages (see `spikes/phase1/t1_stream_tools.py`) |
| Token counts | `scripts/token_budget.py`, or `POST /tokenize` |
| The server itself | `.local/logs/server-*.log` (it does not log individual requests) |
| Eval failures | `evals/results/<variant>-<time>.json` (per run: stop reason, tool calls) and `evals/results/audit/<variant>/` |

A turn that stops early prints its reason: `stopped after 25 steps`, `the model repeated the same
tool call`, `Stopped after 4 failed tool calls in a row`, `interrupted by the user`, or the server's
error message.

---

## 6. Windows gotchas

Each of these was learned the hard way; the fix lives in the code, and the reason in its docstring.

| Gotcha | Symptom | What the code does |
|---|---|---|
| **Ctrl+C cannot interrupt `Popen.communicate()` / `Thread.join()` on Windows** (Python 3.12) | Ctrl+C waits until the command finishes | `wait_until()` in `occ/tools/shell.py`: poll + `time.sleep(0.1)`, which *can* be interrupted. 🎬 [animation](animations/process-tree.html) |
| **`taskkill /T` misses Git Bash children** (MSYS fork breaks the parent-id chain) | A timed-out `sleep` survives and keeps the pipe open | Every shell runs in a **Windows job object** (`occ/tools/winjob.py`), terminated on timeout or Ctrl+C. → [Microsoft: Job Objects](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects) |
| **Windows argument quoting mangles model-written commands** | Quotes and newlines arrive broken | PowerShell: `-EncodedCommand` (UTF-16LE, base64). Bash: the script is written to a temp `.sh` file. → [about_PowerShell_exe](https://learn.microsoft.com/en-us/powershell/module/microsoft.powershell.core/about/about_powershell_exe) |
| **PowerShell writes errors as CLIXML when stderr is redirected** | The model reads XML instead of the error | The wrapper merges `2>&1` inside a script block; `_clixml_to_text` cleans the rest |
| **Progress records** also come out as CLIXML | Noise in the output | `$ProgressPreference = 'SilentlyContinue'` in the wrapper |
| **A command waiting for input hangs forever** | `Read-Host`, a bare `python` | `stdin=DEVNULL`: the command gets end-of-input |
| **The working directory must persist between calls** | `cd` has no effect on the next call | The wrapper prints `__OCC_CWD__=<path>` (`pwd -W` in Git Bash); occ reads it into `ctx.cwd` |
| **Files are CRLF, the model writes LF** | Edits would rewrite every line | `read_text`/`write_text` normalise to `\n` and write back in the file's own style (and keep a BOM) |
| **Paths are case-insensitive** | `D:\Proj` vs `d:\proj` fail a containment check | `os.path.normcase` before comparing |
| **`Tee-Object` writes UTF-16 in PowerShell 5.1** | Logs unreadable as UTF-8 | `start_server.ps1` writes its log with a UTF-8 `StreamWriter` |
| **Output redirected to a file is not UTF-8** | `occ -p … > out.txt` garbles characters | `_configure_streams()` in `cli.py` reconfigures stdout/stderr |
| **Smart App Control** | "An Application Control policy has blocked this file" | `python -m occ`; no native dependencies; `occ/appcontrol.py` explains the error |
| **`printf` / `echo -e` turn `\t` into a tab** | A test input `C:\temp` arrived as `C:<tab>emp` (Phase 2 demo) | Use single quotes or a file when piping Windows paths into tests |

---

## 7. Where things are decided

- **Why** something is the way it is: the phase reports (`docs/phase*-*.md`) and the decision table
  in [plans/high-level-plan.md](../plans/high-level-plan.md).
- **What** each phase must deliver: the intern guides in [plans/](../plans/README.md).
- **How** to check it by hand: [docs/manual-checks.md](manual-checks.md).
