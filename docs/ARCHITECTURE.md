# Architecture

**Read this first** if you are coming back to occ after a while. It explains what the system is made
of, how one request flows through it, the rules the code relies on, and where to look next. Every
section links to the component README that goes deeper.

> 🎬 Prefer pictures? Open [`docs/animations/index.html`](animations/index.html) in a browser
> (double-click; works offline). Start with **One turn of the agent loop**.

---

## 1. What occ is

`occ` is a command-line coding and research agent in the style of Claude Code, built to run
**entirely on one Linux machine** (the reference machine: WSL2 Ubuntu-24.04 on a laptop):

- The model is **MiniCPM5-2B** (2.5B parameters), served locally by **llama.cpp's `llama-server`**
  on an RTX 3050 Ti with 4 GB of VRAM. Nothing leaves the machine except web searches and fetched
  pages. Why this model and these settings: [MODEL-SERVING.md](MODEL-SERVING.md).
- `occ` itself is a Python 3.12 package. It sends the conversation to the server, runs the tools the
  model asks for (shell commands, file reads and edits, web search and fetch), asks the user before
  anything risky, and shows the result in the terminal.

The project is built in phases by an intern under review; the plans live in [`plans/`](../plans/README.md)
and the evidence for every decision in `docs/phase*-*.md`.

| Phase | Scope | Status (2026-12-01) |
|---|---|---|
| 0 | Model serving spike: does the model run, how fast, how do tool calls come back | ✅ [findings](phase0-findings.md) |
| 1 | Core agent: package, config, streaming client, loop, `run_command`, permissions, REPL | ✅ [report](phase1-report.md) |
| 2 | File and web tools, eval suite, shell decision, saved permissions | ✅ built and closed out; keyboard demos pending ([report](phase2-report.md)) |
| — | Linux port: occ and the server on Linux only; Windows dropped (2026-12-03) | ✅ code and tests; Linux eval run pending ([plan](../plans/linux-port.md)) |
| 3 | Skills plugin (`SKILL.md`) | planned ([guide](../plans/phase-3-intern-guide.md)) |
| 4 | Long conversations (compaction) and saved sessions | planned |
| 5 | Hardening and a larger eval suite | planned |

---

## 2. The big picture

```
 ┌──────────────────────────── occ (Python, this repo) ────────────────────────────┐
 │                                                                                  │
 │  cli.py ── builds everything, picks headless (-p) or the REPL                    │
 │    │                                                                             │
 │    ├── ui/repl.py ── reads your input, slash commands (/help /clear /think …)    │
 │    ├── ui/render.py ── turns agent events into terminal output; permission prompt│
 │    │          ▲ events                                   │ ask()                 │
 │    │          │                                          ▼                       │
 │    └── agent/loop.py  Agent.run_turn ──────────► permissions.py PermissionManager│
 │          │  history (append-only)                        │  .occ/permissions.json│
 │          │                                               │                       │
 │          ├── llm/client.py LLMClient.stream_chat ───HTTP/SSE──┐                  │
 │          │                                                    │                  │
 │          ├── tools/registry.py ─► run_command (shell.py, proctree.py,             │
 │          │                         cmdparse.py) → bash in its own session        │
 │          │                     ─► read_file write_file edit_file glob grep       │
 │          │                         (files.py)                                    │
 │          │                     ─► web_search web_fetch (web.py, ddg.py)          │
 │          └── audit.py ── one JSON line per tool call → ~/.occ/logs/tools.jsonl   │
 │                                                                                  │
 └──────────────────────────────────────────────────────────┬───────────────────────┘
                                                            │ 127.0.0.1:8080, API key
                                  ┌─────────────────────────▼──────────────────────┐
                                  │ llama-server (llama.cpp b12774, CUDA)           │
                                  │ MiniCPM5-2B-Q8_0.gguf, 16K context, --jinja     │
                                  │ started by scripts/start_server.sh              │
                                  └─────────────────────────────────────────────────┘
```

### Components and where they are documented

| Component | Code | What it does | Docs |
|---|---|---|---|
| Entry point | `occ/__main__.py`, `occ/cli.py` | Parses options, loads config, checks the server, wires the agent, runs headless or the REPL | [occ/README.md](../occ/README.md) |
| Configuration | `occ/config.py` | Defaults → `~/.occ/config.toml` → `./.occ/config.toml` → command line | [occ/README.md](../occ/README.md#configpy) |
| Model client | `occ/llm/` | Streams `/v1/chat/completions`, reassembles tool calls, fallback XML parser | [occ/llm/README.md](../occ/llm/README.md) |
| Agent loop | `occ/agent/` | Holds the history, runs turns, enforces stop rules, emits events, builds the system prompt | [occ/agent/README.md](../occ/agent/README.md) |
| Tools | `occ/tools/` | The 8 tools, the `Tool` base class, the registry, and the process plumbing behind `run_command` | [occ/tools/README.md](../occ/tools/README.md) |
| Permissions | `occ/permissions.py` | Decides whether a call runs; risky patterns; saved project rules | [occ/README.md](../occ/README.md#permissionspy), [SECURITY.md](SECURITY.md) |
| Audit log | `occ/audit.py` | One line per tool call, without file contents | [occ/README.md](../occ/README.md#auditpy) |
| Terminal UI | `occ/ui/` | Rendering events, the permission prompt, the REPL and slash commands | [occ/ui/README.md](../occ/ui/README.md) |
| Model server | `scripts/start_server.sh`, `.local/` | the GGUF model, launch flags, the API key file | [MODEL-SERVING.md](MODEL-SERVING.md), [scripts/README.md](../scripts/README.md) |
| Evals | `evals/` | 16 scripted tasks run against the real model in a throwaway project copy | [evals/README.md](../evals/README.md) |
| Tests | `tests/` | Unit tests (fast, no GPU), slow tests (real shells), live tests (real server) | [tests/README.md](../tests/README.md) |
| Spikes | `spikes/` | The Phase 0 and Phase 1 experiments, kept as run | [spikes/README.md](../spikes/README.md) |

---

## 3. How one request flows through the system

This is `python -m occ -p "How many Python files are here?"`, end to end. File and function names
are real; open them alongside. 🎬 [Animated version](animations/agent-loop.html).

1. **Start-up** (`occ/__main__.py` → `occ/cli.py: main → _start`).
   - Output streams are switched to UTF-8; logging goes to `~/.occ/logs/occ.log` (never the terminal).
   - `load_config` merges the config sources. `shell_problem` checks that bash exists (exit 1 if
     not), and `install_exit_handlers` makes SIGTERM, SIGHUP and exit kill any running command.
   - `LLMClient.server_info()` calls `/health` and `/props` and reads the context size (`n_ctx`,
     16,384). If the server is down, occ prints how to start it and exits with code 1.
   - `ToolRegistry(default_tools())` builds the 8 tools. `_build_agent` creates the
     `PermissionManager` (with the project's saved rules), the `AuditLog`, and the `Agent`.
     The agent builds the **system prompt once** (`agent/prompts.py`) and puts it in `history[0]`.

2. **The turn starts** (`Agent.run_turn`). The user text is appended to the history.

3. **Step 1: ask the model** (`LLMClient.stream_chat`). The whole history plus the tool schemas
   go to `POST /v1/chat/completions` with `stream: true` and
   `chat_template_kwargs.enable_thinking` (on by default). The server's chat template turns this into
   MiniCPM's prompt format; its prompt cache skips the part it has already processed.

4. **The reply streams back** as server-sent events:
   `reasoning_content` deltas (shown as a "thinking…" spinner), `content` deltas (printed as they
   arrive), and `tool_calls` fragments, which are joined per `index` and decoded as JSON only after the
   stream ends. Result: an `AssistantTurn` (`llm/types.py`).

5. **No tool calls?** The answer is appended to the history (without its reasoning) and the turn
   ends with stop reason `answered`.

6. **Tool calls?** The assistant message (with `tool_calls` *and* `reasoning_content`) is appended,
   then each call is executed in order by `Agent._execute`:
   1. unknown tool / bad JSON / pydantic validation error → an `ERROR:` result for the model;
   2. `tool.validate()`: a call that cannot succeed is refused *before* asking the user;
   3. `PermissionManager.check()`: may allow silently, deny, or ask you (`ui/render.py: ask_permission`);
   4. `tool.run()`: returns a `ToolResult` (it never raises for expected problems);
   5. the call is written to the audit log, a `ToolCallFinished` event is shown, and **one `tool`
      message per call** is appended.

7. **Repeat from step 3** until the model answers without tools, or a stop rule fires
   (25 steps; the same call 3 times in a row; 4 failed calls in a row; Ctrl+C; a server error).

8. **Exit.** Headless mode prints only the answer to stdout (activity went to stderr) and exits
   `0` (answered), `130` (interrupted) or `1` (anything else).

The REPL (`python -m occ`) is the same agent and the same loop, called once per line you type;
the history persists across turns until `/clear`.

---

## 4. Rules the code relies on (invariants)

Break one of these and something fails far away from the change. Each has tests.

| # | Rule | Why | Where enforced |
|---|---|---|---|
| 1 | **The history is append-only.** Messages already sent are never edited, removed or reordered (only `/clear` resets it). | llama-server reuses its cache only for an identical prefix; an edit near the top means reprocessing up to 16K tokens (~4.5 s) per step. 🎬 [prompt cache](animations/prompt-cache.html) | `Agent`; `tests/unit/test_agent_loop.py` (append-only test) |
| 2 | **`history[0]` is the only system message**, built once per session, with the date but not the time. | Same as 1. | `prompts.py`, `check_history` |
| 3 | **Every tool call gets exactly one `tool` answer**, in order, with the matching `tool_call_id`: even when denied, failed, interrupted or skipped. | The chat template and the model expect pairs; a missing answer breaks the next request. | `Agent._run_calls`, `_close_pending`, `check_history` |
| 4 | **Reasoning is kept on tool-call messages and dropped from final answers.** | MiniCPM's template re-inserts it for tool-call turns only. Verified with `/apply-template` in Phase 1. | `_assistant_message`, `check_history` |
| 5 | **Tools never raise for expected problems**; they return `ToolResult(is_error=True)` with an `ERROR:` message the model can act on. Only `KeyboardInterrupt` propagates. | The model can correct itself; the turn keeps going. | `Tool` contract; `Agent._execute` catches the rest |
| 6 | **The agent never prints.** It emits events; only `ui/` and `cli.py` write to the terminal. Library code logs to `occ.log`. | Headless and REPL share the loop; tests can record events. | Layer rules (§5) |
| 7 | **Security checks fail closed.** If a containment, address, parse or permission check cannot decide, the answer is "ask" or "block". | The model is not trusted. | [SECURITY.md](SECURITY.md) |
| 8 | **Everything the model sees is budgeted.** System prompt ≤ 350 tokens; all tool schemas ≤ 1,200 tokens (measured 334 and 1,020). | It is sent on every request to a 2B model with a 16K window. | `scripts/token_budget.py` |
| 9 | **Dependencies stay pure Python where possible.** | Fewer build and platform problems (it began as a Windows Smart App Control rule). | `tests/unit/test_dependencies_load.py` |
| 10 | **Every network call and every subprocess has a timeout**, and a stopped command takes its whole process tree with it. | A hung call must never hang the agent; nothing may keep running after Ctrl+C. | Config values in `config.py`; `occ/tools/proctree.py`; `tests/unit/test_shell.py` |

---

## 5. Layering

Dependencies point downwards only:

```
cli.py ─────────► ui/ ──────► agent/ ──────► llm/, tools/, permissions.py, audit.py ──► config.py
   (wires)        (shows)      (decides)      (does)                                    (settings)
```

- `agent/` never imports `ui/`. It reports through `emit(Event)` and asks through the
  `PermissionManager` it was given.
- `tools/` never imports `agent/`. A tool sees only its arguments and a `ToolContext`.
- `permissions.py` imports `tools/base.py` (for `Tool`, `Scope`) and nothing above it.

**Dependency injection** is the testing strategy: `Agent` receives its model (`ChatModel` protocol),
registry, permission manager and `emit` callback, so unit tests use a scripted `FakeLLM`
(`tests/conftest.py`) and never need the GPU.

---

## 6. Files occ reads and writes at run time

| Path | Written by | Contents |
|---|---|---|
| `~/.occ/config.toml` | you | User settings (optional). See the config reference in [occ/README.md](../occ/README.md#configpy). |
| `<project>/.occ/config.toml` | you | Project settings; win over the user file. |
| `<project>/.occ/permissions.json` | occ (`[p]` answers) | Saved "always in this project" keys. Protected: changing it always asks. |
| `~/.occ/api_key` | `scripts/start_server.sh --new-key` | The model server's API key (0600), read by both the server and occ. |
| `~/.occ/history.txt` | prompt_toolkit | Your REPL input history (arrow-up). |
| `~/.occ/logs/occ.log` | `logging` | Diagnostic log, including tracebacks. First place to look when something breaks. |
| `~/.occ/logs/tools.jsonl` | `audit.py` | One JSON line per tool call: tool, arguments (contents hashed), decision, error, exit code, duration. |
| `.local/models/`, `.local/logs/` | you / scripts | GGUF files, server logs. Not code; never committed. |
| `$TMPDIR/occ-*.sh` | `shell.py` | The wrapped bash script for one command (0600); deleted after the run. |
| `$TMPDIR/occ-eval/…` | `evals/run.py` | Throwaway project copies for eval runs; deleted unless `--keep`. |

The project root is **the folder occ was started in** (`Path.cwd()`); file tools act freely only inside it.
Everything occ writes under `~/.occ` and `.occ` is private to the user (0700 folders, 0600 files).

---

## 7. Key decisions (and the evidence)

| Decision | Choice | Evidence |
|---|---|---|
| Language | Python 3.12 | Owner's preference; `.venv` already present |
| Model | MiniCPM5-2B instead of the originally planned Gemma-4-E2B | Model card: BFCL v4 66.6 vs 36.6, SWE-bench Verified 46.4 vs 2.0, half the parameters |
| Precision | Q8_0 GGUF, all 43 layers on the GPU | F16 is 5.04 GB and cannot fit 4 GB. [phase0-findings §7](phase0-findings.md); 🎬 [VRAM](animations/vram.html) |
| Platform | **Linux only** (native or WSL2); occ and the server on the same machine (since 2026-12-03) | Owner's decision: Windows is off the roadmap. Before that, the server already ran in WSL because Windows Smart App Control blocked the Windows llama.cpp ([issue](../content/issues/2026-12-02-smart-app-control-blocks-llama-server.md)). [plans/linux-port.md](../plans/linux-port.md) |
| Runtime | llama.cpp `llama-server`, Linux CUDA build | [MODEL-SERVING.md](MODEL-SERVING.md) |
| Server settings | 16K context, f16 KV cache (row B2): 62 tok/s, ~3,700 tok/s prefill | [phase0-findings §7](phase0-findings.md) |
| Tool-call format | Read `tool_calls` from the server; XML parser only as a fallback | Phase 0: 40/40 calls parsed by the server |
| Thinking | **On** by default | Phase 2 eval: 98.8% vs 82.5% pass rate ([phase2-report §5](phase2-report.md)) |
| Shell | **bash** | Phase 2 eval on Windows: Git Bash had 82% fewer failed calls than PowerShell (noise check 40/40 vs 33/40); on Linux bash is native |
| Web search | Own pure-Python client for DuckDuckGo's HTML page | Replaced `ddgs`, which needed native `lxml` (blocked by Smart App Control on Windows at the time) |
| API key | `~/.occ/api_key` (0600), passed to the server with `--api-key-file` | Command lines are readable by every local process; an env var is copied into every child |
| Git | No commits yet | Owner's instruction |

The full decision table, with dates, is in [plans/high-level-plan.md](../plans/high-level-plan.md).

---

## 8. Known issues worth knowing before you change things

- **The model's input changed in the Linux port** (2026-12-03): the system prompt says Linux and
  bash, and `RunCommandArgs` lost its docstring and its "PowerShell" field description (the Phase 3
  T0 fix, done early). The live tests pass and the token budget holds (334 / 1,020), but **the eval
  suite has not been re-run on Linux yet**; `phase2-final` was measured on Windows.
- **The web eval tasks (W1, W2) can pass without using the web**: their checks only look at the
  answer text. See [evals/README.md](../evals/README.md#known-weaknesses-of-the-checks).
- **The prompt rule "don't work around a refusal" is ignored** by the model in 2 of 3 runs; the
  permission prompt and the server API key are what actually stop it. [SECURITY.md](SECURITY.md).
- **`pydantic_core` is a native dependency** with no pure-Python fallback; it loads today under Smart
  App Control. If it is ever blocked, occ will not start.
- **Median turn time rose from 3.4 s to 5.0 s** between the T5 experiment and `phase2-final`; not yet
  explained.

---

## 9. Glossary

| Term | Meaning here |
|---|---|
| **Turn** | Everything that happens after one user message, until the answer (or a stop rule). |
| **Step** | One request to the model inside a turn. A turn has at most 25. |
| **History** | The list of OpenAI-format messages (`system`, `user`, `assistant`, `tool`) sent on every step. The model's only memory. |
| **Tool call** | A structured request from the model to run a tool, with an `id`, a `name` and JSON `arguments`. |
| **Prefill** | The server reading (processing) the prompt before it generates. Fast (~3,700 tok/s) but repeated every step unless cached. |
| **KV cache / prompt cache** | The server's stored attention state for tokens already processed. Reused when the next prompt starts with the same tokens. |
| **Thinking / reasoning** | MiniCPM's step-by-step text before the answer, returned separately as `reasoning_content`. |
| **GGUF, Q8_0, Q4_K_M** | llama.cpp's model file format, and 8-bit / ~4-bit quantization types. [MODEL-SERVING.md](MODEL-SERVING.md). |
| **Chat template** | The Jinja template inside the GGUF that turns messages and tool schemas into the model's text format. `--jinja` enables it. |
| **Project root** | The folder occ was started in. |
| **Permission key** | What an "always" answer remembers, e.g. `run_command:ls`, `web_fetch:docs.python.org`, `files:edit`. |
| **Scope** | How long an "always" lasts: `SESSION` (until exit) or `PROJECT` (saved in `.occ/permissions.json`). |
| **Risky pattern** | A regex in `permissions.py` (e.g. `rm -rf`, `.occ/`, a local IP) that forces a prompt with a warning. |
| **Compound command** | A shell line with `;`, `|`, `&&`, redirection or sub-expressions; allowed only if every command in it is allowed. |
| **Fail closed** | When unsure, refuse or ask rather than allow. |
| **Smart App Control (SAC)** | A Windows 11 feature that blocks unsigned native files. It shaped Phases 0–2 (no native dependencies, the server in WSL); occ no longer runs on Windows. |
| **Eval / variant / baseline** | A scored run of the task suite with given settings; a named configuration; the run new changes are compared against (`phase2-final`). |
| **Spike** | A short, time-boxed experiment whose output is knowledge, not product code. |
| **Headless** | `occ -p "…"`: answer once, print to stdout, exit. |

---

## 10. Further reading

- Anthropic, [Building effective agents](https://www.anthropic.com/research/building-effective-agents): the loop-plus-tools pattern occ follows.
- Yao et al., [ReAct: Synergizing Reasoning and Acting in Language Models](https://arxiv.org/abs/2210.03629): the idea behind interleaving reasoning and tool use.
- OpenAI, [Function calling guide](https://platform.openai.com/docs/guides/function-calling) and [chat streaming reference](https://platform.openai.com/docs/api-reference/chat-streaming): the API shape llama-server implements.
- [llama-server README](https://github.com/ggml-org/llama.cpp/tree/master/tools/server) and [llama.cpp function calling](https://github.com/ggml-org/llama.cpp/blob/master/docs/function-calling.md).
- [MiniCPM5-2B model card](https://huggingface.co/openbmb/MiniCPM5-2B) and its [chat template](https://huggingface.co/openbmb/MiniCPM5-2B/blob/main/chat_template.jinja).
