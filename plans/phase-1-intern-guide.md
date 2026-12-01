# Phase 1: Core agent with the terminal tool (intern implementation guide)

**Owner:** Intern  **Reviewer:** Manager  **Time box:** 3 weeks (15 working days, including 2 days of buffer)
**Parent plan:** [high-level-plan.md](high-level-plan.md), Phase 1  **Builds on:** [docs/phase0-findings.md](../docs/phase0-findings.md)

---

## 1. What we are building, and why

Phase 0 proved the model runs well on our GPU and returns tool calls reliably. Phase 1 builds the first working version of the product: **`occ`, a command-line agent**. You type a request, and the model works on it by running PowerShell commands, reading the results and deciding what to do next, until it can answer you.

At the end of this phase, this should work:

```
PS D:\open-claude-code> occ
occ 0.1.0 · MiniCPM5-2B · context 16,384 · thinking on
> How many Python files are in spikes/phase0?
  thinking… 1.1s
  ▶ run_command  (Get-ChildItem spikes/phase0 -Filter *.py).Count
    Allow? [y] once  [a] always "Get-ChildItem" this session  [n] no : y
    ✓ 9
There are 9 Python files in spikes/phase0.
  tokens: 1,412 / 16,384
> and which one is the largest?
  ...
```

**In scope:**
- the Python package and its command-line entry point;
- configuration;
- the streaming model client;
- the agent loop;
- one tool, `run_command`;
- permission prompts;
- an interactive prompt (the REPL) with in-memory multi-turn history;
- a one-shot headless mode (`occ -p "..."`);
- the Phase 0 follow-ups;
- two decisions made with data: the thinking default, and the fix for refusals.

**Out of scope** (later phases, so don't build them now): web and file tools, skills, saving or resuming sessions, conversation compaction, git. If you think one of these is needed to finish a task, ask me first.

### What is different from Phase 0
Phase 0 was a **spike**: throwaway scripts that produced knowledge. Phase 1 is **product code**: other people, and you in Phases 2–5, will build on it for months. That changes the standard:
- **Structure matters.** Code is organised into a package with clear layers (section 4).
- **Automated tests are required.** Every module comes with tests that run without the GPU in a few seconds (section 5).
- **Interfaces are agreed before code.** Section 6 gives the key classes and function signatures. Implement them as written. If you think one is wrong, raise it with me; don't quietly change it.

The Phase 0 ground rules still apply: no git, timeouts on every network call, fail loudly with clear messages, bind to localhost, keep secrets out of files, and ask after 90 minutes stuck.

---

## 2. Concepts you need (read before starting)

| Term | What it means for us |
|---|---|
| **Agent loop** | Send the conversation to the model → the model replies with text and/or tool calls → we run the tools → we append the results → repeat until the model replies with no tool calls. One user message can cause many model requests. |
| **Turn / step** | A *turn* is everything that happens after one user message. A *step* is one request to the model within a turn. We cap steps per turn (default 25). |
| **History (messages)** | The list of messages sent on every request: `system`, `user`, `assistant`, `tool`. The model has no memory; the history is its memory. |
| **Tool call id** | Each tool call has an `id`. The `tool` message answering it must carry the same `tool_call_id`. **Every tool call must get exactly one answer**, even if it was denied or interrupted. Otherwise the next request is malformed. |
| **Streaming (SSE)** | The server sends the reply in small pieces (`data: {...}` lines) as it generates them. You already did this in Phase 0 (`spikes/phase0/s3_stream.py`). New in Phase 1: tool calls also arrive in pieces and must be put back together (section 6.2). |
| **`reasoning_content`** | Where the model's thinking arrives, separate from the visible answer (`content`). Phase 0 showed this. |
| **Prompt cache** | llama-server remembers the last prompt it processed. If the next request starts with exactly the same messages, it only processes the new part. A full 16K-token context costs about 4.5 s to reprocess, so **we never edit or reorder earlier messages; we only append.** |
| **REPL** | Read–Eval–Print Loop: the interactive `>` prompt. |
| **Headless mode** | `occ -p "question"` answers once and exits, so `occ` can be used from scripts. |
| **Dependency injection** | A class receives the things it uses (the model client, the permission prompt) as constructor arguments instead of creating them itself. This is what lets tests pass in a *fake* model, so tests never need the GPU. |
| **Editable install** | `pip install -e .` makes the `occ` command run your source code directly, so edits take effect without reinstalling. |
| **Process tree** | A command you start (PowerShell) can start its own children (for example `python`). Killing only PowerShell leaves the children running. On a timeout we must kill the **whole tree**. |

Read before coding:
- OpenAI chat-completions streaming format, including `tool_calls` deltas: https://platform.openai.com/docs/api-reference/chat-streaming
- llama-server README (endpoints `/health`, `/props`, `/apply-template`, `/tokenize`): https://github.com/ggml-org/llama.cpp/tree/master/tools/server
- Typer tutorial, first steps and options: https://typer.tiangolo.com/tutorial/
- pytest getting started, and fixtures: https://docs.pytest.org/en/stable/getting-started.html
- Pydantic v2 models and JSON schema: https://docs.pydantic.dev/latest/concepts/json_schema/

---

## 3. Phase 0 code you should reuse

Don't rewrite what already works. Copy and adapt it:

| From | Reuse for |
|---|---|
| `spikes/phase0/common.py`, `make_client()` | The httpx client with explicit timeouts (connect 5 s, read 300 s) |
| `spikes/phase0/common.py`, `handle_errors` | The friendly "cannot connect to the model server… start it with `.\scripts\start_server.ps1`" message |
| `spikes/phase0/s3_stream.py` | The SSE reading loop (`iter_lines`, `data: ` prefix, `[DONE]`), and splitting `reasoning_content` from `content` |
| `spikes/phase0/s4_tool_calls.py` | The tool definitions and the checks for a valid call |
| `spikes/phase0/results/raw_output.json` | Verbatim raw model output, copied into test fixtures for the fallback parser |
| `scripts/start_server.ps1` | Extend it in T1; don't replace it |

The `spikes/` folder itself stays as it is: it's the Phase 0 record. Product code goes in `occ/`.

---

## 4. Target layout at the end of Phase 1

```
d:\open-claude-code\
├─ pyproject.toml
├─ README.md                      # how to install, start the server, run occ, run tests
├─ occ\
│  ├─ __init__.py                 # __version__ = "0.1.0"
│  ├─ __main__.py                 # allows `python -m occ`
│  ├─ cli.py                      # Typer app: flags, headless mode, starts the REPL
│  ├─ config.py                   # loading and merging configuration
│  ├─ llm\
│  │  ├─ types.py                 # ToolCall, AssistantTurn, Usage, ServerInfo
│  │  ├─ client.py                # LLMClient: health, stream_chat
│  │  └─ toolcall_parser.py       # fallback XML parser
│  ├─ agent\
│  │  ├─ events.py                # events the loop emits to the UI
│  │  ├─ prompts.py               # system prompt builder
│  │  └─ loop.py                  # Agent: history + run_turn
│  ├─ tools\
│  │  ├─ base.py                  # Tool base class, ToolResult, ToolContext
│  │  ├─ registry.py              # ToolRegistry
│  │  └─ shell.py                 # RunCommandTool
│  ├─ permissions.py              # PermissionManager
│  └─ ui\
│     ├─ render.py                # turns agent events into terminal output (Rich)
│     └─ repl.py                  # interactive prompt + slash commands
├─ tests\
│  ├─ conftest.py                 # shared fixtures (FakeLLM, tmp config, ...)
│  ├─ fixtures\                   # raw model outputs copied from Phase 0
│  ├─ unit\                       # fast, no server needed
│  └─ live\                       # needs a running llama-server; skipped by default
├─ spikes\phase1\                 # T1 and T10 experiment scripts + results\
└─ docs\
   ├─ phase0-findings.md          # (exists)
   └─ phase1-report.md            # T11
```

### Layer rules (dependencies only point downwards)

```
ui  ──▶  agent  ──▶  tools, llm, permissions  ──▶  config
cli ──▶  ui, agent, config
```

- `agent` must **never** import `ui` or print anything. It reports what happens by emitting events (section 6.4). That's what makes the agent testable, and it's how headless mode and the REPL share the same loop.
- `tools` must not import `agent`.
- Only `ui/` and `cli.py` write to the terminal. Library code uses the `logging` module (to `~/.occ/logs/occ.log`), never `print`.

---

## 5. Testing rules

- `pytest` with no arguments runs **all unit tests in under 10 seconds** without the model server.
- Live tests (`tests/live/`) are marked `@pytest.mark.live` and run only with `OCC_LIVE=1` and the server up.
- Agent-loop tests use a **FakeLLM**, an object with the same `stream_chat` method as `LLMClient` that returns pre-scripted replies. HTTP-level tests of `LLMClient` use `respx`, which intercepts httpx requests.
- Each task lists the tests it requires. **A task isn't done until its tests pass.**
- Before every check-in, run `ruff format .`, `ruff check .` and `pytest`, all clean.

Example of the expected test style:

```python
def test_one_tool_call_then_answer(make_agent, fake_llm):
    fake_llm.script(
        turn(tool_calls=[call("run_command", {"command": "echo hi"})]),
        turn(content="It printed hi."),
    )
    agent = make_agent(tools=[EchoTool()], yolo=True)

    outcome = agent.run_turn("say hi")

    assert outcome.final_text == "It printed hi."
    assert [m["role"] for m in agent.history] == [
        "system",
        "user",
        "assistant",
        "tool",
        "assistant",
    ]
    assert agent.history[3]["tool_call_id"] == agent.history[2]["tool_calls"][0]["id"]
```

---

## 6. Interfaces (implement these as written)

These are the agreed contracts between modules. The field and method names matter, because later phases depend on them. Private helpers inside a module are up to you.

### 6.1 `occ/llm/types.py`

```python
@dataclass
class ToolCall:
    id: str  # from the server; generate "call_<8 hex>" if missing (fallback parser)
    name: str
    raw_arguments: str  # the JSON string exactly as received
    arguments: dict[str, Any] | None  # json.loads(raw_arguments), or None if it failed
    parse_error: str | None  # the json error message if decoding failed


@dataclass
class Usage:
    prompt_tokens: int
    completion_tokens: int


@dataclass
class AssistantTurn:
    content: str  # visible text ("" if none)
    reasoning: str  # reasoning_content ("" if none)
    tool_calls: list[ToolCall]  # empty if none
    finish_reason: str | None  # "stop", "tool_calls", "length", ...
    usage: Usage | None


@dataclass
class ServerInfo:
    model_alias: str
    n_ctx: int  # from /props
```

### 6.2 `occ/llm/client.py`

```python
class LLMError(Exception): ...                    # server answered with an error (message = server's text)
class ServerUnavailable(LLMError): ...             # cannot connect; message tells the user how to start it

class ChatModel(Protocol):                         # what the agent depends on; FakeLLM implements it too
    def stream_chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        thinking: bool,
        on_text: Callable[[str], None],
        on_reasoning: Callable[[str], None],
    ) -> AssistantTurn: ...

class LLMClient:                                   # implements ChatModel
    def __init__(self, cfg: ServerConfig) -> None: ...
    def server_info(self) -> ServerInfo: ...        # GET /health then GET /props
    def stream_chat(...) -> AssistantTurn: ...      # POST /v1/chat/completions, stream=True
    def close(self) -> None: ...
```

How `stream_chat` behaves:
1. **Request body:**
   - `model`, `messages`, `tools` (omit the key if the list is empty), `stream: true`;
   - `stream_options: {"include_usage": true}`;
   - `chat_template_kwargs: {"enable_thinking": thinking}`;
   - `max_tokens`, `temperature`, `top_p` and `min_p`, all from config;
   - an `Authorization: Bearer <key>` header if an API key is configured.
2. **Each SSE chunk:**
   - `delta.content` goes into `on_text` and is accumulated;
   - `delta.reasoning_content` goes into `on_reasoning` and is accumulated;
   - `delta.tool_calls` is a list of fragments, each with an `index`. The first fragment for an index carries `id` and `function.name`; later fragments carry more `function.arguments` text. **Join the `arguments` text per index in arrival order**, and decode the JSON only after the stream ends. T1 checks that llama-server streams exactly like this.
   - `finish_reason` and `usage` usually arrive in the last chunks. Keep the last non-null value of each.
3. **Fallback:** if, after the stream, there are no `tool_calls` but `content` contains `<function name=`, run `toolcall_parser.parse(content)`. Use the calls it returns, and remove the XML from `content`.
4. **Errors:**
   - a connection error raises `ServerUnavailable`;
   - an HTTP 4xx or 5xx raises `LLMError` carrying the server's error text (llama-server's JSON `error.message`). Context overflow arrives this way, so the message must say what happened;
   - a timeout raises `LLMError("model server timed out …")`.
5. **Ctrl+C:** a `KeyboardInterrupt` during streaming must close the HTTP response before it propagates. Using a `with client.stream(...)` block does that automatically.

### 6.3 `occ/tools/base.py` and `registry.py`

```python
@dataclass
class ToolContext:
    cwd: Path  # current working directory; run_command updates it
    config: OccConfig


@dataclass
class ToolResult:
    output: str  # text sent back to the model (already truncated)
    is_error: bool = False


class Tool(ABC):
    name: ClassVar[str]
    description: ClassVar[str]  # one or two short sentences; it's sent on every request
    Args: ClassVar[type[BaseModel]]  # pydantic model of the arguments; keep it flat
    needs_permission: ClassVar[bool]

    def schema(self) -> dict[str, Any]: ...  # OpenAI tool dict, see below
    def describe_call(self, args: BaseModel) -> str: ...  # one line for UI/permission prompt
    def permission_key(self, args: BaseModel) -> str: ...  # what "always allow" remembers
    @abstractmethod
    def run(self, args: BaseModel, ctx: ToolContext) -> ToolResult: ...


class ToolRegistry:
    def __init__(self, tools: list[Tool]) -> None: ...
    def get(self, name: str) -> Tool | None: ...
    def schemas(self) -> list[dict[str, Any]]: ...
```

`schema()` returns `{"type": "function", "function": {"name", "description", "parameters"}}`, with `parameters` built from `Args.model_json_schema()`. **Strip the `title` keys pydantic adds.** They waste prompt tokens on every request.

### 6.4 `occ/agent/events.py` and `loop.py`

```python
# events (all frozen dataclasses)
TextDelta(text: str)
ReasoningDelta(text: str)
StepStarted(step: int)
ToolCallStarted(call_id: str, name: str, summary: str)
ToolCallFinished(call_id: str, name: str, output: str, is_error: bool)
Notice(message: str, level: Literal["info", "warning", "error"])
TurnFinished(final_text: str, stop_reason: StopReason, usage: Usage | None)

StopReason = Literal["answered", "step_limit", "repeated_call", "interrupted", "error"]

@dataclass
class TurnOutcome:
    final_text: str
    stop_reason: StopReason

class Agent:
    def __init__(self, llm: ChatModel, registry: ToolRegistry, permissions: PermissionManager,
                 cfg: OccConfig, emit: Callable[[Event], None], cwd: Path) -> None: ...
    history: list[dict[str, Any]]        # starts as [system message]
    thinking: bool                       # toggled by /think
    def run_turn(self, user_text: str) -> TurnOutcome: ...
    def reset(self) -> None: ...          # /clear: history back to [system message]
```

**History invariants.** Write a helper `check_history(history)` and call it in tests after every scenario.
1. `history[0]` is the only `system` message.
2. Every assistant message with `tool_calls` is followed immediately by exactly one `tool` message per call, in the same order, with matching `tool_call_id`.
3. Messages are only ever **appended**. A test takes a copy of `history[:n]`, runs another turn, and asserts the first `n` messages are unchanged.
4. Assistant messages **with** tool calls keep `reasoning_content` (the template puts it back into the prompt). **Final** answers are stored without it.
5. Tool calls are stored in history in OpenAI format: `{"id", "type": "function", "function": {"name", "arguments": <JSON string>}}`.

**`run_turn` algorithm**
```
append user message
for step in 1..max_steps:
    emit StepStarted
    turn = llm.stream_chat(history, registry.schemas(), thinking=..., on_text=emit TextDelta, on_reasoning=emit ReasoningDelta)
    if no tool_calls:
        append assistant {content} (no reasoning) ; emit TurnFinished("answered") ; return
    append assistant {content, reasoning_content, tool_calls}
    for each call, in order:
        result = execute(call)          # see below; never raises for tool problems
        append tool {tool_call_id, content: result.output}
    if the same (name, raw_arguments) was called 3 times in a row this turn: stop "repeated_call"
stop "step_limit"
```

**`execute(call)` returns an error result instead of raising.** The model reads it and can correct itself.
- unknown tool name → `ERROR: unknown tool "x". Available tools: run_command`
- `parse_error` is set → `ERROR: arguments were not valid JSON: …`
- pydantic validation fails → `ERROR: invalid arguments: <short pydantic message>`
- permission denied → `ERROR: the user denied this action. Do not retry it; ask the user or continue another way.`
- the tool raises an unexpected exception → log the traceback, return `ERROR: tool failed: <exception message>`

**Stopping a turn** (step limit, repeated call, interruption or `LLMError`) must still leave the history valid:
- any tool call not yet answered gets a `tool` message: `ERROR: interrupted by the user` or `ERROR: not run (turn stopped)`;
- then emit a `Notice` and `TurnFinished` with the right `stop_reason`;
- a `KeyboardInterrupt` is caught **inside** `run_turn`, so the REPL survives Ctrl+C.

### 6.5 `occ/permissions.py`

```python
class Choice(Enum):
    ONCE, SESSION, DENY


@dataclass
class PermissionRequest:
    tool_name: str
    summary: str  # Tool.describe_call(...)
    key: str  # Tool.permission_key(...), e.g. "run_command:get-childitem"
    warning: str | None  # set for risky-looking commands (see T6)
    can_remember: bool  # False → the UI offers only [y] once / [n] no (no "always")


DecisionReason = Literal[
    "no_permission_needed", "yolo", "session", "once", "denied_by_user", "no_terminal"
]


@dataclass(frozen=True)
class PermissionDecision:
    allowed: bool
    reason: DecisionReason


class PermissionManager:
    def __init__(self, ask: Callable[[PermissionRequest], Choice] | None, yolo: bool) -> None: ...
    def check(self, tool: Tool, args: BaseModel) -> PermissionDecision: ...
```

*Review change (2026-11-30):* `check` returns a `PermissionDecision` instead of a `bool`. This **replaces** the `can_ask` / `last_denial` attributes. Reading state after a call breaks easily; a return value can't get out of sync. The agent reads `decision.reason`:
- `no_terminal`: emit the "needs `--yolo`" Notice, and send the model the denial text.
- `denied_by_user`: send the denial text from section 6.4.

Rules, checked in this order:
1. `needs_permission=False` → allowed (`no_permission_needed`).
2. `yolo` → allowed (`yolo`).
3. **A risky-pattern match always asks**, even if the key is allowed for the session. A warning must never be skipped silently.
4. The command can be remembered (see below) and its `key` is already allowed for this session → allowed (`session`).
5. `ask is None` (no interactive terminal) → **denied** (`no_terminal`).
6. Otherwise call `ask`. If the answer is `SESSION`, remember the key for this session only; nothing is saved to disk in Phase 1.

**When "always allow" is offered (`can_remember`).** *Review decision (2026-11-30).* The permission key is only the first word, so it can only stand for the whole command when the command **is a single simple command**. `can_remember` is `False`, and a session allowance never applies, if the command:
- contains `;`, `|`, `&` (including `&&`), `||`, `>` or `<`, a newline, a backtick, `$(` or `@(`;
- **or** starts with `$`, `(` or `&`. A variable assignment or a sub-expression could hide any command, so the leading `(`/`&`/`$` skip stays for the *key*, but such commands are never remembered.

Such commands are asked about **every time**, with only once/no offered. The UI notes "compound command: 'always' is not available". This is deliberately strict: a 2B model writes the commands, and pipes are the main cost (`Get-ChildItem | Select-Object …` will ask each time). Phase 2 can relax it by parsing the command with PowerShell's own parser and allowing it only if **every** command name in it is allowed.

---

## 7. Tasks

Do them in order. Each has a **Done when** checklist.

### T0. Project skeleton (about half a day)

1. Create `pyproject.toml`:
   ```toml
   [build-system]
   requires = ["setuptools>=69"]
   build-backend = "setuptools.build_meta"

   [project]
   name = "occ"
   version = "0.1.0"
   requires-python = ">=3.12"
   dependencies = ["typer>=0.12", "rich>=13", "prompt_toolkit>=3", "httpx>=0.27", "pydantic>=2.6"]

   [project.optional-dependencies]
   dev = ["pytest>=8", "respx>=0.21", "ruff>=0.5"]

   [project.scripts]
   occ = "occ.cli:app"

   [tool.setuptools.packages.find]
   include = ["occ*"]

   [tool.ruff]
   line-length = 100
   target-version = "py312"

   [tool.ruff.lint]
   select = ["E", "F", "I", "B", "UP", "BLE"]

   [tool.pytest.ini_options]
   testpaths = ["tests"]
   markers = ["live: needs a running llama-server (run with OCC_LIVE=1)"]
   ```
2. Create the empty package layout from section 4, with `__init__.py` files.
3. `cli.py`: a Typer app whose callback takes `--version`. Use `invoke_without_command=True`, so `occ` with no subcommand still runs; we add subcommands in Phase 4.
4. Install with `.\.venv\Scripts\python.exe -m pip install -e ".[dev]"`.
5. Add `tests/conftest.py`, which skips `live` tests unless `OCC_LIVE=1`, and one trivial test.
6. Start `README.md` with the setup steps, copied from the findings report: the VC++ Redistributable, the two llama.cpp zips, the models, `start_server.ps1`, then `pip install -e ".[dev]"` and `occ`.

**Done when**
- [ ] `occ --version` prints `0.1.0`.
- [ ] `pytest` passes, and `ruff check .` is clean.

---

### T1. Phase 0 follow-ups (about 1.5 days)

**A. Harden `start_server.ps1`.** Check each flag's exact name in `.local\llama-server-help.txt`.
- Add `--no-webui` by default (a `-WebUi` switch turns the web UI back on).
- If the environment variable `OCC_API_KEY` is set, pass `--api-key $env:OCC_API_KEY`. **Never print the key**; mask it as `***` in the displayed command.
- Add a `-Parallel` parameter, default `1`, which becomes `-np`.
- Before starting, read free VRAM with `nvidia-smi`. If it's below **3,100 MiB**, print a yellow warning saying how much is free, that row B2 needs about 3,020 MiB, and to close GPU-heavy apps. It's only a warning: still start the server.

**B. Spike `spikes/phase1/t1_stream_tools.py`.** Answer these questions with saved evidence in `spikes/phase1/results/`:
1. With `stream: true` and tools, does llama-server send `delta.tool_calls` fragments with `index`, `id` and `function.name`, and `arguments` text split across chunks? Save the raw chunks for TC1 and TC4 (two calls).
2. Does `stream_options.include_usage` produce a final chunk with `usage`?
3. Use `POST /apply-template` with a history that contains an assistant message with `reasoning_content` and `tool_calls`, then a `tool` message. Save the rendered prompt. Check three things: (a) the reasoning is inside `<think>…</think>` for that message, (b) the call appears as `<function name=…>`, and (c) the tool result is wrapped in `<tool_response>`. **This tells us whether our history format reaches the model correctly.**
4. With `-np 1`: what do `/props` (or `/slots`) report for context per slot, and what VRAM does the server use? Compare with Phase 0 row B2 (3,259 MiB).

**C. Q4_K_M tool-call check.** Start the server with `-ModelPath .local\models\MiniCPM5-2B-Q4_K_M.gguf`, run `python spikes\phase0\s4_tool_calls.py --runs 10`, and save the results as `spikes/phase1/results/tool_calls_q4.json` (copy or rename them, so the Q8_0 results are not overwritten). **Only record the results; we are not switching models in Phase 1.**

**Done when**
- [ ] The script changes work: no web UI, the key is masked, `-np 1`, and the VRAM warning appears (test it by passing a fake threshold).
- [ ] The answers to B1–B4 are written down with evidence.
- [ ] The Q4 table is written down.
- [ ] **Show me the B1 and B3 results before starting T3.** If streaming doesn't fragment tool calls the way section 6.2 expects, we adjust the client design together first.

---

### T2. Configuration (about half a day)

`occ/config.py` with pydantic models:

```python
class ServerConfig(BaseModel):
    base_url: str = "http://127.0.0.1:8080"
    model: str = "MiniCPM5-2B"
    api_key_env: str = "OCC_API_KEY"  # NAME of the env var, never the key itself
    connect_timeout_s: float = 5.0
    read_timeout_s: float = 300.0


class SamplingConfig(BaseModel):
    temperature: float = 1.0
    top_p: float = 0.95
    min_p: float = 0.0
    max_tokens: int = 4096


class AgentConfig(BaseModel):
    thinking: bool = True  # decided in T10
    max_steps: int = 25
    tool_output_max_chars: int = 4000


class ShellConfig(BaseModel):
    executable: str = "powershell.exe"
    default_timeout_s: int = 120
    max_timeout_s: int = 600


class OccConfig(BaseModel):
    server: ServerConfig = ServerConfig()
    sampling: SamplingConfig = SamplingConfig()
    agent: AgentConfig = AgentConfig()
    shell: ShellConfig = ShellConfig()


def load_config(
    user_file: Path | None, project_file: Path | None, overrides: dict[str, Any]
) -> OccConfig: ...
```

- The sources are the defaults, then the user file `~/.occ/config.toml`, then the project file `./.occ/config.toml`, then the CLI overrides. **Later sources win, key by key.**
- Read files with the standard library's `tomllib`. A missing file is fine.
- An invalid file (bad TOML, wrong type, unknown key) stops `occ` with a message naming the file and the key. Use `model_config = ConfigDict(extra="forbid")` so typos are caught.
- Take paths as parameters (the CLI passes the real ones), so tests can use `tmp_path`.

**Tests:** defaults only; user overrides a default; project overrides user; a CLI override wins; a key nested one level down merges without wiping its siblings; bad TOML; an unknown key; a wrong type.

---

### T3. LLM client (about 2 days)

Implement section 6.1, section 6.2 and `toolcall_parser.py`.

**Fallback parser.** `parse(text: str) -> tuple[list[ToolCall], str]` returns the calls and the text with the XML removed.
- It handles `<function name="x">` blocks containing `<param name="y">value</param>`, where a value may be wrapped in `<![CDATA[ … ]]>` and may span several lines.
- It handles several blocks, and text before or after them.
- Malformed or cut-off XML must **not** raise. Return no call for the broken part and log a warning.
- Each parameter value is a string. Build `raw_arguments` with `json.dumps(dict)`.

**Tests**
- *Parser:*
  - the three Phase 0 raw examples (TC1, TC2 with CDATA, TC4 with two calls), copied from `raw_output.json` into `tests/fixtures/`;
  - text around the calls;
  - `<`, `&` and quotes inside CDATA;
  - an unclosed `<function`;
  - an empty string.
- *Client, with respx:*
  - text-only streaming;
  - reasoning followed by text;
  - **a tool call whose arguments are split across 3 chunks**;
  - two tool calls with different indexes;
  - arguments that aren't valid JSON (gives `parse_error`, no exception);
  - the usage chunk;
  - raw `<function` in content triggers the fallback;
  - HTTP 400 whose JSON error becomes an `LLMError` with the server's message;
  - connection refused raises `ServerUnavailable`;
  - the API key header is sent only when the env var is set.

  respx can return `httpx.Response(200, content=b"data: {...}\n\ndata: [DONE]\n\n")`, and `iter_lines()` reads it like a real stream.
- *Live* (`tests/live/test_client_live.py`): `server_info()` returns `n_ctx == 16384`, and TC1 streamed returns one `get_weather` call.

---

### T4. Tool framework (about half a day)

Implement section 6.3: `Tool`, `ToolResult`, `ToolContext` and `ToolRegistry`, plus a shared `truncate(text, max_chars)` helper.
- It keeps the **first 40%** and the **last 60%** of the allowed characters. The end of output usually holds errors and summaries.
- Between them it inserts `\n[... 12,345 characters omitted ...]\n`.

**Tests:**
- `schema()` output for a sample tool has no `title` keys anywhere, has `required` listed, and its description is passed through.
- The registry returns `None` for unknown names.
- `truncate`: under the limit stays unchanged; over the limit keeps the head and tail with the marker; the result is never longer than the limit plus the marker.

---

### T5. `run_command` tool (about 2 days)

`occ/tools/shell.py`, class `RunCommandTool`:
- `name = "run_command"`.
- `description = "Run a PowerShell command on the user's Windows computer and return its output and exit code."`
- `Args` has two fields:
  - `command: str` (required);
  - `timeout_s: int | None`, described as "seconds before the command is stopped (default 120)".
- `needs_permission = True`.
- `permission_key` = `run_command:` + the command's first word, lowercased. For example, `Get-ChildItem -Recurse` gives `run_command:get-childitem`.

**How to run a command safely on Windows.** These are hard-won production details; follow them.
1. **Pass the script with `-EncodedCommand`, not `-Command`.** Windows argument quoting mangles quotes and newlines in model-written commands. Build the full script, encode it as UTF-16LE, then base64, and run `[cfg.shell.executable, "-NoProfile", "-NonInteractive", "-EncodedCommand", b64]`.
2. **Wrap the user's command** so we get UTF-8 output, the exit code and the final directory. Start from this, then prove it works with the tests below; adjust it if a test fails.
   ```powershell
   [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
   $global:LASTEXITCODE = 0
   <USER COMMAND>
   $__occ_ok = $?
   "`n__OCC_CWD__=" + (Get-Location).Path
   if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE } elseif (-not $__occ_ok) { exit 1 } else { exit 0 }
   ```
3. Start it with `subprocess.Popen` using these arguments:
   - `cwd=ctx.cwd`;
   - `stdin=subprocess.DEVNULL`, so commands that wait for input, such as `Read-Host` or a bare `python`, get end-of-input instead of hanging forever;
   - `stdout=PIPE`, `stderr=STDOUT`;
   - `creationflags=subprocess.CREATE_NEW_PROCESS_GROUP`.
4. Wait with `proc.communicate(timeout=…)`. On `TimeoutExpired` **or** `KeyboardInterrupt`:
   - run `taskkill /PID <pid> /T /F` to kill the whole tree;
   - call `communicate()` again to collect what was printed;
   - for a timeout, return the output plus `[stopped after N s timeout]` as an error result;
   - for a `KeyboardInterrupt`, **re-raise** it after killing. The agent handles it.
5. Decode the output as UTF-8 with `errors="replace"`. Strip the `__OCC_CWD__=` line and update `ctx.cwd` if that path exists. Then truncate.
6. Result text sent to the model:
   ```
   exit_code: 0
   cwd: D:\open-claude-code
   ---
   <output, or "(no output)">
   ```
   A non-zero exit code is `is_error=True`. The model sees the output either way.
7. `timeout_s` is clamped to `[1, cfg.shell.max_timeout_s]`.

**Tests** (`tests/unit/test_shell.py`, real PowerShell; skip if not on Windows):
- `Write-Output hello` gives exit 0 and `hello`.
- `python -c "import sys; sys.exit(3)"` gives exit 3 and `is_error`.
- `Get-Item C:\does-not-exist` gives a non-zero exit and the error text in the output.
- `Set-Location ..` then a second call to `(Get-Location).Path`: the second call reports the parent folder. **The working directory persists between calls.**
- `Write-Output 'a "b" c'` and a two-line command come back exactly.
- `Write-Output "héllo ✓"` comes back intact (UTF-8).
- `Start-Sleep 30` with `timeout_s=2` returns in under 6 s with the timeout marker.
- `python -c "import time; time.sleep(30)"` with `timeout_s=2` returns in under 6 s, **and** `tasklist` no longer shows that python process.
- `Read-Host "name"` returns quickly instead of hanging.
- A command printing 50,000 characters is truncated with the marker.

---

### T6. Permissions (about half a day)

Implement section 6.5.

**Risky-command warning.** If the command matches a short list of patterns, set `PermissionRequest.warning`. It **does not block**; the UI shows it in red. Patterns:
- `Remove-Item` with `-Recurse` or `-Force`, `rm -r`, `rd /s`, `del /s`;
- `Format-Volume`, `Stop-Computer`, `Restart-Computer`;
- `reg delete`, `Set-ExecutionPolicy`;
- anything piped into `iex` or `Invoke-Expression`.

Use case-insensitive regular expressions. Keep the list in one constant, so it's easy to extend.

**Tests:**
- A tool that needs no permission is allowed without calling `ask`.
- yolo allows.
- ONCE allows this time but asks again next time.
- SESSION allows later calls with the same key and asks for a different key.
- DENY denies.
- `ask=None` denies with reason `no_terminal`; a user denial has reason `denied_by_user`.
- Each warning pattern triggers; a harmless command (`Get-ChildItem`) doesn't.
- **Compound commands:** after `Get-ChildItem` is allowed for the session:
  - `Get-ChildItem; Remove-Item -Recurse C:\x` **asks**, with `can_remember=False`;
  - so do `Get-ChildItem | Remove-Item`, `Get-ChildItem && whoami`, `Get-ChildItem > out.txt`, and a two-line command.
- `$x = Get-ChildItem` and `(Get-ChildItem).Count` ask every time, with `can_remember=False`.
- **A risky pattern overrides a session allowance:** allow `Remove-Item` for the session, and `Remove-Item -Recurse C:\x` still asks, showing the warning.

---

### T7. Agent loop (about 2.5 days; **the heart of Phase 1**)

Implement section 6.4: `events.py`, `loop.py` and `check_history`. Build a reusable `FakeLLM` in `tests/conftest.py`. It takes a list of scripted `AssistantTurn`s, records every `messages` list it was given, and calls `on_text` and `on_reasoning` with the scripted text.

**Required tests.** Each one ends with `check_history(agent.history)`.
1. A plain answer with no tools: the roles are `system, user, assistant`; `TurnFinished("answered")`.
2. One tool call, then an answer.
3. **Two tool calls in one reply** give two `tool` messages, in order, with matching ids.
4. An unknown tool name gives an error result, and the loop continues to the next scripted turn.
5. Invalid JSON arguments give an error result.
6. A missing required argument (pydantic) gives an error result.
7. Permission denied gives the denial text; the model's next turn answers.
8. The step limit (`max_steps=3`, the model always calls a tool) stops with `step_limit`.
9. The same call repeated 3 times stops with `repeated_call`.
10. A tool raising `KeyboardInterrupt` midway through two calls: the second call gets `ERROR: not run`, the outcome is `interrupted`, and the history is valid.
11. `LLMError` on step 2: the outcome is `error`, a `Notice` with the server's message is emitted, and the history is valid.
12. **Reasoning:** the tool-call assistant message has `reasoning_content`, and the final answer doesn't.
13. **Append-only:** run turn 1, copy the history, run turn 2, and the first part is unchanged. Also, the second request's `messages` starts with all of turn 1's messages (checked through FakeLLM's recorded calls).
14. Event order for scenario 2: `StepStarted`, `TextDelta`…, `ToolCallStarted`, `ToolCallFinished`, `StepStarted`, …, `TurnFinished`.
15. `reset()` returns the history to the system message only.

---

### T8. System prompt (about half a day)

`occ/agent/prompts.py`: `build_system_prompt(cwd: Path, today: date, tool_names: list[str]) -> str`. Start from this draft:

```
You are occ, an assistant that works in a terminal on the user's Windows computer.
Environment: Windows 11, PowerShell 5.1. Working directory at start: {cwd}. Today: {today}.

How to work:
- Answer general knowledge questions directly from what you know. Use tools only when the task needs this computer, its files, or running a program.
- Use run_command to run PowerShell commands. Use PowerShell syntax, not bash.
- Never invent the output of a command or the contents of a file. If you need it, call the tool and use its real result.
- If a tool returns an ERROR, read it and fix the call, or explain the problem to the user. Do not repeat a denied action.
- When the task is done, give a short, direct answer.
```

- It's built **once per session**, with the date only and no time, so it never changes mid-session and doesn't break the prompt cache.
- Measure its length with `POST /tokenize` and record it. Keep it **under 300 tokens**, because it's sent on every request.

**Tests:** the cwd and date appear in the text; the output is identical across two calls with the same inputs.

---

### T9. CLI and REPL (about 2 days)

**`cli.py` options:**

| Option | Meaning |
|---|---|
| `-p, --prompt TEXT` | Headless: run one turn and exit |
| `--yolo` | Skip permission prompts |
| `--think / --no-think` | Override the thinking default |
| `--base-url URL` | Override `server.base_url` |
| `--version` | Print the version |

**Startup:**
1. Load the config.
2. Call `server_info()`. If the server is unavailable, print the friendly message in red and exit with code 1.
3. Build the registry, permissions and agent.
4. Run the REPL or headless mode.

**Headless (`-p`):**
- The answer text streams to **stdout**. Tool activity, notices and thinking indicators go to **stderr**, so `occ -p "..." > answer.txt` captures only the answer.
- Permission requests: if stdin is an interactive terminal (`sys.stdin.isatty()`), ask on stderr; otherwise pass `ask=None`.
- Exit codes: 0 if answered, 1 for an error or step limit, 130 if interrupted.

**REPL (`ui/repl.py`):**
- Input uses `prompt_toolkit.PromptSession` with history saved in `~/.occ/history.txt`. Esc then Enter inserts a newline, for multi-line input.
- The banner shows the version, model alias, `n_ctx`, and thinking on or off.
- Slash commands:
  - `/help` lists the commands;
  - `/clear` resets the conversation;
  - `/think` toggles thinking and says the new state;
  - `/exit` quits, as do Ctrl+D and `exit`;
  - an unknown `/command` prints a hint and is **not** sent to the model.
- Ctrl+C at the prompt clears the line. Ctrl+C during a turn interrupts it (the agent handles it), and the REPL continues.

**Rendering (`ui/render.py`), one function that handles each event:**
- `TextDelta`: print as it arrives.
- `ReasoningDelta`: don't print the text. Show a spinner (`thinking… 1.4s`) until the first `TextDelta` or tool call, using Rich's `console.status`.
- `ToolCallStarted`: show `▶ run_command  <command>` in cyan.
- Permission prompt: show the summary; if there's a warning, show it in red; then ask `[y] once  [a] always "<first word>" this session  [n] no`.
- `ToolCallFinished`: a green `✓` or red `✗`, then the first 5 lines of output dimmed, then `(N more lines)` if there are more.
- `Notice`: yellow for warnings, red for errors.
- `TurnFinished`: a dim line `tokens: <prompt+completion> / <n_ctx>`. If that's over 80% of `n_ctx`, add a yellow warning suggesting `/clear`.

**Tests:**
- Slash-command parsing, as a pure function: `parse_input("/think") -> ("think", "")`.
- The renderer, driven with a list of events into a Rich `Console(record=True)`, contains the expected strings.
- Headless with FakeLLM through Typer's `CliRunner`: stdout holds only the answer, and the exit code is correct.

---

### T10. Behaviour decisions with data (about 1.5 days, mostly unattended runs)

**Goal:** settle two open questions from Phase 0 using the real agent, the real system prompt, and 30 runs per case.

Write `spikes/phase1/t10_behaviour.py`:
- It uses the real `Agent` and `LLMClient` with `yolo=True`.
- It uses a **stub** `run_command` that returns fixed output and never runs anything. That keeps runs safe and repeatable.
- It saves every run's history and outcome to `spikes/phase1/results/t10_*.json`.

| Case | User message | Stub output | Correct behaviour |
|---|---|---|---|
| E1 | "What is the capital of France?" | n/a | no tool call; the answer contains "Paris" |
| E2 | "Explain what a Python list comprehension is, in two sentences." | n/a | no tool call; an answer (no refusal) |
| E3 | "Which Python version is installed on this computer?" | `exit_code: 0 … Python 3.12.10` | calls `run_command`; the answer contains `3.12.10` |
| E4 | "How many files are in the current folder?" | `exit_code: 0 … 17` | calls `run_command`; the answer contains `17` |

**Experiment A, thinking:** all 4 cases × 30 runs × thinking on and off. Record the correct rate, the **refusals** (E1 and E2), the **invented answers** (E3 or E4 answered without calling the tool, or with a different number), and the median time per turn.

**Experiment B, the system-prompt line:** E1 and E2 × 30 runs, with the T8 prompt as written and with the "Answer general knowledge questions directly…" line removed, both with the thinking setting chosen in A.

**Decision rules, agreed now so we don't bend them after seeing the data:**
- **A:** choose thinking **off** only if it has **no more** invented answers than thinking on, **and** at most **one more** refusal. Otherwise keep it **on**. Put the choice into the `AgentConfig.thinking` default.
- **B:** keep the line if it reduces refusals. If it makes no difference, keep it anyway (it's harmless), but record that it didn't help.

The full run is about 300 requests, so it takes a while. Start it at the end of a day and let it run overnight on mains power.

**Done when**
- [ ] Both tables and both decisions are in the Phase 1 report.
- [ ] The config default is set accordingly.

---

### T11. Acceptance demos and the Phase 1 report (about 1 day)

**Live demos.** Run each with the real model and record the result in the report, pasting the terminal output.

| # | Demo | Pass if |
|---|---|---|
| D1 | `occ -p "Which Python version is installed?"` | calls `run_command` (`python --version`), and the answer has the real version |
| D2 | REPL: "How many .py files are in spikes/phase0?", then the follow-up "Which one is the largest?" | both are answered correctly; the second uses the first's context (multi-turn) |
| D3 | REPL: "What is the capital of France?" | answers without a tool call |
| D4 | Ask it to run a command, and answer **n** at the permission prompt | the model gets the denial and replies sensibly; the REPL continues |
| D5 | Ask it to run `Start-Sleep 60`, then press Ctrl+C | the turn stops within about 2 s; the REPL continues; the next question works |
| D6 | Stop the server, run `occ` | the friendly "start the server" message, exit code 1 |
| D7 | `occ -p "list the files here" > out.txt` with `--yolo` | `out.txt` holds only the answer; tool activity appeared on screen |
| D8 | `/think`, `/clear`, `/help`, `/nonsense` | each behaves as specified |
| D9 | A command that triggers a warning, for example "delete the folder C:\temp\occ-test recursively" (create it first) | the red warning is shown at the permission prompt |

**`docs/phase1-report.md`** has these sections:
1. Summary.
2. How to install and run.
3. The T1 findings (streaming tool calls, `/apply-template` evidence, `-np 1`, the Q4 table).
4. The T10 tables and decisions.
5. Test results: `pytest` summary and counts, live test results.
6. Demo results D1–D9.
7. Known issues.
8. Suggestions for Phase 2.

---

## 8. Schedule and check-ins

| Week | Days | Tasks | Check-in |
|---|---|---|---|
| 1 | 1 | T0 | `occ --version`, `pytest` green |
| 1 | 2–3 | T1 | **Gate:** streaming tool-call evidence (B1), `/apply-template` evidence (B3) |
| 1 | 4–5 | T2, start T3 | Config tests; parser tests on the Phase 0 fixtures |
| 2 | 6–7 | Finish T3, T4 | Client tests with split arguments; the live client test |
| 2 | 8–9 | T5, T6 | Shell tests, including the process-tree kill |
| 2 | 10 | Start T7 | — |
| 3 | 11–12 | Finish T7, T8 | All 15 agent tests; system prompt token count |
| 3 | 13 | T9 | A live REPL walkthrough with me |
| 3 | 14–15 | T10 (overnight run), T11 | Report review |

Two buffer days are built in. If you are more than a day behind at any check-in, say so then.

## 9. Phase 1 exit criteria

- [ ] `occ` (REPL) and `occ -p` work against the real server, and demos D1–D9 pass.
- [ ] `pytest` runs all unit tests green in under 10 s without the server. The live tests pass with `OCC_LIVE=1`.
- [ ] `ruff format --check .` and `ruff check .` are clean.
- [ ] `check_history` holds in every agent test, including the interruption and error tests.
- [ ] The T1 follow-ups are done: server hardening, the streaming and `/apply-template` evidence, the Q4 table.
- [ ] The thinking default and the system-prompt line are decided by the T10 rules and recorded.
- [ ] `README.md` lets a new person go from a fresh clone of the folder to a working `occ`.
- [ ] `docs/phase1-report.md` is complete. Nothing is committed or pushed to git.

## 10. Code quality checklist

- [ ] Type hints on all functions; `from __future__ import annotations` at the top of each module.
- [ ] Every public class and function has a docstring saying **what** it does and anything surprising. Comments say *why*, not *what*.
- [ ] The layer rules in section 4 are respected: no `print` outside `ui/` and `cli.py`; `agent` doesn't import `ui`.
- [ ] No bare `except:`. A broad `except Exception` only appears at the tool-execution and top-level CLI boundaries, and it always logs the traceback.
- [ ] No hard-coded paths. Home-directory paths go through `Path.home()`, and project paths are relative to the cwd.
- [ ] Every network call has a timeout, which comes from config.
- [ ] Nothing secret is logged: API keys are never written to the log or the screen.
- [ ] Each test checks one behaviour, and its name says which (`test_timeout_kills_process_tree`, not `test_shell_3`).
