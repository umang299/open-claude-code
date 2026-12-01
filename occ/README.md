# `occ/`: the product package

This is the whole application. Each sub-package has its own README; the top-level modules are
described here. For how the pieces fit together, start with [docs/ARCHITECTURE.md](../docs/ARCHITECTURE.md).

```
occ/
├── __init__.py        __version__
├── __main__.py        `python -m occ` entry point; explains Smart App Control blocks
├── cli.py             Typer app: options, start-up, wiring, headless mode, REPL start
├── config.py          configuration models and the merge of config sources
├── permissions.py     PermissionManager, risky patterns, saved project permissions
├── audit.py           the tool-call audit log (~/.occ/logs/tools.jsonl)
├── appcontrol.py      turns a Smart App Control ImportError into advice
├── llm/               the model client               → llm/README.md
├── agent/             the agent loop and system prompt → agent/README.md
├── tools/             the 8 tools and their plumbing   → tools/README.md
└── ui/                rendering, permission prompt, REPL → ui/README.md
```

Dependency direction (never upwards): `cli → ui → agent → (llm, tools, permissions, audit) → config`.

---

## `__main__.py`

`python -m occ` calls `main()`, which imports `occ.cli` *inside* a `try`. If the import fails because
Windows Smart App Control blocked a native file, `appcontrol.explain_import_error` turns it into
advice instead of a traceback. The `[project.scripts]` entry point (`occ = "occ.__main__:main"`)
points here too, but use `python -m occ`: the `occ.exe` launcher itself can be blocked.

## `cli.py`

The Typer app. One command with options, no sub-commands yet (`invoke_without_command=True`, so
Phase 4 can add `occ sessions …` later).

| Option | Meaning |
|---|---|
| `-p, --prompt TEXT` | Headless: run one turn, print the answer to stdout, exit |
| `--yolo` | Run tool calls without asking (use only for trusted, scripted requests) |
| `--think / --no-think` | Override `agent.thinking` for this run |
| `--base-url URL` | Override `server.base_url` |
| `--version` | Print the version and exit |

Start-up order in `_start()`: load config → `LLMClient.server_info()` (exit 1 with advice if the
server is down) → `fall_back_if_bash_missing` → build the registry → headless or REPL.

`_build_agent()` is **the one place where the agent is wired together**: project root = the current
folder, `PermissionStore(<cwd>/.occ/permissions.json)`, `AuditLog(~/.occ/logs/tools.jsonl)` with one
random session id per process.

Headless specifics: the answer goes to stdout and everything else to stderr, so
`python -m occ -p "…" > answer.txt` captures only the answer. If stdin is not a terminal, there is
nobody to ask, so permission requests are denied (`no_terminal`). Exit codes: `0` answered, `130`
interrupted, `1` anything else.

Logging: `_setup_logging()` sends all library logs to `~/.occ/logs/occ.log` at INFO.
`_configure_streams()` makes stdout/stderr UTF-8 even when redirected.

## `config.py`

Configuration is a tree of pydantic models. Sources are merged **key by key**, later wins:

1. defaults (in the models below)
2. `~/.occ/config.toml` (user)
3. `<project>/.occ/config.toml` (project)
4. command-line options

Every model uses `extra="forbid"`, so a typo is an error. Errors name the source and the key, e.g.
`config file C:\…\.occ\config.toml: invalid value for 'shell.kind': Input should be 'powershell' or 'bash'`.

### Configuration reference

| Key | Default | Meaning |
|---|---|---|
| `server.base_url` | `http://127.0.0.1:8080` | llama-server address |
| `server.model` | `MiniCPM5-2B` | model alias sent in requests |
| `server.api_key_env` | `OCC_API_KEY` | **name** of the env var holding the key (never the key itself) |
| `server.connect_timeout_s` | `5.0` | connect timeout |
| `server.read_timeout_s` | `300.0` | read timeout (generation can be slow) |
| `sampling.temperature` | `1.0` | MiniCPM's recommendation |
| `sampling.top_p` | `0.95` | |
| `sampling.min_p` | `0.0` | must stay 0 (0.05 causes repetition) |
| `sampling.max_tokens` | `4096` | cap per reply, including reasoning |
| `agent.thinking` | `true` | thinking on by default (Phase 2 eval decision) |
| `agent.max_steps` | `25` | model requests per turn |
| `agent.max_consecutive_failures` | `4` | failed tool calls in a row before the turn stops (denials don't count) |
| `agent.tool_output_max_chars` | `4000` | default truncation of tool output sent to the model |
| `agent.tool_output_limits` | `{read_file = 8000, web_fetch = 6000}` | per-tool overrides |
| `shell.kind` | `bash` | `bash` (Git Bash) or `powershell`; falls back to PowerShell if Git Bash is missing |
| `shell.executable` | `powershell.exe` | PowerShell executable |
| `shell.bash_executable` | `C:\Program Files\Git\bin\bash.exe` | Git Bash executable |
| `shell.default_timeout_s` | `120` | per command, unless the model asks otherwise |
| `shell.max_timeout_s` | `600` | the most a command may ask for |
| `web.search_max_results` | `5` | |
| `web.search_timeout_s` | `15.0` | |
| `web.fetch_timeout_s` | `20.0` | |
| `web.fetch_max_bytes` | `3000000` | page bodies are cut here |
| `web.user_agent` | `occ/0.2 (local command-line agent)` | deliberately generic |

Example `.occ/config.toml`:

```toml
[shell]
kind = "powershell"

[agent]
thinking = false
tool_output_limits = { read_file = 12000, web_fetch = 6000 }
```

Note that a nested dict such as `tool_output_limits` is merged key by key too.
→ [Python `tomllib`](https://docs.python.org/3/library/tomllib.html)

## `permissions.py`

Decides whether a tool call may run. 🎬 [How a tool call is allowed](../docs/animations/permissions.html);
the full rules and their reasons are in [docs/SECURITY.md](../docs/SECURITY.md).

| Name | Role |
|---|---|
| `PermissionManager.check(tool, args, ctx) → PermissionDecision` | The decision, with a reason (`no_permission_needed`, `yolo`, `session`, `project`, `once`, `compound_all_allowed`, `denied_by_user`, `no_terminal`). Never raises. |
| `PermissionRequest` | What the prompt shows: summary, key, warning, offered `scopes`, preview, note. |
| `Choice` | The user's answer: `ONCE`, `SESSION`, `PROJECT`, `DENY`. |
| `PermissionStore` | `.occ/permissions.json`: atomic writes, corrupt file → empty + one warning. |
| `find_warning(text)` | Checks `RISKY_PATTERNS` and `LOCAL_ADDRESS_PATTERNS`. |
| `is_saveable(key)` | Only `run_command:` and `web_fetch:` keys, never mentioning `.occ`. |

The manager holds two sets: session keys (in memory) and project keys (loaded from the store at
start-up). `allowed_keys()` and `clear()` back the `/permissions` command.

## `audit.py`

`AuditLog.record(...)` appends one JSON line per tool call to `~/.occ/logs/tools.jsonl`; the agent
calls it for every call, including denied and refused ones. `summarize_args` replaces file contents
(`write_file.content`, `edit_file.old_string/new_string`, listed in `CONTENT_ARGS`) with
`{"chars": n, "sha256": "<16 hex>"}` and cuts other strings at 1,000 characters. Writing never raises.
An example line is in [docs/SECURITY.md §8](../docs/SECURITY.md#8-the-audit-log).

## `appcontrol.py`

`explain_import_error(exc)` returns advice if `exc` is an `ImportError` mentioning
"Application Control policy", else `None`. It imports only the standard library on purpose, so it
works even when other imports are the thing that failed. Used by `__main__.py`, `cli.py` and the
agent's tool boundary.
