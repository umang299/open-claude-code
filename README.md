# occ

`occ` is a command-line agent that runs on your own Windows computer. You type a request, and the
local model works on it with its tools: reading, searching and editing files, running shell
commands, and searching and reading the web. The model runs on your GPU through llama.cpp; nothing
is sent to a cloud service, except your web searches and the pages it fetches.

Status (2026-12-01): **Phase 2 is complete** (file and web tools, evals, permissions; the manager's
keyboard demos are pending). **Phase 3** (skills) is next. See [`plans/`](plans/README.md) for the plans and
[`docs/phase2-report.md`](docs/phase2-report.md) for the latest results.

**Run occ with `python -m occ`**, not the `occ.exe` launcher: see "Windows Smart App Control".

## Documentation

| Start with | For |
|---|---|
| [docs/README.md](docs/README.md) | The documentation map and reading paths |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | How occ is built: components, one request end to end, invariants, decisions |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | Everyday commands, conventions, recipes, debugging, Windows gotchas |
| [docs/MODEL-SERVING.md](docs/MODEL-SERVING.md) | llama.cpp, the model, GPU memory, server flags, troubleshooting |
| [docs/SECURITY.md](docs/SECURITY.md) | Permissions, shell/file/web safety, Smart App Control, the audit log |
| 🎬 [docs/animations/index.html](docs/animations/index.html) | 3D explainers (open in a browser, works offline) |

Every package has its own README: [occ](occ/README.md) · [llm](occ/llm/README.md) ·
[agent](occ/agent/README.md) · [tools](occ/tools/README.md) · [ui](occ/ui/README.md) ·
[evals](evals/README.md) · [scripts](scripts/README.md) · [tests](tests/README.md) ·
[spikes](spikes/README.md).

---

## 1. One-time setup

Do this once on a new machine.

1. **The model server runs only inside WSL2 (Ubuntu)**, never as a Windows program: Windows Smart
   App Control blocks the unsigned Windows build of llama.cpp
   ([the issue](content/issues/2026-12-02-smart-app-control-blocks-llama-server.md)). Set it up
   with the steps in [docs/MODEL-SERVING.md §2](docs/MODEL-SERVING.md#setting-up-the-server-in-wsl2):
   WSL2 + Ubuntu-24.04, the CUDA toolkit for WSL, llama.cpp build b12774 built with CUDA in
   `~/llama.cpp`, and the model in `~/models`.
2. **Python environment.** Create the virtual environment in `.venv` (Python 3.12), then install
   occ in editable mode with its test tools:
   ```powershell
   .\.venv\Scripts\python.exe -m pip install -e ".[dev]"
   ```
3. **Model.** From the repo root, run:
   ```powershell
   .\.venv\Scripts\python.exe scripts\download_model.py
   ```
   This downloads `MiniCPM5-2B-Q8_0.gguf` (2.7 GB) into `.local\models\` and checks its SHA-256.
   Then copy it into WSL, where the server reads it:
   `wsl -d Ubuntu-24.04 -- sh -c 'mkdir -p ~/models && cp /mnt/d/open-claude-code/.local/models/MiniCPM5-2B-Q8_0.gguf ~/models/'`
4. **Git for Windows** (recommended). occ runs commands in Git Bash. Without it, occ says so and
   uses PowerShell instead.
5. **An API key for the model server.** Without it, any program on your computer, including a
   command the model runs, can use the server. Create the key once:
   ```powershell
   [Environment]::SetEnvironmentVariable('OCC_API_KEY', [guid]::NewGuid().ToString('N'), 'User')
   ```
   Then **open a new terminal** (and restart the server) so both pick it up. `start_server.ps1`
   passes it into WSL as an environment variable (never on a command line) and `occ` sends it. occ removes it from the environment of the commands
   the model runs. With the key set, only `/health` answers without it.

## 2. Start the model server

Keep this running in its own terminal:

```powershell
.\scripts\start_server.ps1
```

The script:
- starts llama-server **inside WSL** (`Ubuntu-24.04`, `-Distro` changes it); occ on Windows reaches
  it at `127.0.0.1:8080` because WSL forwards the port;
- binds to `127.0.0.1` only and turns the built-in web UI off (`-WebUi` turns it back on);
- passes `--api-key` if the environment variable `OCC_API_KEY` is set (the key is never printed);
- uses one server slot (`-Parallel` changes this);
- warns in yellow if less than 3,100 MiB of GPU memory is free. It still starts, but close GPU-heavy apps first.

Use `-DryRun` to check the settings without starting the server.

## 3. Run occ

From the folder you want it to work in (activate the venv, or give the full path to its Python):

```powershell
python -m occ                                          # interactive prompt (REPL)
python -m occ -p "Which Python version is installed?"  # answer once and exit
python -m occ -p "list the files here" --yolo > out.txt  # answer to out.txt; activity on screen
python -m occ --version
```

Inside the REPL: `/help`, `/clear` (forget the conversation), `/think` (thinking on or off),
`/permissions` (what is allowed), `/permissions clear`, `/exit` (or Ctrl+D). Ctrl+C stops the
current turn and keeps the prompt. Esc then Enter adds a new line. History is kept in
`~\.occ\history.txt`.

**Permissions.** Reading and searching inside the folder needs no permission. Changing files,
running commands and fetching pages ask first: `[y] once`, `[s] this session`,
`[p] always in this project` (saved in `.occ\permissions.json`) or `[n] no`; only the options that
apply are offered, and another answer asks again. A risky command, including one that mentions a
local or private network address, shows a red warning and is never remembered. `--yolo` skips all
questions, so use it only when you trust the request.

Options: `--base-url URL` (another server address), `--think` / `--no-think` (override the thinking
default for this run). Settings can also go in `~\.occ\config.toml` or `.\.occ\config.toml`, for
example `shell.kind = "powershell"`. Every tool call is logged to `~\.occ\logs\tools.jsonl`
(without file contents).

## Windows Smart App Control

Smart App Control is a Windows 11 security feature. When it is on, it blocks unsigned native
files (`.exe`, `.dll`, `.pyd`) that Windows does not trust yet.

- **Symptom:** "An Application Control policy has blocked this file".
- **What it affects:** the pip launchers `occ.exe` and `pytest.exe` (only at times). `python -m
  occ` and `python -m pytest` run through the signed Python and avoid it. occ's own dependencies
  are chosen to be pure Python, with two exceptions that load today: `pydantic_core` (pydantic)
  and an optional speed-up in `wcwidth`.
- Leave Smart App Control on; occ is built to work with it.

## 4. Run the tests

```powershell
.\.venv\Scripts\python.exe -m pytest                         # fast tests, under 15 s, no server
$env:OCC_SLOW = "1"; .\.venv\Scripts\python.exe -m pytest    # also the real-shell tests
$env:OCC_LIVE = "1"; .\.venv\Scripts\python.exe -m pytest -m live   # needs the server running
.\.venv\Scripts\python.exe -m ruff format .
.\.venv\Scripts\python.exe -m ruff check .
```

Tests marked `slow` (they start real shell processes) are skipped unless `OCC_SLOW=1`; run them
before every check-in. Tests marked `live` are skipped unless `OCC_LIVE=1`. Ruff does not lint
`plans/`, `docs/` or the Phase 0 record in `spikes/phase0/`.

The eval suite (needs the server and the web): `python -m evals.run --variant NAME --runs 5`.

## 5. Layout

- `occ/`: the product code. `llm/` talks to the server, `agent/` runs the loop, `tools/` holds the
  tools, `ui/` is the terminal. Layer rules: [docs/ARCHITECTURE.md §5](docs/ARCHITECTURE.md#5-layering).
- `evals/`: the eval tasks, fixture project, runner and results.
- `scripts/`: the server launcher, model download, environment check and token-budget check.
- `spikes/`: Phase 0 and Phase 1 experiments (kept as they were run).
- `docs/`: guides, findings, reports, the manual checks and the 3D animations.
- `plans/`: the phase plans and the high-level plan.
- `.local/`: llama.cpp binaries, model files and logs. Not part of the code; not committed.

No git commits or pushes are made in this project until the team says so.
