# occ

`occ` is a command-line agent that runs on your own Linux computer (including WSL2). You type a
request, and the local model works on it with its tools: reading, searching and editing files,
running bash commands, and searching and reading the web. The model runs on your GPU through
llama.cpp; nothing is sent to a cloud service, except your web searches and the pages it fetches.

Status (2026-12-03): **Phase 2 is complete** and occ now runs on **Linux only** (the Windows build
was dropped; see [`plans/linux-port.md`](plans/linux-port.md)). **Phase 3** (skills) is next. See
[`plans/`](plans/README.md) for the plans and [`docs/phase2-report.md`](docs/phase2-report.md) for
the latest results.

## Documentation

| Start with | For |
|---|---|
| [docs/README.md](docs/README.md) | The documentation map and reading paths |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | How occ is built: components, one request end to end, invariants, decisions |
| [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md) | Everyday commands, conventions, recipes, debugging |
| [docs/MODEL-SERVING.md](docs/MODEL-SERVING.md) | llama.cpp, the model, GPU memory, server flags, troubleshooting |
| [docs/SECURITY.md](docs/SECURITY.md) | Permissions, shell/file/web safety, the API key, the audit log |
| 🎬 [docs/animations/index.html](docs/animations/index.html) | 3D explainers (open in a browser, works offline) |

Every package has its own README: [occ](occ/README.md) · [llm](occ/llm/README.md) ·
[agent](occ/agent/README.md) · [tools](occ/tools/README.md) · [ui](occ/ui/README.md) ·
[evals](evals/README.md) · [scripts](scripts/README.md) · [tests](tests/README.md) ·
[spikes](spikes/README.md).

---

## 1. One-time setup

Tested on Ubuntu 24.04 (native and WSL2) with an NVIDIA GPU. On WSL2, keep the repo on the Linux
file system (for example `~/open-claude-code`), not under `/mnt/c`: it is much faster.

1. **llama.cpp with CUDA.** Build llama.cpp b12774 with `-DGGML_CUDA=ON` in `~/llama.cpp`, so the
   server is `~/llama.cpp/build/bin/llama-server`. Steps: [docs/MODEL-SERVING.md](docs/MODEL-SERVING.md).
   `scripts/check_env.sh` shows the GPU, driver, Python and free disk.
2. **Python environment** (Python 3.12):
   ```bash
   python3 -m venv .venv
   .venv/bin/python -m pip install -e ".[dev]"
   ```
3. **Model.** From the repo root:
   ```bash
   .venv/bin/python scripts/download_model.py
   ```
   This downloads `MiniCPM5-2B-Q8_0.gguf` (2.7 GB) into `.local/models/` and checks its SHA-256.
   `start_server.sh` finds it there (or in `~/models/`).
4. **An API key for the model server.** Without it, any program on your computer, including a
   command the model runs, can use the server. Create one once:
   ```bash
   scripts/start_server.sh --new-key     # writes ~/.occ/api_key, mode 600
   ```
   The server reads it with `--api-key-file` and occ reads the same file, so the key is never on a
   command line or in an environment variable. (`OCC_API_KEY` is used only when there is no key file; both occ and the server use that same order.)
   With the key set, only `/health` answers without it.

## 2. Start the model server

Keep this running in its own terminal:

```bash
scripts/start_server.sh
```

The script:
- binds to `127.0.0.1` only and turns the built-in web UI off (`--webui` turns it back on);
- passes the API key as a file, never on the command line;
- uses one server slot (`--parallel` changes this) and a 16K context (`--ctx-size`, `--kv-cache-type`);
- warns if less than 3,100 MiB of GPU memory is free. It still starts, but close GPU-heavy apps first;
- copies the server output to `.local/logs/`.

`--dry-run` checks the settings without starting the server; `--help` lists every option.

## 3. Run occ

From the folder you want it to work in:

```bash
occ                                          # interactive prompt (REPL); or .venv/bin/occ
occ -p "Which Python version is installed?"  # answer once and exit
occ -p "list the files here" --yolo > out.txt  # answer to out.txt; activity on screen
occ --version
```

`python -m occ` works too. Inside the REPL: `/help`, `/clear` (forget the conversation), `/think`
(thinking on or off), `/permissions` (what is allowed), `/permissions clear`, `/exit` (or Ctrl+D).
Ctrl+C stops the current turn (and every process its command started) and keeps the prompt. Esc
then Enter adds a new line. History is kept in `~/.occ/history.txt`.

**Permissions.** Reading and searching inside the folder needs no permission. Changing files,
running commands and fetching pages ask first: `[y] once`, `[s] this session`,
`[p] always in this project` (saved in `.occ/permissions.json`) or `[n] no`; only the options that
apply are offered, and another answer asks again. A risky command (`rm -r`, `sudo`, `chmod -R`,
`curl … | sh`, one that mentions a local or private network address, …) shows a red warning and is
never remembered. Commands that run other commands (`sudo`, `env`, `xargs`, `bash -c`, …) are never
remembered either. `--yolo` skips all questions, so use it only when you trust the request.

**How commands run.** Each command runs in bash (`--noprofile --norc`) in its own session, with no
terminal and stdin closed: a password prompt (`sudo`, `ssh`) fails at once instead of waiting. A
timeout (120 s by default) or Ctrl+C kills the command and everything it started; a program it
deliberately leaves in the background (`nohup … &`) keeps running.

Options: `--base-url URL` (another server address), `--think` / `--no-think` (override the thinking
default for this run). Settings can also go in `~/.occ/config.toml` or `./.occ/config.toml`, for
example `shell.default_timeout_s = 300`. Every tool call is logged to `~/.occ/logs/tools.jsonl`
(without file contents). Everything under `~/.occ` is private to your user (mode 700/600).

## 4. Run the tests

```bash
.venv/bin/python -m pytest                          # fast tests, under 15 s, no server
OCC_SLOW=1 .venv/bin/python -m pytest               # also the real-bash tests
OCC_LIVE=1 .venv/bin/python -m pytest -m live       # needs the server running
.venv/bin/python -m ruff format .
.venv/bin/python -m ruff check .
```

Tests marked `slow` (they start real processes) are skipped unless `OCC_SLOW=1`; run them before
every check-in. Tests marked `live` are skipped unless `OCC_LIVE=1`. Every other test runs with an
empty temporary `HOME`, so your real `~/.occ` is never touched. Ruff does not lint `plans/`,
`docs/` or the Phase 0 record in `spikes/phase0/`.

The eval suite (needs the server and the web): `.venv/bin/python -m evals.run --variant NAME --runs 5`.
The prompt and tool-schema token budget: `.venv/bin/python scripts/token_budget.py` (server running).

## 5. Layout

- `occ/`: the product code. `llm/` talks to the server, `agent/` runs the loop, `tools/` holds the
  tools, `ui/` is the terminal. Layer rules: [docs/ARCHITECTURE.md §5](docs/ARCHITECTURE.md#5-layering).
- `evals/`: the eval tasks, fixture project, runner and results.
- `scripts/`: the server launcher, model download, environment check and token-budget check.
- `spikes/`: Phase 0 and Phase 1 experiments (kept as they were run, on Windows).
- `docs/`: guides, findings, reports, the manual checks and the 3D animations.
- `plans/`: the phase plans and the high-level plan.
- `.local/`: model files and logs. Not part of the code; not committed.

No git commits or pushes are made in this project until the team says so.
