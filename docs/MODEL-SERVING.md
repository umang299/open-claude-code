# Model serving: llama.cpp, MiniCPM5-2B and the 4 GB GPU

**Written for:** a developer who needs to start, tune or debug the model server, or understand why it
is set up the way it is. The measurements come from [phase0-findings.md](phase0-findings.md) and
[phase1-report.md](phase1-report.md).

🎬 Animations: [Fitting the model into 4 GB](animations/vram.html) ·
[Why the history is append-only (prompt cache)](animations/prompt-cache.html)

---

## 1. The pieces

| Piece | Where | Version / size |
|---|---|---|
| Model | `.local/models/MiniCPM5-2B-Q8_0.gguf` (or `~/models/`) | 2.68 GB, SHA-256 `c5415f89…ba078` ([Hugging Face](https://huggingface.co/openbmb/MiniCPM5-2B-GGUF)) |
| Alternative model | `.local/models/MiniCPM5-2B-Q4_K_M.gguf` | 1.56 GB; not used (fails more tool-call checks) |
| Server | `~/llama.cpp/build/bin/llama-server` | llama.cpp build `b12774` (commit `171527522`), built with CUDA |
| Launcher | [`scripts/start_server.sh`](../scripts/README.md) | all the flags below, with checks |
| GPU | NVIDIA RTX 3050 Ti Laptop (the reference machine) | 4,096 MiB; driver 610.60 (CUDA 13.3) |

occ and the server both run on Linux, on the same machine: occ reaches the server at
`127.0.0.1:8080`. The reference machine runs both inside **WSL2 (Ubuntu-24.04)** on a Windows
laptop; a native Linux install works the same way. (Until 2026-12-03 occ ran on Windows and only the
server ran in WSL, because Windows Smart App Control blocked the Windows build of llama.cpp:
[the issue](../content/issues/2026-12-02-smart-app-control-blocks-llama-server.md).)

## Setting up the server

Once per machine. On **WSL2**: install it from an Administrator PowerShell with
`wsl --install -d Ubuntu-24.04` (`wsl -l -v` must show VERSION 2), and **never install an NVIDIA
driver inside Linux**: WSL uses the Windows driver. On **native Linux**: install the NVIDIA driver
from your distribution first.

1. **GPU visible from Linux:** `nvidia-smi` lists the GPU. (`scripts/check_env.sh` shows the details.)
2. **Build tools and the CUDA toolkit** (the commands below are for WSL; on native Ubuntu use the
   `ubuntu2404` repository instead of `wsl-ubuntu`):
   ```bash
   $ sudo apt update && sudo apt install -y build-essential cmake git curl libcurl4-openssl-dev
   $ wget https://developer.download.nvidia.com/compute/cuda/repos/wsl-ubuntu/x86_64/cuda-keyring_1.1-1_all.deb
   $ sudo dpkg -i cuda-keyring_1.1-1_all.deb && sudo apt update
   $ sudo apt install -y cuda-toolkit-12-9   # the highest version not above the driver's CUDA (13.3)
   $ echo 'export PATH=/usr/local/cuda/bin:$PATH' >> ~/.bashrc && source ~/.bashrc
   ```
3. **llama.cpp, the same build as measured in Phase 0:**
   ```bash
   $ git clone https://github.com/ggml-org/llama.cpp ~/llama.cpp && cd ~/llama.cpp
   $ git checkout b12774                      # or: git checkout 171527522
   $ cmake -B build -DGGML_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=86 -DCMAKE_BUILD_TYPE=Release
   $ cmake --build build --config Release -j $(nproc) --target llama-server
   ```
   `86` is the RTX 3050 Ti's compute capability; use your GPU's.
4. **The model:** `.venv/bin/python scripts/download_model.py` puts it in `.local/models/` and checks
   its SHA-256. In WSL, keep the repo (and so the model) on the Linux disk, not under `/mnt/c`: it
   loads much faster.
5. **The API key, once:** `scripts/start_server.sh --new-key` (see §6).
6. **Start it** with `scripts/start_server.sh`, then check with `curl http://127.0.0.1:8080/health`.

---

## 2. Concepts in five minutes

**Weights and precision.** A model is billions of numbers. MiniCPM5-2B has 2.5 billion. Stored at
16 bits each (F16) the file is 5.04 GB, more than the whole GPU. **Quantization** stores them in
fewer bits: Q8_0 uses about 8 bits per weight (2.68 GB) with almost no quality loss; Q4_K_M uses
about 4.5 bits (1.56 GB) and loses some. → [A Visual Guide to Quantization](https://newsletter.maartengrootendorst.com/p/a-visual-guide-to-quantization)

**GGUF.** llama.cpp's single-file model format: weights, tokenizer, metadata and the **chat
template**. → [Hugging Face: GGUF](https://huggingface.co/docs/hub/en/gguf)

**Layers on the GPU (`-ngl`).** The model has 42 transformer layers (llama.cpp reports 43 including
the output layer). `-ngl 99` means "all of them". Any layer left on the CPU makes generation much
slower. The startup log line `offloaded 43/43 layers to GPU` (visible at `-lv 4`) proves it.

**Context and the KV cache.** The context (`-c`) is how many tokens the model sees at once: system
prompt, tool schemas, conversation and tool outputs together. The **KV cache** stores the processed
form of those tokens, so its size grows with the context. f16 cache for 16,384 tokens: 672 MiB.
Storing it in 8 bits (`-ctk q8_0 -ctv q8_0`) halves that. → [Hugging Face: KV cache](https://huggingface.co/docs/transformers/en/kv_cache)

**Prefill vs generation.** Prefill is reading the prompt (fast, ~3,700 tokens/s here); generation
is writing the answer (slower, ~62 tokens/s). An agent re-sends a long prompt on every step, so
prefill matters as much as generation.

**Prompt cache.** llama-server keeps the KV cache of the last request in its slot. If the next
request starts with the same tokens, only the new part is prefilled. This is why occ's history is
append-only (🎬 [animation](animations/prompt-cache.html)). Phase 1 saw
`prompt_tokens_details.cached_tokens: 220` on a second request.

**Flash attention (`-fa on`).** A faster, more memory-efficient way to compute attention, required
for a quantized V cache. → [FlashAttention paper](https://arxiv.org/abs/2205.14135)

---

## 3. The server command, flag by flag

`scripts/start_server.sh` builds, prints and `exec`s this command:

```
/home/<you>/llama.cpp/build/bin/llama-server -m <repo>/.local/models/MiniCPM5-2B-Q8_0.gguf
  --host 127.0.0.1 --port 8080 -c 16384 -ngl 99 -ctk f16 -ctv f16 -a MiniCPM5-2B --jinja -fa on
  -np 1 -lv 4 --temp 1.0 --top-p 0.95 --min-p 0.0 --repeat-penalty 1.05 --no-webui [--api-key-file <file>]
```

| Flag | Value | Why |
|---|---|---|
| `-m` | the Q8_0 GGUF | The precision decision (§4). |
| `--host 127.0.0.1` | loopback only | The server must not be reachable from the network. |
| `--port 8080` | always explicit | The default port changed to 9931 in recent builds. |
| `-c 16384` | 16K tokens | Row B2: fits with ~0.5–0.8 GB to spare. |
| `-ngl 99` | all layers | Keep everything on the GPU. |
| `-ctk/-ctv f16` | KV cache type | `q8_0` allows 32K (row B3) for ~10% slower generation. |
| `-a MiniCPM5-2B` | model alias | What `/v1/models` reports and what occ sends as `model`. |
| `--jinja` | **required** | Use the GGUF's chat template. Without it tool calling does not work. |
| `-fa on` | flash attention | Speed; needed for a quantized V cache. |
| `-lv 4` | log verbosity | Shows the layer-offload and buffer lines; the benchmarks read them. |
| `--temp 1.0 --top-p 0.95` | sampling | MiniCPM's recommendation. occ also sends these per request. |
| `--min-p 0.0` | **required** | llama.cpp's default 0.05 makes this model repeat itself (MiniCPM docs). |
| `--repeat-penalty 1.05` | repetition penalty | Set by the project on 2026-12-05 (owner's request). occ does not send it per request, so the server default applies. Not in the earlier runs. |
| `-np 1` | one slot | A single-user CLI; slightly less VRAM than the default 4 slots. |
| `--no-webui` | off | The built-in web UI is not needed and widens the surface. `--webui` turns it on. |
| `--api-key-file` | `~/.occ/api_key`, or `OCC_API_KEY` through a pipe | Only if a key exists; then everything except `/health` needs it. Never `--api-key`: command lines are visible to every local process. |

The script refuses to start if the model or server binary is missing or the port is in use, and
warns when less than 3,100 MiB of GPU memory is free. `--dry-run` prints the command without
starting anything. Full option list: [scripts/README.md](../scripts/README.md).

---

## 4. Memory: why Q8_0 at 16K

Buffer sizes printed by llama-server at startup (Phase 0):

| Row | Weights | Context | KV cache | Fits? | Generation | Prefill (4K prompt) |
|---|---|---|---|---|---|---|
| **B2 (default)** | Q8_0, 2,280 MiB | 16K | f16, 672 MiB | ✅ ~3.26 GB used | **62 tok/s** | ~3,740 tok/s |
| B1 | Q8_0 | 8K | f16, 336 MiB | ✅ | 62 tok/s | ~3,740 tok/s |
| B3 | Q8_0 | 32K | q8_0, 714 MiB | ✅ | 56 tok/s | ~3,560 tok/s |
| B4 | Q8_0 | 32K | f16, 1,344 MiB | ❌ overflows | 57 tok/s | **767 tok/s** (5× slower) |
| B5 | Q4_K_M, 1,341 MiB | 16K | f16, 672 MiB | ✅ | 91 tok/s | ~3,600 tok/s |

- **F16 weights (5.04 GB) cannot fit** a 4 GB card at all.
- **B4 still starts**, but Windows' display driver pages GPU memory to system RAM, and prefill
  collapses. Watch for the startup message `cannot meet free memory target`.
- **Q4_K_M is faster**, but in Phase 1 it passed fewer tool-call checks (48/60 vs 58/60, mostly
  reasoning cut off at a 1,024-token cap). It will be re-tested in Phase 5 with the agent's 4,096 cap.
- Other GPU programs (browsers, video) eat the same memory. Close them before benchmarking.

🎬 [Animated version of this table](animations/vram.html).

---

## 5. What the server speaks

occ uses three endpoints:

| Endpoint | Used by | Purpose |
|---|---|---|
| `GET /health` | `LLMClient.server_info` | Is the model loaded? (Answers without the API key.) |
| `GET /props` | `LLMClient.server_info` | Model alias and `default_generation_settings.n_ctx`. |
| `POST /v1/chat/completions` | `LLMClient.stream_chat` | The OpenAI-compatible chat endpoint, always with `stream: true`. |

Useful for debugging (not used by occ itself):

| Endpoint | Use |
|---|---|
| `POST /tokenize` | Count tokens exactly (`scripts/token_budget.py`). |
| `POST /apply-template` | See the exact prompt text the template builds from a message list. Phase 1 used it to prove the history format is right. |
| `GET /slots` | Slot count and per-slot context. |
| `POST /completion` | Raw completion. Note: its `content` has the special tool-call tags **removed**; use `return_tokens` if you need the raw text. |

### The request occ sends

```json
{
  "model": "MiniCPM5-2B",
  "messages": [ {"role": "system", ...}, {"role": "user", ...}, ... ],
  "tools": [ {"type": "function", "function": {"name": "read_file", ...}}, ... ],
  "stream": true,
  "stream_options": {"include_usage": true},
  "chat_template_kwargs": {"enable_thinking": true},
  "max_tokens": 4096, "temperature": 1.0, "top_p": 0.95, "min_p": 0.0
}
```

### What comes back (server-sent events)

Each line is `data: {json}`; the stream ends with `data: [DONE]`.
→ [MDN: Using server-sent events](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events/Using_server-sent_events)

```
data: {"choices":[{"delta":{"reasoning_content":"The user wants"}}]}       ← thinking
data: {"choices":[{"delta":{"content":"There are "}}]}                       ← visible text
data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"jkx…","type":"function",
        "function":{"name":"glob","arguments":"{"}}]}}]}                    ← first fragment
data: {"choices":[{"delta":{"tool_calls":[{"index":0,"function":{"arguments":"\"pattern\":"}}]}}]}
...
data: {"choices":[{"finish_reason":"tool_calls","delta":{}}]}
data: {"choices":[],"usage":{"prompt_tokens":228,"completion_tokens":97,
        "prompt_tokens_details":{"cached_tokens":220}}}
data: [DONE]
```

How occ reassembles this: [occ/llm/README.md](../occ/llm/README.md).

### MiniCPM5's own tool-call format

Under the hood the model writes XML, which llama-server converts into `tool_calls`:

```
<function name="write_file"><param name="path">hello.py</param><param name="content"><![CDATA[print("Hello")
]]></param></function>
```

Phase 0 and Phase 1 saw the server convert this correctly every time (40 of 40). occ keeps a fallback
parser (`occ/llm/toolcall_parser.py`) in case a server update stops doing so. The template also puts
tool definitions into the system prompt and wraps tool results in `<tool_response>` inside a user
turn. → [MiniCPM5-2B chat template](https://huggingface.co/openbmb/MiniCPM5-2B/blob/main/chat_template.jinja),
[Transformers: chat templates](https://huggingface.co/docs/transformers/main/en/chat_templating)

### Thinking

`chat_template_kwargs.enable_thinking` switches it per request. With the default
`--reasoning-format auto`, the reasoning arrives in `reasoning_content`, never in `content`.
Thinking is **on** by default in occ (Phase 2: 98.8% vs 82.5% eval pass rate), at a cost of about
1–2 s per step. `/think` in the REPL and `--no-think` on the command line turn it off.

---

## 6. The API key

```bash
scripts/start_server.sh --new-key     # writes a random key to ~/.occ/api_key, mode 600
```

Then restart the server. Measured on a test server (Phase 2 close-out): with the key set, `/health`
answers without it; `/v1/models`, `/props`, `/slots`, `/tokenize`, `/v1/chat/completions` and
`/completion` return 401 without it. Re-checked on Linux on 2026-12-03 (401 without, 200 with).

Where the key comes from. **Both sides use the same order, the file first**, so they always agree:
- **occ**: the file `server.api_key_file` (`~/.occ/api_key`) if it exists, otherwise the env var
  named in `server.api_key_env` (`OCC_API_KEY`). If both exist and differ, occ uses the file and
  logs a warning. It sends the key as `Authorization: Bearer …`, never logs it, and removes the env
  var from the environment of the shell commands the model runs.
- **the server**: `start_server.sh` passes the file with `--api-key-file`; if there is no file but
  `OCC_API_KEY` is set, it passes the value through a pipe (`/dev/fd/N`) and drops the variable from
  the server's environment. The key never appears in `ps`. If both exist and differ, it prints a
  note and uses the file.

**On WSL, a leftover `OCC_API_KEY` can come from Windows**: the old Windows setup put
`OCC_API_KEY/u` in the Windows `WSLENV` variable, which copies the Windows value into every WSL
shell. With a key file this is harmless now, but you can remove it: in Windows, edit the user
environment variable `WSLENV` and delete `OCC_API_KEY/u` (and the Windows `OCC_API_KEY` itself),
then open a new terminal.

The file is the better choice: an environment variable is copied into every program you start and
can be read from `/proc/<pid>/environ` by any process of yours. A **server started before the key
existed has no key** until restarted.

---

## 7. Troubleshooting

| Symptom | Cause | Fix |
|---|---|---|
| `llama-server not found or not executable` / `model file not found` | The setup is incomplete | Follow [Setting up the server](#setting-up-the-server), or pass `--server` / `--model` |
| `Permission denied` running `scripts/start_server.sh` | The executable bit was lost (for example after editing from the Windows side of WSL) | `chmod +x scripts/*.sh`, or run `bash scripts/start_server.sh` |
| `$'\r': command not found` | A script got Windows line endings | `sed -i 's/\r$//' scripts/*.sh` (`.gitattributes` keeps them LF in git) |
| `port 8080 is already in use` | An old server is still running | `pkill llama-server` |
| `cannot connect to the model server` from occ | Server not started, or a different address | Start `scripts/start_server.sh`; check `curl http://127.0.0.1:8080/health`; or `--base-url` / `server.base_url` |
| "the model server refused occ's API key (HTTP 401)" | The server was started with a different key than occ reads (for example before `--new-key`) | Restart the server: both now read `~/.occ/api_key` first, then `OCC_API_KEY` |
| Log shows fewer than 43/43 layers offloaded | Not enough free VRAM | Close GPU-heavy apps; lower `--ctx-size` or use `--kv-cache-type q8_0` |
| Prefill suddenly 5× slower | GPU memory overflowed into system RAM | As above (row B4 behaviour) |
| Model repeats itself | `min_p` default | `--min-p 0.0` (the script sets it) |
| Model download stalls at 0 bytes | The `hf-xet` transport | `download_model.py` sets `HF_HUB_DISABLE_XET=1` by default |
| Long first-token delay with thinking on | The model reasons before answering | Expected (~1–2 s per step); `/think` to turn it off |

Server logs are in `.local/logs/server-<time>-c<ctx>-<kv>.log` (a copy of the terminal output,
written with `tee`). This llama.cpp build does not log individual HTTP requests, even at high
verbosity.

---

## 8. Changing the model or the server

The client only needs an OpenAI-compatible URL, so most changes are configuration:

- **Another GGUF:** `scripts/start_server.sh --model ~/models/<file>.gguf`. Re-run the eval
  suite before making it the default; the model's tool-call behaviour is what matters.
- **More context:** `--ctx-size 32768 --kv-cache-type q8_0` (row B3).
- **Another server** (remote, or WSL + SGLang): set `server.base_url` and `server.model` in
  `.occ/config.toml`. The fallback XML parser covers servers that do not parse MiniCPM's tool calls.
- **A newer llama.cpp build:** `git checkout <tag>` in `~/llama.cpp` and rebuild; re-run the Phase 0 smoke tests (`spikes/phase0/s1–s4`) and the live
  tests (`OCC_LIVE=1`), and record the build number in the docs. A build that stops parsing tool
  calls would show up as raw `<function` text in `content`.

---

## Further reading

- [llama-server README](https://github.com/ggml-org/llama.cpp/tree/master/tools/server) (all flags and endpoints)
- [llama.cpp function calling](https://github.com/ggml-org/llama.cpp/blob/master/docs/function-calling.md)
- [MiniCPM5-2B model card](https://huggingface.co/openbmb/MiniCPM5-2B) and [GGUF repository](https://huggingface.co/openbmb/MiniCPM5-2B-GGUF)
- [OpenAI chat streaming reference](https://platform.openai.com/docs/api-reference/chat-streaming)
