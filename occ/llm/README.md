# `occ/llm/`: the model client

Talks to llama-server and turns its streamed reply into one `AssistantTurn`. The agent depends only
on the `ChatModel` protocol, so tests substitute a scripted fake. Server details (flags, endpoints,
the API key) are in [docs/MODEL-SERVING.md](../../docs/MODEL-SERVING.md).

| File | Contents |
|---|---|
| `types.py` | `ToolCall`, `Usage`, `AssistantTurn`, `ServerInfo`: plain dataclasses |
| `client.py` | `ChatModel` protocol, `LLMClient`, `LLMError`, `ServerUnavailable` |
| `toolcall_parser.py` | Fallback parser for MiniCPM's XML tool-call format |

---

## `ChatModel` and `LLMClient`

```python
class ChatModel(Protocol):
    def stream_chat(
        self,
        messages,
        tools,
        *,
        thinking: bool,
        on_text: Callable[[str], None],
        on_reasoning: Callable[[str], None],
    ) -> AssistantTurn: ...
```

`LLMClient(server_cfg, sampling_cfg)` implements it over one `httpx.Client` with explicit timeouts
(connect 5 s, read 300 s, write 30 s, pool 5 s). If `OCC_API_KEY` (or the variable named in
`server.api_key_env`) is set, every request carries `Authorization: Bearer <key>`; the key is never
logged. Use it as a context manager or call `close()`.

- `server_info()`: `GET /health` (must be 200) then `GET /props` → `ServerInfo(model_alias, n_ctx)`.
- `stream_chat(...)`: one streamed `POST /v1/chat/completions`. The request body is shown in
  [MODEL-SERVING.md §5](../../docs/MODEL-SERVING.md#5-what-the-server-speaks).

### How the stream is read

The reply is [server-sent events](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events/Using_server-sent_events):
`data: {json}` lines, ending with `data: [DONE]`. For each chunk:

| Field | Handling |
|---|---|
| `choices[0].delta.content` | appended to the answer; `on_text(piece)` called immediately |
| `choices[0].delta.reasoning_content` | appended to the reasoning; `on_reasoning(piece)` called |
| `choices[0].delta.tool_calls[]` | each fragment merged into a pending call **by `index`** (`_add_fragment`) |
| `choices[0].finish_reason` | last non-null value kept (`stop`, `tool_calls`, `length`) |
| `usage` | kept (arrives in a final chunk with empty `choices`, thanks to `stream_options.include_usage`) |
| `error` | raises `LLMError` with the server's message |

**Tool-call fragments.** Measured in Phase 1 (`spikes/phase1/results/t1_stream_TC4.json`): each call
arrives as about five fragments sharing an `index`. The **first** carries `id`, `type`,
`function.name` *and* the first piece of `arguments`; the rest carry only `arguments` text. Two calls
in one reply use indexes 0 and 1. After the stream ends, `_finish_call` joins the pieces and decodes
them with `json.loads`:

```
{"index":0,"id":"GBPj…","function":{"name":"get_weather","arguments":"{"}}
{"index":0,"function":{"arguments":"\"city\":"}}
{"index":0,"function":{"arguments":"\"Paris"}}          →  ToolCall(id="GBPj…", name="get_weather",
{"index":0,"function":{"arguments":"\""}}                       raw_arguments='{"city":"Paris"}',
{"index":0,"function":{"arguments":"}"}}                        arguments={"city": "Paris"})
```

Bad JSON never raises: the `ToolCall` gets `arguments=None` and `parse_error="…"`, and the agent
sends that error back to the model. Missing arguments become `{}`; a missing id becomes
`call_<8 hex>`. 🎬 [Animated](../../docs/animations/agent-loop.html) (step 4).

**Fallback.** If the stream produced no `tool_calls` but the text contains `<function name=`, the
text is handed to `toolcall_parser.parse` (below), and the XML is removed from `content`.

### Errors

| Situation | Raised | The agent then… |
|---|---|---|
| Cannot connect / connect timeout | `ServerUnavailable` (message says how to start the server) | ends the turn with `error` and shows the message |
| HTTP 4xx/5xx (e.g. context full) | `LLMError` with the server's `error.message` | same |
| Read timeout | `LLMError("model server timed out …")` | same |
| Ctrl+C during the stream | `KeyboardInterrupt` (the `with` block closes the response) | ends the turn with `interrupted` |

---

## `toolcall_parser.py`

The safety net for a server that does not parse MiniCPM5's tool calls (llama.cpp b12774 always
does: 40 of 40 in Phase 0). It reads:

```
<function name="write_file"><param name="path">hello.py</param><param name="content"><![CDATA[print("Hello")
]]></param></function>
```

`parse(text) → (calls, text_without_calls)`. Values may be CDATA (kept exactly) or plain text
(stripped). Several blocks and surrounding text are fine. An unclosed `<function` is treated as
cut-off output: it and the rest of the text are dropped, with a warning. It never raises.

Tested against the verbatim Phase 0 raw outputs in `tests/fixtures/phase0_raw_tc*.txt`.

Note: llama-server's native `/completion` endpoint returns `content` with these tags **stripped**
(they are special tokens). A raw-text parser must use the chat endpoint or `return_tokens`.

---

## `types.py`

| Type | Fields |
|---|---|
| `ToolCall` | `id`, `name`, `raw_arguments` (JSON string as received), `arguments` (decoded or `None`), `parse_error` |
| `Usage` | `prompt_tokens`, `completion_tokens` |
| `AssistantTurn` | `content`, `reasoning`, `tool_calls`, `finish_reason`, `usage` |
| `ServerInfo` | `model_alias`, `n_ctx` (context per slot) |

---

## Tests

`tests/unit/test_llm_client.py` (respx-faked streams: split arguments, two calls, bad JSON, usage,
fallback, HTTP errors, API key header), `tests/unit/test_toolcall_parser.py`, and
`tests/live/test_client_live.py` (real server: `n_ctx == 16384`, a streamed tool call).

## Further reading

- [OpenAI chat streaming reference](https://platform.openai.com/docs/api-reference/chat-streaming) (the `delta.tool_calls` shape)
- [OpenAI function calling guide](https://platform.openai.com/docs/guides/function-calling)
- [llama.cpp function calling](https://github.com/ggml-org/llama.cpp/blob/master/docs/function-calling.md)
- [httpx](https://www.python-httpx.org/) streaming responses; [respx](https://lundberg.github.io/respx/) for tests
