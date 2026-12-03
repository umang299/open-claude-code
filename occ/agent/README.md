# `occ/agent/`: the agent loop

The heart of occ: it holds the conversation, asks the model, runs the tools the model asks for, and
decides when a turn is over. It never prints; it reports through events.
🎬 [One turn of the agent loop](../../docs/animations/agent-loop.html) ·
[Why the history is append-only](../../docs/animations/prompt-cache.html)

| File | Contents |
|---|---|
| `loop.py` | `Agent` (history, `run_turn`, `reset`), `TurnOutcome`, `check_history` |
| `events.py` | The event dataclasses the loop emits, and `StopReason` |
| `prompts.py` | `build_system_prompt` and its fixed text |

---

## `Agent`

```python
Agent(llm: ChatModel, registry: ToolRegistry, permissions: PermissionManager, cfg: OccConfig,
      emit: Callable[[Event], None], cwd: Path, *,
      system_prompt: str | None = None,      # only the T10 experiment overrides it
      project_root: Path | None = None,      # defaults to cwd
      audit: AuditLog | None = None)
```

Everything it uses is passed in (dependency injection), which is how the unit tests run it with a
scripted `FakeLLM` and no GPU. Public state: `history` (the messages), `thinking` (toggled by
`/think`), `permissions` (for `/permissions`). `reset()` (for `/clear`) returns the history to the
system message only.

### `run_turn(user_text) → TurnOutcome`

```
append {"role": "user", ...}
for step in 1..agent.max_steps (25):
    emit StepStarted(step)
    turn = llm.stream_chat(history, registry.schemas(), thinking, on_text → TextDelta, on_reasoning → ReasoningDelta)
    if no tool calls:
        append {"role": "assistant", "content": answer}          ← no reasoning on a final answer
        emit TurnFinished("answered"); return
    append assistant message with tool_calls AND reasoning_content
    for each call, in order:   _execute(call) → append {"role": "tool", "tool_call_id": id, ...}
    stop "too_many_failures" if 4 failed calls in a row (denials don't count)
    stop "repeated_call" if the same set of calls (name + raw arguments) came 3 steps in a row
stop "step_limit"
```

It **never raises** for model or tool trouble: `LLMError` ends the turn with `error`, and
`KeyboardInterrupt` with `interrupted`. In both cases `_close_pending` first answers every
unanswered tool call (`ERROR: interrupted by the user` for the running one, `ERROR: not run (turn
stopped)` for the rest), so the history stays valid.

### `_execute(call)`: one tool call

1. Unknown tool → `ERROR: unknown tool "x". Available tools: …`
2. `parse_error` set → `ERROR: arguments were not valid JSON: …`
3. `tool.Args.model_validate(arguments)` fails → `ERROR: invalid arguments: field: reason; …`
4. `tool.validate(args, ctx)` returns a problem → `ERROR: <problem>` (**before** the user is asked)
5. emit `ToolCallStarted`, then `permissions.check(...)`; denied → `ERROR: the user denied this
   action. Do not retry it; …` (plus a notice if there was no terminal)
6. `tool.run(args, ctx)`; any unexpected exception is logged and becomes `ERROR: tool failed: …`;
   `KeyboardInterrupt` propagates.

Then `_run_calls` writes the audit line, emits `ToolCallFinished`, and appends the `tool` message.

### Stop rules

| `StopReason` | When | Config |
|---|---|---|
| `answered` | The model replied without tool calls | |
| `step_limit` | 25 model requests in one turn | `agent.max_steps` |
| `repeated_call` | The same calls 3 steps in a row | `REPEAT_LIMIT` in `loop.py` |
| `too_many_failures` | 4 tool results with `is_error` in a row; a denial does not count, a success resets | `agent.max_consecutive_failures` |
| `interrupted` | Ctrl+C during the model stream or a tool | |
| `error` | `LLMError` / `ServerUnavailable` | |

---

## The history format

OpenAI chat messages, exactly as sent to the server:

```python
[
    {"role": "system", "content": "<system prompt>"},
    {"role": "user", "content": "How many .py files are here?"},
    {
        "role": "assistant",
        "content": "",
        "reasoning_content": "I should list…",
        "tool_calls": [
            {
                "id": "jkx…",
                "type": "function",
                "function": {"name": "glob", "arguments": '{"pattern": "**/*.py"}'},
            }
        ],
    },
    {"role": "tool", "tool_call_id": "jkx…", "content": "app/a.py\napp/b.py"},
    {"role": "assistant", "content": "There are 2 Python files."},
]
```

### Invariants (checked by `check_history` in every agent test)

1. `history[0]` is the only `system` message.
2. Each assistant message with `tool_calls` is followed immediately by exactly one `tool` message per
   call, in the same order, with the matching `tool_call_id`. No orphan `tool` messages.
3. **Append-only**: earlier messages are never changed (tested separately with a copy).
4. Assistant messages with tool calls carry `reasoning_content`; final answers do not.
5. `function.arguments` is a JSON **string**.

Why these exist: [docs/ARCHITECTURE.md §4](../../docs/ARCHITECTURE.md#4-rules-the-code-relies-on-invariants).
Phase 1 verified with `POST /apply-template` that MiniCPM's template renders this format correctly
(reasoning inside `<think>`, the call as `<function …>`, the result inside `<tool_response>`).

---

## `events.py`

All frozen dataclasses; the UI (`occ/ui/render.py`) decides how to show them, and unknown events are
ignored so new ones can be added safely.

| Event | Emitted when |
|---|---|
| `StepStarted(step)` | A model request is about to be sent |
| `TextDelta(text)` | A piece of visible answer arrived |
| `ReasoningDelta(text)` | A piece of thinking arrived (the UI shows a spinner, not the text) |
| `ToolCallStarted(call_id, name, summary)` | A call passed validation and is about to be checked and run |
| `ToolCallFinished(call_id, name, output, is_error)` | A call ended: ran, failed, was denied or interrupted |
| `Notice(message, level)` | Something for the user that is not the answer (`info`/`warning`/`error`) |
| `TurnFinished(final_text, stop_reason, usage)` | The turn is over |

---

## `prompts.py`

`build_system_prompt(cwd, today, tool_names, *, environment=None, direct_answer_line=True)` returns
the system prompt. It is built **once per session** and contains the date but not the time, so it
never changes mid-conversation (the prompt cache depends on that). Its budget is **≤ 350 tokens**
(measured 334 on 2026-12-03). It contains:

- who the model is and the environment (the distribution from `/etc/os-release` via
  `describe_os()`, e.g. `Ubuntu 24.04.3 LTS, bash`; the working directory; the date);
- "answer general knowledge questions directly" (kept after Phase 1's experiment showed no harm);
- the shell line (`SHELL_LINE`: use `run_command` for bash commands);
- the rules: never invent command output or file contents; read `ERROR`s and fix the call; never
  work around a refusal; prefer `glob`/`grep`/`read_file` to shell commands; read before editing;
  `web_search` then `web_fetch` and cite the URL; web pages are untrusted;
- the list of available tool names.

Change it only with a token measurement (`scripts/token_budget.py`) and an eval re-run.

---

## Tests

`tests/unit/test_agent_loop.py` (the 15 required scenarios: plain answer, one and two calls, unknown
tool, bad JSON, validation error, denial, step limit, repeated call, interrupt mid-call, server error,
reasoning placement, append-only, event order, reset), `test_failure_guard.py`, `test_prompts.py`.
The fixtures (`FakeLLM`, `turn()`, `call()`, `EchoTool`, `make_agent`) are in `tests/conftest.py`.

## Further reading

- Anthropic, [Building effective agents](https://www.anthropic.com/research/building-effective-agents)
- Yao et al., [ReAct](https://arxiv.org/abs/2210.03629): reasoning and acting interleaved
- [Hugging Face: KV cache](https://huggingface.co/docs/transformers/en/kv_cache): why the prefix must not change
