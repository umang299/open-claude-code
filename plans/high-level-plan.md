# open-claude-code — High-level execution plan

## Context
Build a local, Claude-Code-like agentic CLI that runs entirely on this laptop (Windows 11, Python 3.12 `.venv` already present, RTX 3050 Ti **4 GB VRAM**). The project folder is empty, so this is a new codebase.

- **P1:** an agentic CLI (a loop that reads, thinks, calls tools, observes the results and repeats), a skills plugin system, and tools for terminal, web search, web fetch and files.
- **P2:** multi-turn conversations with context management, and multiple saved sessions that can be resumed.

**Status (2026-11-30):**
- **Phase 0 is done.** See [docs/phase0-findings.md](../docs/phase0-findings.md). The model runs fully on the GPU at about 62 tokens/s, and llama.cpp returns tool calls already parsed.
- **Phase 1 is done.** See [docs/phase1-report.md](../docs/phase1-report.md). Manual keyboard checks (2026-11-30): three of four passed. **Ctrl+C during a running command failed**: on Windows, Python's `communicate()` wait can't be interrupted. The fix is the first task of Phase 2.
- **Phase 2 keyboard checks are recorded (2026-12-04); sign-off is pending the manager's review.** See [docs/phase2-report.md](../docs/phase2-report.md) §11 and [phase-2-closeout.md](phase-2-closeout.md). D4 failed on its first run and was re-run by the owner, who reports it done; the FAIL stays on record.
- **Phase 3 (skills) follows the close-out.** See [phase-3-intern-guide.md](phase-3-intern-guide.md).
- **Update 2026-12-03: occ now runs on Linux only** (WSL2 Ubuntu-24.04 on this laptop; Windows support dropped). Rows below that mention Windows, Smart App Control, Git Bash or `.ps1` scripts describe how things were decided, and are superseded where the "Platform" row says so.
- **Update 2026-12-04: the Linux port is done.** See [docs/linux-port-report.md](../docs/linux-port-report.md). The Linux eval rule (L8) failed on the first run (multi 70%) and passed on the re-run with `--repeat-penalty 1.05`, which the owner kept. The new Phase 3 baseline is `linux-final-b` (97.5%, web 80%), not `phase2-final-b`.
- **Phase 3 can start after Phase 2 sign-off and the merge of `linux-port` into `main`.**
- **Git (decision D1, 2026-12-04):** allowed on the branch `linux-port`. One commit per task; push at the end of each day. The intern never merges into `main` and never force-pushes; the owner merges after sign-off.

### Decisions already made
| Topic | Decision | Why |
|---|---|---|
| Language | **Python** | You work in Python; it matches the existing `.venv`. |
| Model | **openbmb/MiniCPM5-2B** (replaces gemma-4-E2B) | It has 2.5B parameters to Gemma's 5.1B. On its model card it scores higher than Gemma-4-E2B-it on tool use (BFCL v4 66.6 vs 36.6), coding agent (SWE-bench Verified 46.4 vs 2.0) and search agent tasks. It has native XML tool calls, a thinking mode, and a 128K context. Apache-2.0 license. |
| Precision / runtime | **Q8_0 GGUF (2.68 GB), fully on the GPU (43/43 layers offloaded), served by llama.cpp `llama-server` build b12774 (CUDA 12.4)** | F16 is 5.04 GB and can't fit in 4 GB. Q8_0 gives almost the same quality as F16 at the best speed this card allows. SGLang and vLLM are the backends MiniCPM recommends, but they are Linux-only. llama.cpp runs natively on Windows with CUDA. **Phase 0 measurements (row B2: 16K context, f16 KV cache):** 62 tok/s generation, about 3,700 tok/s prefill, 3.26 GB VRAM. |
| Where the server runs (2026-12-02) | **Inside WSL2 (Ubuntu-24.04), Linux CUDA build of llama.cpp b12774; the Windows build is no longer used.** `scripts/start_server.ps1` starts it through `wsl.exe`. | Windows Smart App Control blocks the unsigned Windows `llama-server.exe` ([issue](../content/issues/2026-12-02-smart-app-control-blocks-llama-server.md)). This supersedes "llama.cpp runs natively on Windows" in the row above. |
| Server defaults | **Row B2:** `-c 16384 -ctk f16 -ctv f16 --jinja -fa on --temp 1.0 --top-p 0.95 --min-p 0.0 --host 127.0.0.1 --port 8080`. Use **row B3** (`-c 32768 -ctk q8_0 -ctv q8_0`) when 32K context is needed; it costs about 10% generation speed. | Both measured in Phase 0. 32K with an f16 KV cache (row B4) overflows VRAM, and prefill becomes 5× slower. |
| Web search | **DuckDuckGo's HTML results page through our own small pure-Python client** (`occ/tools/ddg.py`), with no API key | Nothing to set up. Replaced the `ddgs` package in the Phase 2 close-out, because `ddgs` needs the native `lxml`, which Smart App Control blocks. The endpoint is unofficial, so all its parsing lives in one module. |
| Native code | **No native-code Python dependencies** without the manager's approval. Run `occ` as `python -m occ`, and the tests as `python -m pytest`. | Windows 11 Smart App Control is **on** on this machine. It has blocked `lxml`, and at times the pip-made `occ.exe` and `pytest.exe` launchers. Python itself (signed) and llama.cpp are not blocked. Other users may have it on too. Decided 2026-11-30 (keep it on). |
| Thinking default | **On** (`--no-think` and `/think` turn it off) | Phase 2 eval with the real tools: 98.8% vs 82.5% pass rate, and edits went from 70% to 100%. The median turn takes 3.4 s vs 1.7 s. This reverses Phase 1's "off", which came from a test with a stand-in tool. |
| Shell for `run_command` | **Git Bash** (`C:\Program Files\Git\bin\bash.exe`), falling back to PowerShell with a notice if it's missing | Phase 2 eval: the pass rates were within 10 points (82.5% vs 81.2%), and bash had 82% fewer failed tool calls (0.10 vs 0.55 per run). That met the pre-agreed rule. The model writes bash naturally. |
| Platform (2026-12-03) | **Linux only, native or WSL2.** occ and llama-server run on the same Linux machine; `run_command` is bash only (PowerShell backend removed); the server starts with `scripts/start_server.sh`; the API key lives in `~/.occ/api_key` and goes to the server as `--api-key-file`. | Owner's decision: Windows is off the roadmap. Supersedes the Windows parts of "Where the server runs", "Native code" (kept only as "prefer pure Python") and "Shell for `run_command`" (bash stays; Git Bash and the PowerShell fallback are gone). Details: [linux-port.md](linux-port.md). |
| Skills format | **Claude-Code-compatible `SKILL.md`** (YAML frontmatter with `name` and `description`, then a body) | MiniCPM already publishes agent skills in this format, so they work as test fixtures. |

> **Note, 2026-12-03: superseded.** occ and the model server now both run in WSL2 (Ubuntu-24.04), so the question below is answered: WSL is the platform. The SGLang benchmark stays an optional Phase 5 experiment.

**About WSL (you offered to install it):** it isn't needed for P1 or P2, and it doesn't solve the precision problem, because WSL sees the same 4 GB of VRAM.

| What WSL + SGLang would add | Why it isn't worth it now |
|---|---|
| SGLang's built-in `minicpm5` tool-call parser | llama.cpp already parses MiniCPM5's tool calls; Phase 0 confirmed this on 40 of 40 calls. |
| DSpark speculative decoding, which could speed up generation | It runs a second, draft model, and SGLang already reserves extra GPU memory up front. Together they're likely too tight on 4 GB. |
| FP8 weight-only builds through vLLM | — |

So: native Windows llama.cpp now. WSL + SGLang is an optional benchmark in Phase 5. Because the client only needs an OpenAI-compatible URL, trying it means changing one line of config.

The model client only talks to an **OpenAI-compatible endpoint**. Switching to F16 split across GPU and CPU, to MiniCPM5-1B, or to Gemma later is a config change, not a code change.

---

## Architecture

```
┌──────────── occ (Python CLI) ────────────┐        ┌──── llama-server (CUDA) ────┐
│ UI (prompt_toolkit + Rich streaming)     │        │ MiniCPM5-2B-Q8_0.gguf        │
│   └─ slash commands, permission prompts  │        │ --jinja (model chat template)│
│ Agent loop ── LLM client ────────────────┼─HTTP──▶│ /v1/chat/completions         │
│   │            └─ fallback XML parser    │        └──────────────────────────────┘
│   ├─ Tool registry: run_command,         │
│   │   web_search, web_fetch, read/write/ │
│   │   edit, glob, grep, skill            │
│   ├─ Skills loader (SKILL.md)            │
│   ├─ Context manager (budget, compaction)│
│   └─ Session store (JSONL per session)   │
└──────────────────────────────────────────┘
```

### Package layout (`~/open-claude-code`, WSL2 Ubuntu-24.04)
```
pyproject.toml                 # entry point: `occ = occ.cli:app`
scripts/start_server.sh        # launches llama-server with tuned flags (--api-key-file ~/.occ/api_key)
occ/
  cli.py                       # Typer: `occ`, `occ -p "..."`, `occ -c`, `occ -r [id]`, `occ sessions`
  config.py                    # ~/.occ/config.toml + ./.occ/config.toml (server url, sampling, ctx, permissions)
  llm/client.py                # httpx streaming chat client (OpenAI schema), sends `tools`, `chat_template_kwargs`
  llm/toolcall_parser.py       # FALLBACK only: parses MiniCPM5 `<function name="x"><param name="y">…</param></function>` + CDATA
                               #   if it ever appears in `content` (the server normally fills `tool_calls`)
  agent/loop.py                # the agentic loop (see below); emits events, never prints
  agent/events.py              # event types the loop sends to the UI (text, thinking, tool call, tool result, …)
  agent/prompts.py             # system prompt: identity, OS/cwd/date, tool rules, skills index
  agent/context.py             # token budgeting, tool-output truncation, conversation compaction
  tools/base.py                # Tool protocol: name, description, pydantic args model, needs_permission, run()
  tools/registry.py
  tools/shell.py               # the bash backend, timeout, output cap, cwd tracking
  tools/proctree.py            # process-group kill for timeouts, Ctrl+C and exit
  tools/cmdparse.py            # lists the command names in a compound bash command (bashlex)
  tools/web.py                 # web_search (via ddg.py) and web_fetch (httpx + BeautifulSoup + markdownify; blocks private/loopback addresses)
  tools/files.py               # read_file, write_file, edit_file (exact-string replace; read-before-write; keeps CRLF), glob, grep
  audit.py                     # one JSON line per tool call → ~/.occ/logs/tools.jsonl
  tools/ddg.py                 # pure-Python DuckDuckGo HTML results client (used by web_search)
  tools/skill.py               # `skill` tool: loads a skill body + folder path into context on demand
  skills/                      # model, loader (builtin < user < project), registry + index, project trust
  builtin_skills/              # shipped skills: web-research, python-project-scaffold
  sessions/store.py            # append-only JSONL + index.json (id, title, cwd, created, updated)
  permissions.py               # ask / once / session / project / deny; saved rules in .occ/permissions.json; --yolo
  ui/repl.py, ui/render.py     # input, slash commands, streaming markdown, tool-call panels, spinners
evals/                         # fixture project + scripted tasks + runner (starts in Phase 2, grows in Phase 5)
tests/
```
Dependencies: `typer rich prompt_toolkit httpx pydantic beautifulsoup4 markdownify bashlex pyyaml`; for development, `pytest respx ruff`. All are pure Python, except `pydantic-core`, which loads under Smart App Control, and PyYAML's optional speed-up, which falls back to pure Python. A load test guards this. Token counts come from the server's `usage` field and `/tokenize` endpoint, so no local tokenizer is needed.

**Setup:** see [docs/DEVELOPMENT.md](../docs/DEVELOPMENT.md) for occ and [docs/MODEL-SERVING.md](../docs/MODEL-SERVING.md) for the model server. The Windows prerequisites from Phase 0 no longer apply.

### The agentic loop (`agent/loop.py`)
1. Build the messages: system prompt, then the session history, then the new user message.
2. Stream from `llama-server` with the tool schemas attached. Show text as it arrives. The reasoning arrives separately in `reasoning_content`; show it as a collapsed "thinking…" indicator.
3. Get the tool calls from the response. **Main path:** read `message.tool_calls`, which llama.cpp fills reliably (Phase 0: 40 of 40). Each call's `function.arguments` is a JSON *string*, so decode it with `json.loads`; while streaming, it arrives in pieces that must be joined first. A reply can contain **several calls**. **Fallback:** only if `content` contains `<function name=`, run our XML parser on it.
4. For each call:
   - Check the arguments against the tool's pydantic model. If they're invalid, send the error back to the model as the tool result so it can retry.
   - Ask for permission if the tool needs it.
   - Run the tool, truncating its output (head and tail, about 4K characters).
   - Add an assistant message with the `tool_calls` and a `tool` message with the result.
5. Repeat until the model replies with no tool calls. Stop early at the step limit (default 25), when the same call repeats 3 times (loop detection), after 4 failed tool calls in a row (Phase 2; denials don't count), or on Ctrl-C, which cancels cleanly.
6. **Reasoning in history:**
   - On assistant messages that carry `tool_calls`, keep `reasoning_content`; MiniCPM's template puts it back into the prompt.
   - On final answers, drop it. The template expects old reasoning to be gone.
7. **History only grows at the end.** Never edit or reorder messages already sent. llama.cpp then reuses its prompt cache, and the agent loop doesn't re-read the whole context on every step (a full 16K prefill costs about 4.5 s). Compaction (Phase 4) is the only deliberate exception.

### Design rules for a 2B model
- Keep each tool description short and each argument schema flat. Every tool's definition is added to the prompt on every request.
- Load skill bodies only when needed. The system prompt lists only each skill's name and one-line description.
- Use the sampling settings MiniCPM recommends: `temperature=1.0, top_p=0.95, min_p=0.0`. Set `repeat_penalty=1.05` if responses start repeating themselves. All of these are configurable.
- Default context is 16K (row B2); 32K needs the 8-bit KV cache (row B3). These are measured, not guesses.
- **Thinking is on by default** (Phase 2 decision; see the table above). `/think` and `--no-think` turn it off.
- **If a tool refuses an action, the model must not try another way around it** (system-prompt rule, Phase 2 close-out). In Phase 2, the model tried `curl` after `web_fetch` refused `127.0.0.1`.
- **The system prompt says to answer general questions directly and use tools only when needed.** In Phase 1 there were 0 refusals in 120 runs with this prompt; the line stays, because it costs little.
- **Prefer dedicated tools over the shell.** Use glob, grep and read_file for looking at files, and edit_file and write_file for changing them. The shell is for running programs.
- **Token budget:** the system prompt (without skills) stays at or under 350 tokens, and all tool schemas together at or under 1,200 tokens. The skills section stays at or under 900 tokens at its maximum of 15 skills. All are measured with `/tokenize` whenever a tool or prompt changes. (Phase 2 measured 311 and 1,042.)
- **The system prompt never changes mid-conversation.** The skills index is built once per session; changes to skills take effect on `/clear` or restart.
- Cap `max_tokens` per reply (default 4096), because reasoning on hard questions can run past 1,000 tokens.

---

## Phases

### Phase 0: Model serving and spike (✅ done; [findings](../docs/phase0-findings.md))
- llama.cpp b12774 (CUDA 12.4) and the Q8_0 and Q4_K_M GGUFs are installed under `.local\`.
- `scripts/start_server.ps1` starts the server with row B2's settings.
- Results:
  - **Speed:** 62 tok/s generation and about 3,700 tok/s prefill. Time to first visible token is about 2.3 s with thinking on.
  - **Tool calls:** returned as parsed `tool_calls`. TC1–TC4 succeeded 10/10, the plain-question case TC5 8/10, and the round trip TC6 10/10.
  - **Thinking:** toggled per request through `chat_template_kwargs.enable_thinking`. The reasoning arrives in `reasoning_content`.

### Phase 1 (P1a): Core agent with the terminal tool (✅ done; [report](../docs/phase1-report.md), [intern guide](phase-1-intern-guide.md))
**Results:**
- `occ` works in REPL and headless modes, with 141 unit tests (8.8 s) and 2 live tests.
- Tool calls stream correctly, and the history format reaches the model correctly (checked with `/apply-template`).
- The prompt cache works.
- Thinking is off by default.
- The main open problem is the model writing bash or cmd syntax into PowerShell (handled in Phase 2).
- Keyboard checks: Ctrl+C during a command failed (fixed in Phase 2, task T0); the other three passed.

**Original scope:**
- **Phase 0 follow-ups:**
  - Harden `start_server.ps1`: add `--no-webui`, take `--api-key` from an environment variable, and test `-np 1` (a single slot).
  - Check whether streaming works together with tool calls.
  - Rerun the tool-call tests on Q4_K_M.
- **Build:**
  - the package skeleton, config, the streaming LLM client, the fallback XML parser (with Phase 0's raw outputs as test fixtures), and the agent loop;
  - the `run_command` tool, permission prompts (once / always this session / deny, plus `--yolo`), and the Rich UI.
- `occ` opens a REPL with in-memory multi-turn history. `occ -p "..."` runs one prompt and exits.
- Slash commands: `/help /clear /think /exit`. Token usage is shown after each turn.
- **Decide with data:** the thinking default (30-run test), and whether the system-prompt line fixes the TC5 refusals.

### Phase 2 (P1b): Web and file tools, first eval suite, shell decision ([intern guide](phase-2-intern-guide.md), [report](../docs/phase2-report.md), [close-out](phase-2-closeout.md))
**Results:**
- All 8 tools work; 322 unit tests pass.
- Eval baseline: 81.2% on PowerShell; 98.8% on Git Bash with thinking on. Both decisions followed the pre-agreed rules.

**Close-out (decided 2026-11-30):**
- **Remove native dependencies.** Use BeautifulSoup and markdownify instead of trafilatura, our own DuckDuckGo client instead of ddgs, and `python -m occ`.
- **Loopback and private addresses in shell commands:** a risky-command warning, a system-prompt rule, and `OCC_API_KEY` on the model server.
- **Small fixes:** the Git Bash fallback; asking again on an unknown permission key; tests split so the default run stays under 15 s.
- **An eval re-run** (`phase2-final`) and the manager's keyboard demos.

**Original scope:**
- **Phase 1 carry-overs:**
  - the keyboard checks, written up as `docs/manual-checks.md` so every phase runs them;
  - the tool-call audit log;
  - the consecutive-failure guard;
  - broader risky-command warnings, including any mention of `.occ`.
- **File tools:** `read_file`, `write_file`, `edit_file`, `glob`, `grep`.
  - Paths resolve against the agent's cwd.
  - Reads inside the project need no prompt; anything outside the project asks.
  - Writes require the file to have been read first and not changed since.
  - Edits keep the file's encoding, BOM and CRLF.
  - `.occ`, `.git` and `.venv` are protected.
- **Web tools:**
  - `web_search` (ddgs) needs no prompt.
  - `web_fetch` asks per host. It refuses loopback, private and link-local addresses, including after redirects, and labels its output as untrusted.
- **Eval suite (`evals/`):** 16 tasks with the real tools in a fresh copy of a fixture project, plus automatic checks and a baseline table.
- **Decisions by pre-agreed rules:** PowerShell vs Git Bash, then thinking on vs off on the winner. There's a manager gate before the permission work.
- **Permissions:**
  - "always in this project" is saved to `.occ/permissions.json`;
  - a compound command is allowed only if **every** command in it is allowed (found by parsing, never by running it);
  - `/permissions` lists and clears the allowances;
  - `.occ` changes always ask.

### Phase 3 (P1c): Skills plugin ([intern guide](phase-3-intern-guide.md))
- **Format:** the same as Claude Code and MiniCPM: a `SKILL.md` with YAML frontmatter (`name`, `description`) and a markdown body. Two real MiniCPM skills are test fixtures.
- **Sources:** built-in, then user (`~/.occ/skills`), then project (`.occ/skills`). Project beats user beats built-in. Bad skills produce issues, never crashes.
- **Project trust:** a project's skills load only after the user agrees. The agreement is tied to a fingerprint of every file under `.occ/skills/`, so any change asks again. Headless runs need `--trust-project-skills`.
- **How the model uses skills:**
  - a short index (name and shortened description) goes into the system prompt;
  - the `skill(name)` tool returns the body, the folder path and a file list;
  - `/skills`, `/skills reload` (takes effect on `/clear`) and `/<skill-name> <arguments>`.
  - With no skills, there's no tool and no index, so the token cost is zero.
- **Built-in skills:** `web-research` and `python-project-scaffold`.
- **Eval:** 4 skill tasks (triggering, slash use, a bundled script, and not triggering on an unrelated question). Targets are agreed in advance, and the Phase 2 tasks must stay within 5 points of `phase2-final`.

### Phase 4 (P2): Multi-turn conversations and sessions
- **Multi-turn:** history already persists across REPL turns (Phase 1). On top of that, add a token budget using `usage` and the server's `/tokenize`, and automatic compaction: when history passes about 75% of the context, the model summarises older turns into a summary message. Add `/compact` and `/context` (shows usage).
  - Compaction rewrites history, so the next request pays a full prefill. Compact rarely and in one go, not a little on every turn.
- **Sessions:** store one JSONL file per session at `~/.occ/sessions/<cwd-hash>/<id>.jsonl`, with an index holding a title (taken from the first prompt), cwd and timestamps.
  - CLI: `occ -c` continues the last session in this folder, `occ -r` opens a picker, `occ -r <id>` resumes that session, and `occ sessions list|delete`.
  - REPL: `/new /sessions /resume <id> /rename`.

### Phase 5: Hardening and evaluation
- Grow the Phase 2 eval suite (`evals/`, 16 tasks) to about 30: add skill use, resuming a session, and longer multi-step tasks. Each task is scored pass/fail so prompt changes can be measured.
  - Start it from the behaviours Phase 0 found: refusing plain questions when tools are offered, and inventing a tool result instead of calling the tool.
- Tune the system prompt and tool descriptions against the eval results. Retry malformed tool calls automatically once.
- Decide on Q4_K_M: it's 45% faster and uses 1 GB less VRAM. Switch only if its eval pass rate matches Q8_0's.
  - Phase 1's check (Q4 valid in 48 of 60 runs vs Q8's 58 of 60; TC5 2/10 vs 8/10) used a 1,024-token cap, and 8 of Q4's failures were reasoning cut off by that cap. Re-test with the agent's 4,096 cap before concluding.
- Optional backend benchmark:
  - Try llama.cpp's own speculative decoding (a small draft model generates tokens ahead and the main model verifies them) with `MiniCPM5-2B-DSpark-GGUF`. llama.cpp v1.1.0 lists a `draft-dspark` method for this.
  - Try WSL2 + SGLang (FP8 or GPTQ, with DSpark).
  - Compare tokens per second and eval pass rate against the Phase 0 baseline. Switch only if one clearly wins.

---

## Verification
- **Unit tests (pytest):**
  - The fallback XML parser: one call, several calls, CDATA, special characters, malformed or truncated output. Use Phase 0's verbatim raw outputs as fixtures.
  - Assembling streamed `tool_calls` pieces into complete calls.
  - Tool argument validation.
  - Each tool: `run_command` timeouts, process-tree kill and output cap; edit-file uniqueness; glob and grep.
  - Skill discovery and frontmatter parsing.
  - Session round-trip.
  - Context truncation and compaction.
- **Eval suite (from Phase 2):** `python -m evals.run --variant <name> --runs 5` runs the scripted tasks with the real model and real tools in a throwaway copy of `evals/fixture_project`. Every setting or prompt change is compared on this suite.
- **Agent-loop integration tests:** run against a fake LLM object that returns scripted replies, so the loop is tested deterministically without the GPU. The HTTP client itself is tested against a mocked endpoint (`respx`).
- **Live end-to-end runs with `llama-server`:**
  1. `occ -p "create hello.py that prints the date, then run it"`: the file is written, `run_command` runs it, and the output appears.
  2. `occ -p "what is the latest stable Python release? cite the source"`: `web_search` then `web_fetch`, and the answer includes a URL.
  3. A skill invocation through `/web-research <topic>`.
  4. Start a session, exit, run `occ -c`, and ask a follow-up that depends on earlier turns.
  5. Start a long conversation and confirm `/context` shows compaction triggering.
  6. Watch `nvidia-smi` while running to confirm all layers stay on the GPU.

## Risks and mitigations
- **The model's behaviour around tools** is the main risk; Phase 0 showed speed and call formatting are fine.
  - In Phase 0, it refused a plain question with tools present (2 of 10) and invented a tool result with thinking off (1 of 5). Phase 1's product prompt showed neither problem in 120 runs.
  - The open problem is shell-language mismatch.
  - Mitigations: dedicated file tools, the shell experiment, the failure guard, arguments checked with errors sent back to the model, the eval suite, and the option to switch to a bigger model or a remote endpoint via config.
  - Phase 2 settled the shell mismatch (Git Bash), and thinking raised the eval pass rate to 98.8%. The remaining risk is skill triggering at 2B; Phase 3 measures it against agreed targets.
- **Untrusted web content (prompt injection) and SSRF.**
  - A fetched page may tell the model to do something harmful.
  - Mitigations:
    - output is labelled as untrusted;
    - every action that changes something still needs approval, and `.occ` changes always ask;
    - `web_fetch` blocks internal addresses.
  - A residual risk remains: with no approval needed for `web_search`, the model could put private text into a search query.
- **Windows Smart App Control blocks native code** (historical: occ no longer runs on Windows). Mitigations were: no native-code dependencies (guarded by a load test), `python -m occ` instead of the `.exe` launchers, and a clear message when a block happens. **Update 2026-12-02:** Smart App Control began blocking the unsigned Windows llama.cpp build (`llama-server.exe`), so the model server was moved into WSL2 and the Windows build is no longer used ([issue](../content/issues/2026-12-02-smart-app-control-blocks-llama-server.md)).
- **The shell reaching local services** (Phase 2: `curl` to the model server after `web_fetch` refused). Mitigations: a risky-command warning that always asks, a system-prompt rule against working around refusals, and `OCC_API_KEY` on the server.
- **Untrusted project skills.** A downloaded project's `.occ/skills` could carry harmful instructions or scripts. Mitigations: trust is asked before loading and is invalidated by any file change; scripts still go through `run_command` permissions; the model can't write to `.occ` without a warning.
- **The model overwriting or damaging files.** Mitigations: read-before-write with a check that the file hasn't changed, diffs in the permission prompt, and project containment.
- **A llama.cpp update could stop parsing tool calls.** This is unlikely, because Phase 0 saw 40 of 40 parsed. Mitigation: the fallback XML parser, and recording the build number in the findings report.
- **4 GB of VRAM limits context and headroom.** About 0.8 GB is free at row B2, and other GPU apps can push it over. Mitigations:
  - the 8-bit KV cache for 32K, truncated tool output, and automatic compaction;
  - a free-VRAM warning when the server starts.
- **Running shell commands is risky.** Mitigations: a permission prompt by default, timeouts with process-tree kill, and an output cap.
- **llama-server's defaults are open.** It runs with no API key, CORS open to all origins, and the web UI on. Mitigations: bind to `127.0.0.1`, add `--no-webui`, and give the key by file: `--api-key-file ~/.occ/api_key` (the key never appears on a command line; see [linux-port.md](linux-port.md)).
