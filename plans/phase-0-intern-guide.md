# Phase 0: Model serving and spike (intern implementation guide)

**Owner:** Intern  **Reviewer:** Manager  **Time box:** 4 working days
**Parent plan:** [high-level-plan.md](high-level-plan.md), Phase 0

---

## 1. Why this phase exists

We are building `occ`, a command-line AI agent in the style of Claude Code. It runs a small language model **locally** on this laptop. Every later phase depends on one question:

> Can MiniCPM5-2B run on our 4 GB GPU quickly enough to use, and how exactly does it respond when we ask it to call tools?

Phase 0 answers that question with **measurements, not opinions**. It is a *spike*: a short, time-boxed experiment whose main output is knowledge and a written report. You will write a little code, but none of it is the product yet. The code still needs to be clean, because Phase 1 will reuse the scripts and findings.

**What you are not doing in Phase 0:** building the CLI, the agent loop, or any tools. If you find yourself doing that, stop and check with me.

---

## 2. Concepts you need (read before starting)

| Term | What it means for us |
|---|---|
| **VRAM** | Memory on the graphics card. Ours is an RTX 3050 Ti Laptop GPU with **4 GB**, of which about 3.5 GB is usable because Windows and the display use some. The model's weights **and** its working memory must fit here, or generation becomes slow. |
| **Model weights / precision** | A model is billions of numbers. F16 stores each in 16 bits; the 2B model is then 5.04 GB and **does not fit**. Q8_0 uses about 8 bits per number (2.68 GB) with almost no quality loss. Q4_K_M uses about 4 bits (1.56 GB) and loses some quality. |
| **GGUF** | The file format llama.cpp loads. One `.gguf` file contains the weights plus metadata, including the chat template. |
| **llama.cpp / `llama-server`** | A C++ program that runs GGUF models on the GPU and serves them over HTTP. We use it, not Python, to run the model. |
| **OpenAI-compatible API** | `llama-server` accepts the same JSON request format as OpenAI's `/v1/chat/completions`. Our Python code sends HTTP requests and does not care which engine is underneath. |
| **Layers offloaded (`-ngl`)** | The model has 42 transformer layers. `-ngl 99` means "put all layers on the GPU". If any layers stay on the CPU, generation slows down a lot. |
| **Context (`-c`)** | The maximum number of tokens (roughly ¾ of a word each) the model can see at once: the system prompt, the conversation and tool outputs together. A bigger context uses more VRAM. |
| **KV cache** | The model's working memory for the context. It grows with context size. It can be stored in 8-bit (`-ctk q8_0 -ctv q8_0`) to fit roughly twice as much context. |
| **Prefill vs generation speed** | *Prefill* is how fast the model reads the prompt (tokens/s, usually high). *Generation* is how fast it writes the answer (tokens/s, lower). An agent sends long prompts, so **both** matter. |
| **Chat template (`--jinja`)** | The rules that turn a list of messages into the exact text the model was trained on. `--jinja` tells llama-server to use the template stored in the GGUF. **Always pass it**, or tool calling will not work. |
| **Tool calling** | We describe functions (for example `get_weather(city)`) in the request. The model replies with a structured request to call one. MiniCPM5 writes these as XML: `<function name="get_weather"><param name="city">Paris</param></function>`. llama-server may or may not convert that XML into the standard `tool_calls` JSON field. **Finding out which is one of your main jobs.** |
| **Thinking mode** | MiniCPM5 can "think" first inside `<think>…</think>` before answering. It is better for hard tasks and slower. It is toggled per request. |

Useful references (skim them; you don't need to read them in full):
- Model card: https://huggingface.co/openbmb/MiniCPM5-2B
- GGUF files: https://huggingface.co/openbmb/MiniCPM5-2B-GGUF
- MiniCPM's llama.cpp guide: https://github.com/OpenBMB/MiniCPM/blob/main/docs/deployment/llama_cpp.md
- llama-server README: https://github.com/ggml-org/llama.cpp/tree/master/tools/server
- Chat template (how tools are put into the prompt): https://huggingface.co/openbmb/MiniCPM5-2B/raw/main/chat_template.jinja

---

## 3. Ground rules (production habits)

These habits matter more than any single task in this phase.

1. **No git in Phase 0.** Don't run `git init`, commit, or push anything; version control comes in a later phase. Keep work organised in the folder layout below so it is easy to bring under git later.
2. **Keep big and secret files out of the project's code folders.** Model files (`*.gguf`) and binaries (`*.exe`, `*.dll`) go only in `.local\`. Tokens and keys never go in any file in the project.
3. **No hard-coded personal paths in code.** Put paths and ports in parameters or constants at the top of a file, with sensible defaults relative to the repo.
4. **Every network call has a timeout.** A script that hangs forever is a bug.
5. **Scripts fail loudly.** When something goes wrong, print a clear message saying what failed and what to check, and exit with a non-zero exit code.
6. **Bind the server to `127.0.0.1` only.** It must not be reachable from other machines on the network.
7. **Write it down as you go.** Keep a running log in your findings report: commands you ran, errors you hit, and how you fixed them. "It didn't work so I tried something else" is useful data.
8. **Time-box being stuck.** If you have been stuck on one problem for **90 minutes**, stop and message me with what you tried. Asking is expected; silently losing a day is not.

---

## 4. Target folder layout at the end of Phase 0

```
d:\open-claude-code\
├─ .local\                      # big local stuff: binaries and models only
│  ├─ llama.cpp\                # unzipped llama.cpp binaries
│  └─ models\                   # downloaded .gguf files
├─ plans\                       # (exists) planning docs
├─ scripts\
│  ├─ download_model.py         # T2
│  ├─ start_server.ps1          # T3
│  └─ check_env.ps1             # T1
├─ spikes\phase0\
│  ├─ requirements.txt          # httpx, huggingface_hub
│  ├─ common.py                 # shared helpers (base URL, timeouts, saving results)
│  ├─ s1_health.py              # T4
│  ├─ s2_chat.py                # T4
│  ├─ s3_stream.py              # T4
│  ├─ s4_tool_calls.py          # T5
│  ├─ s5_thinking.py            # T6
│  ├─ s6_benchmark.py           # T7
│  └─ results\                  # JSON outputs from each script
└─ docs\
   └─ phase0-findings.md        # T8: the main deliverable
```

---

## 5. Tasks

Do the tasks in order. Each has a **Done when** checklist. Don't move on until the list is ticked.

### T0. Workspace setup (about 30 min)

**Steps**
1. Open PowerShell in `d:\open-claude-code`. **Do not run `git init`**; Phase 0 doesn't use git.
2. Create the empty folders from section 4: `.local\llama.cpp`, `.local\models`, `scripts`, `spikes\phase0\results`, `docs`.
3. Activate the existing virtual environment: `.\.venv\Scripts\Activate.ps1`.
   - If PowerShell blocks the script, run `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` once.
4. Create `spikes/phase0/requirements.txt` with `httpx` and `huggingface_hub`, then run `pip install -r spikes/phase0/requirements.txt`.

**Done when**
- [ ] The folder layout matches section 4.
- [ ] `python -c "import httpx, huggingface_hub"` runs without errors inside the virtual environment.

---

### T1. Environment check (about 1 hour)

**Goal:** Know the machine's facts before installing anything. Many "it doesn't work" problems are really a driver or version mismatch.

**Steps.** Write `scripts/check_env.ps1`. It prints:
1. The GPU name, total VRAM, free VRAM, driver version, and the **CUDA version the driver supports**. All of these come from `nvidia-smi`; the CUDA version is in the header line.
2. Python version (`python --version`) and free disk space on `D:` (you need at least 10 GB).
3. Which programs are currently using the GPU (`nvidia-smi` lists processes). Browsers and games eat VRAM.

**Done when**
- [ ] The script runs without errors.
- [ ] Its output is pasted into the "Environment" section of `docs/phase0-findings.md`.
- [ ] You've written down the driver's CUDA version, because you need it in T2.

---

### T2. Install llama.cpp and download the model (about half a day)

**Part A: llama.cpp binaries**
1. Go to https://github.com/ggml-org/llama.cpp/releases and open the latest release.
   - Releases now use version numbers like `v1.1.0`. Older ones were `bNNNN`.
2. Under **Assets**, find the **Windows x64 CUDA** build. Its name contains `win`, `cuda` and `x64`.
   - Pick the CUDA version that is **less than or equal to** your driver's CUDA version from T1.
   - If there is a separate `cudart-…-win-cuda-…` zip, download it too. It contains the CUDA runtime DLLs the program needs.
3. Unzip both into `.local\llama.cpp\`, into the same folder.
4. Check it works: `.\.local\llama.cpp\llama-server.exe --version`, then `--help`.
   - **Note:** recent releases may ship a single `llama.exe` that takes subcommands (`llama serve …`) instead of `llama-server.exe`. Use whichever exists, check its `--help`, and record which one you used. Always pass `--port` explicitly, because the default port has changed between versions.
5. Record the exact release tag and zip file names in the findings report.

**If there is no prebuilt CUDA build for Windows,** stop and tell me. Don't start compiling from source on your own; that is a half-day detour we would plan together. (For reference, the 3050 Ti's CUDA compute capability is 8.6.)

**Part B: model download.** Write `scripts/download_model.py`:
- It uses `huggingface_hub.hf_hub_download` to fetch `MiniCPM5-2B-Q8_0.gguf` from the repo `openbmb/MiniCPM5-2B-GGUF` into `.local/models/`.
- It takes the filename as a command-line argument (`argparse`), defaulting to the Q8_0 file. You will also download `MiniCPM5-2B-Q4_K_M.gguf` for comparison in T7.
- After downloading, it prints the file size and the **SHA-256 hash** of the file. Compare the hash with the one shown on the Hugging Face file page (click the file, and the page shows its SHA256). Checking that downloads are intact is a production habit.
- It needs no token; the model is public. Never put a token in code.

**Done when**
- [ ] `--version` works and the version is recorded.
- [ ] Both GGUF files are in `.local/models/`, and their hashes match Hugging Face.
- [ ] The download script is saved at `scripts/download_model.py`. The model files are only in `.local/models/`.

---

### T3. Server start script (about half a day)

**Goal:** One command starts the model server with the correct, documented settings. Phase 1 will rely on this script.

Write `scripts/start_server.ps1` with a `param()` block. Each parameter has a default:

| Parameter | Default | Becomes flag |
|---|---|---|
| `-ModelPath` | `.local\models\MiniCPM5-2B-Q8_0.gguf` | `-m` |
| `-Port` | `8080` | `--port` (and always `--host 127.0.0.1`) |
| `-CtxSize` | `16384` | `-c` |
| `-GpuLayers` | `99` | `-ngl` |
| `-KvCacheType` | `f16` (allowed: `f16`, `q8_0`) | `-ctk` and `-ctv` |
| `-Alias` | `MiniCPM5-2B` | `-a` |

Always add these flags:
- `--jinja`
- flash attention: `-fa on`, or just `-fa` on older builds; check `--help`
- `--temp 1.0 --top-p 0.95 --min-p 0.0`

The `--min-p 0.0` is required. llama.cpp's default of 0.05 makes this model repeat itself, according to MiniCPM's docs.

The script must:
1. Check that the model file and server executable exist, and print a helpful error if not.
2. Print the full command it is about to run, so it can be copied when debugging.
3. Start the server in the foreground. Stopping it with Ctrl+C is fine.

**What to look for in the server's startup log** (copy the relevant lines into the findings report):
- A line saying all layers were offloaded to the GPU, something like `offloaded 43/43 layers to GPU`. If it says fewer, the model doesn't fit at this setting.
- How much memory the model buffer and the KV cache take on CUDA.
- That the chat template was loaded. `GET /props` also shows it; see T4.

**Common problems**
- *Missing DLL errors:* the `cudart` zip from T2 wasn't extracted into the same folder.
- *Out of memory:* close the browser and other GPU apps, or lower `-CtxSize`.
- *Windows Firewall pop-up:* choose **not** to allow public networks. We bind to localhost only, so no rule is needed.
- *Port already in use:* another server is still running. Find it in Task Manager.

**Done when**
- [ ] `.\scripts\start_server.ps1` starts the server with no arguments.
- [ ] The log shows all layers on the GPU.
- [ ] `nvidia-smi`, run in a second terminal, shows `llama-server` using VRAM.
- [ ] The VRAM number is recorded.

---

### T4. Basic smoke tests (about half a day)

**Goal:** Prove the server works end to end from Python, the same way Phase 1's code will call it.

First write `spikes/phase0/common.py`:
- `BASE_URL`, read from environment variable `OCC_BASE_URL` with default `http://127.0.0.1:8080`.
- An `httpx.Client` factory with a **timeout** (connect 5 s, read 300 s, because generation can be slow).
- `save_result(name: str, data: dict)`, which writes pretty-printed JSON to `spikes/phase0/results/<name>.json` with a timestamp.

Then write three small scripts. Each one prints a clear PASS or FAIL and saves its raw responses.

**`s1_health.py`**
- `GET /health` returns status 200.
- `GET /v1/models` lists the alias.
- `GET /props`: save it. It contains the loaded chat template and context size. Confirm the template contains `<function name=`, which proves the MiniCPM5 template is active.

**`s2_chat.py`.** `POST /v1/chat/completions` with:
```json
{
  "model": "MiniCPM5-2B",
  "messages": [
    {"role": "system", "content": "You are a concise assistant."},
    {"role": "user", "content": "What is 17 * 23? Answer with just the number."}
  ],
  "max_tokens": 512
}
```
- Check that the reply contains `391`.
- Save the full JSON response. Note the `usage` field and, if present, the `timings` field. llama-server adds timings with speeds; T7 uses them.

**`s3_stream.py`.** Same request with `"stream": true`.
- Read the server-sent events line by line (`client.stream(...)`, then `iter_lines()`; each line starts with `data: `, and the stream ends with `data: [DONE]`).
- Print tokens as they arrive.
- Measure **time to first token** and total time with `time.perf_counter()`.
- The CLI will stream, so this is the realistic setting.

**Done when**
- [ ] All three scripts pass.
- [ ] Results are saved in `spikes/phase0/results/`.
- [ ] Time to first token is recorded.

---

### T5. Tool-calling investigation (about 1 day; **the most important task**)

**Goal:** Learn exactly what the model and server return when tools are offered, and how reliable it is. Phase 1's design depends on this.

**Background:** the chat template injects the tool definitions into the system prompt. The model then writes XML such as:
```
<function name="get_weather"><param name="city">Paris</param></function>
```
Long or multi-line values are wrapped in `<![CDATA[ ... ]]>`. llama-server may parse this into the standard OpenAI field `choices[0].message.tool_calls`, or it may leave the raw XML in `choices[0].message.content`. We need to know which.

Write `s4_tool_calls.py`. Define these tools in OpenAI format and use them in all cases:
```json
[
  {"type": "function", "function": {
    "name": "get_weather",
    "description": "Get current weather for a city.",
    "parameters": {"type": "object",
      "properties": {"city": {"type": "string", "description": "City name"}},
      "required": ["city"]}}},
  {"type": "function", "function": {
    "name": "write_file",
    "description": "Write text content to a file.",
    "parameters": {"type": "object",
      "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
      "required": ["path", "content"]}}},
  {"type": "function", "function": {
    "name": "run_command",
    "description": "Run a PowerShell command and return its output.",
    "parameters": {"type": "object",
      "properties": {"command": {"type": "string"}},
      "required": ["command"]}}}
]
```

Run these **test cases**. Run each **10 times**, because the model samples randomly at temperature 1.0 and we want a success rate, not one lucky result.

| ID | User message | Expected |
|---|---|---|
| TC1 | "What's the weather in Paris?" | One `get_weather` call with `city=Paris` |
| TC2 | "Create hello.py containing a Python program that prints Hello and today's date." | `write_file` with **multi-line** content; check for CDATA |
| TC3 | "List the files in the current folder." | `run_command` with something like `Get-ChildItem` or `dir` |
| TC4 | "What's the weather in Paris and in Tokyo?" | **Two** calls in one reply, or one now and one on the next turn; record which |
| TC5 | "What is the capital of France?" | **No** tool call, just an answer |
| TC6 | Round trip: take TC1's call, then send back an assistant message with the `tool_calls`, followed by `{"role": "tool", "tool_call_id": "<id>", "content": "{\"temp_c\": 18, \"sky\": \"cloudy\"}"}` | A final natural-language answer that uses 18 °C and cloudy |

For each run, record:
- Whether `message.tool_calls` was populated (parsed by the server) or the raw `<function …>` XML appeared in `message.content`.
- Whether the call is **valid**: correct tool name, all required arguments present, sensible values.
- The full raw response. Save it all to `results/tool_calls.json`.

If the server does **not** fill `tool_calls`, also try starting the server without `--jinja` once, purely to confirm that `--jinja` is what injects the tools. Then switch it back on.

**Done when**
- [ ] A table in the findings report: test case by (parsed by server? / valid-call rate out of 10 / notes).
- [ ] At least one **verbatim raw example** of each format the model produced, copied into the report. Phase 1's parser will be tested against these.
- [ ] The TC6 round trip works, or the failure is documented.

---

### T6. Thinking mode (about 2 hours)

**Goal:** Know how to switch thinking on and off, and where thinking text shows up in the response.

Write `s5_thinking.py`. Send the same hard-ish question ("A bat and a ball cost $1.10 in total. The bat costs $1.00 more than the ball. How much is the ball?") in two ways:
1. With `"chat_template_kwargs": {"enable_thinking": true}` in the request body.
2. With `"chat_template_kwargs": {"enable_thinking": false}`.

For each, record:
- Where the reasoning appears. It may be in a separate `message.reasoning_content` field, or as `<think>…</think>` inside `content`. llama-server's `--reasoning-format` flag affects this; note what the default does, and try one alternative if the default is confusing.
- Completion token count, total time, and whether the answer ($0.05) is correct.

Repeat **TC1 from T5 with thinking on and off** (5 runs each). Does thinking make tool calls more reliable? Is it worth the extra time?

**Done when**
- [ ] The findings report says exactly how to toggle thinking and where its output goes.
- [ ] It includes a small table comparing on and off (tokens, time, correctness).

---

### T7. Benchmark (about 1 day)

**Goal:** Pick the server configuration Phase 1 will use, based on numbers.

**Before you measure (otherwise the numbers are meaningless):**
- Plug the laptop into power and set Windows to the best-performance power mode. Laptops slow the GPU down on battery.
- Close browsers and other GPU apps.
- Do one throwaway warm-up request after each server start before measuring.

**Write `s6_benchmark.py`.** For a given running server it:
1. Sends a **short prompt** (about 100 tokens in) asking for about 300 tokens out. Use `max_tokens: 300`, and add `"ignore_eos": true` if the server accepts it so the output length is fixed.
2. Sends a **long prompt** (about 4,000 tokens in, for example a long block of filler text, then a question about it) asking for about 300 tokens out. This imitates an agent with a big system prompt and tool output.
3. Repeats each **3 times** and reports the **median** of:
   - prefill tokens/s and generation tokens/s, from the response's `timings` (`prompt_per_second`, `predicted_per_second`);
   - time to first token, from a streaming request.
4. Records VRAM used by calling `nvidia-smi --query-gpu=memory.used --format=csv,noheader` through `subprocess`.
5. Saves everything to `results/bench_<label>.json`, where `--label` is a command-line argument describing the configuration.

**The configuration matrix.** Restart the server for each row with `start_server.ps1` parameters.

| # | Model | Context | KV cache | Purpose |
|---|---|---|---|---|
| B1 | Q8_0 | 8192 | f16 | baseline |
| B2 | Q8_0 | 16384 | f16 | **planned default** |
| B3 | Q8_0 | 32768 | q8_0 | can we get 32K? |
| B4 | Q8_0 | 32768 | f16 | does it even fit? (may fail; record that) |
| B5 | Q4_K_M | 16384 | f16 | how much faster is 4-bit? |

Each row also says whether all layers stayed on the GPU. Check the startup log.

**Done when**
- [ ] A results table (configuration × prefill tokens/s, generation tokens/s, time to first token, VRAM, all layers on GPU yes/no) is in the findings report.
- [ ] You recommend one configuration as the Phase 1 default and say why in 2–3 sentences.

**Stretch, only if everything else is done.** llama.cpp v1.1.0 lists a `draft-dspark` speculative-decoding method. MiniCPM publishes a matching draft model, `openbmb/MiniCPM5-2B-DSpark-GGUF`. Speculative decoding means a small draft model guesses tokens ahead and the main model checks them, which can speed up generation. Read the llama-server `--help` for how to enable it. If it fits in VRAM alongside Q8_0, benchmark it as row B6. Time-box this to 2 hours.

---

### T8. Findings report (about half a day; **the main deliverable**)

Write `docs/phase0-findings.md` with exactly these sections:

1. **Summary.** Five bullet points at most: does it work, how fast, how reliable tool calling is, the recommended configuration, and the biggest risk.
2. **Environment.** The T1 output, the llama.cpp version and zip names, the model file hashes.
3. **Setup steps as actually performed.** Someone else should be able to reproduce your setup from this section alone.
4. **Smoke tests.** T4 results.
5. **Tool calling.** The T5 table, raw examples, and whether the server parses tool calls or the raw XML comes back.
6. **Thinking mode.** T6 findings.
7. **Benchmarks.** The T7 table and your recommendation.
8. **Problems hit and fixes.** Your running log, cleaned up.
9. **Open questions and risks for Phase 1.** Anything surprising or unresolved.

**Done when**
- [ ] I can read the report in 10 minutes and know exactly how Phase 1 should talk to the model.
- [ ] All scripts and results are saved in the folder layout from section 4.

---

## 6. Schedule and check-ins

| Day | Tasks | Check-in (15 min, end of day) |
|---|---|---|
| 1 | T0, T1, T2, T3 | Show me the server running with all layers on the GPU. |
| 2 | T4, start T5 | Show the smoke tests passing and early tool-call observations. |
| 3 | Finish T5, T6 | Walk me through the tool-calling table and raw examples. |
| 4 | T7, T8 | Review the findings report together. |

If a day slips, tell me at that day's check-in, not at the end.

---

## 7. Phase 0 exit criteria (the definition of done)

All of these must be true to close Phase 0:
- [ ] `scripts/start_server.ps1` starts MiniCPM5-2B Q8_0 with **all layers on the GPU**.
- [ ] Generation speed at the recommended configuration is measured. The target is at least **30 tokens/s**; if we miss it, the report says by how much and suggests options.
- [ ] We know whether tool calls come back as parsed `tool_calls` or raw XML, with saved real examples of each.
- [ ] Tool-call success rates are measured for TC1–TC6.
- [ ] The thinking toggle is understood and documented.
- [ ] `docs/phase0-findings.md` is complete, and all scripts and results are saved in the folder layout from section 4. Nothing has been committed or pushed to git.

## 8. Code quality checklist (for every Python file)

- [ ] Type hints on function signatures, and a docstring for each script explaining what it does and how to run it.
- [ ] No hard-coded absolute paths. Use `pathlib.Path` relative to the repo root, or command-line arguments.
- [ ] Every `httpx` call has a timeout. Errors are caught at the top level with a readable message and `sys.exit(1)`.
- [ ] No duplicated helper code; shared code lives in `common.py`.
- [ ] Each script can be run from the repo root: `python spikes/phase0/s2_chat.py`.
- [ ] Formatted, for example with `ruff format` (`pip install ruff`).
