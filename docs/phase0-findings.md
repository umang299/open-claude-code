# Phase 0 findings: MiniCPM5-2B on llama.cpp

**Written for:** the manager reviewing Phase 0, and the Phase 1 developer who will build the `occ` CLI on this server.
**Status:** all tasks T0–T7 done; T6 and T7 complete; the optional speculative-decoding stretch (B6) was not attempted.

---

## 1. Summary

- **It works.** MiniCPM5-2B Q8_0 runs entirely on the RTX 3050 Ti (43 of 43 layers on the GPU) at 16K context, using about 3.26 GB of the 4 GB VRAM.
- **Fast enough.** Generation runs at about **62 tokens/s** (target: 30). Prefill runs at about **3,700 tokens/s** on a 4,100-token prompt. The model thinks by default, so the first *visible* answer token takes about 2.3 s on a short question; the first token of any kind arrives in about 0.2 s.
- **Tool calling works through the server.** llama-server parses the model's output into the standard `tool_calls` field every time it is needed (cases TC1–TC4 are 10/10 valid, and the TC6 round trip is 10/10). The one weak spot is TC5: with tools in the request, the model refused a plain knowledge question in 2 of 10 runs.
- **Recommended configuration:** Q8_0, context 16384, KV cache f16, `--jinja`, `-fa on`, `--temp 1.0 --top-p 0.95 --min-p 0.0` (benchmark row B2). Use the 32K/q8_0 row (B3) only if longer context is needed; it costs about 10% generation speed.
- **Biggest risk:** the model's behaviour around tools, not speed. With thinking off, it once made up a weather answer instead of calling the tool (1 of 5 runs), and it refused an ordinary question with tools present (2 of 10). Phase 1 needs its own tests for these behaviours, and a guard that checks each answer against the tool results.

---

## 2. Environment

### 2.1 Machine (T1, `scripts/check_env.ps1`, run 2026-11-30)

```
GPU name       : NVIDIA GeForce RTX 3050 Ti Laptop GPU
Total VRAM     : 4096 MiB
Free VRAM      : 3707 MiB  (at the time of the check; about 3.3 GB free with the model loaded)
Driver version : 610.60
Driver CUDA    : 13.3   <-- the driver-supported CUDA version (from the nvidia-smi header)
Python         : Python 3.12.10
Disk D:        : 237.06 GB free of 238.26 GB
GPU processes  : none named (one process shown as [Insufficient Permissions]; needs an elevated shell)
```

OS: Windows 11 Pro 10.0.26200. Shell: Windows PowerShell 5.1. Virtual environment: `.venv` (Python 3.12.10).

### 2.2 llama.cpp

| Item | Value |
|---|---|
| GitHub release tag | `v1.1.0` (its own assets are only `nightly-tag.txt`; the binaries are published under build `b12774`) |
| Build | `b12774`, commit `171527522` (`llama-server --version`: `1.1.0-dev (build 12774, commit 171527522)`) |
| Binary zip | `llama-b12774-bin-win-cuda-12.4-x64.zip` (357,985,904 bytes) |
| CUDA runtime zip | `cudart-llama-bin-win-cuda-12.4-x64.zip` (389,611,520 bytes) |
| CUDA build chosen | **12.4**. The 13.5 build was excluded because it is above the driver's CUDA 13.3. |
| Server executable | `llama-server.exe` (this build has one; no `llama.exe serve` form needed) |
| Install location | `.local\llama.cpp\` (both zips extracted into the same folder) |
| Help output | saved in `.local\llama-server-help.txt` |

### 2.3 Model files

| File | Size (bytes) | SHA-256 | Verified against Hub |
|---|---|---|---|
| `MiniCPM5-2B-Q8_0.gguf` | 2,679,710,688 | `c5415f8989bf88a8288f1b55a3cc371af53c07b0faa220a63bd7a990cfaba078` | yes (`download_model.py`: "OK: SHA-256 matches") |
| `MiniCPM5-2B-Q4_K_M.gguf` | 1,561,318,368 | `ec2d5801640099e97d8d7e8003ad4d81f336e757811f03a26173dddf386602fd` | yes (re-run of `download_model.py`: "OK") |

Both live only in `.local\models\`. Nothing is committed to git.

### 2.4 Runtime prerequisite (not in the guide): Visual C++ Redistributable

`llama-server.exe` needs the Microsoft C++ runtime. The machine did not have it installed. The fix was to install the official **Visual C++ 2015–2022 x64 Redistributable** (`https://aka.ms/vc14/vc_redist.x64.exe`), downloaded, checked for a valid Microsoft signature, and installed silently with administrator approval. After that, `llama-server.exe --version` ran. Any new machine running llama.cpp on Windows needs this step.

---

## 3. Setup steps as actually performed

Run from the repo root `d:\open-claude-code` unless noted.

1. **Folders (T0).** Created `.local\llama.cpp`, `.local\models`, `scripts`, `spikes\phase0\results`, `docs`. No `git init`.
2. **Python packages.** Wrote `spikes\phase0\requirements.txt` (`httpx`, `huggingface_hub`), then `.\.venv\Scripts\python.exe -m pip install -r spikes\phase0\requirements.txt`. Installed `httpx 0.29.0`, `huggingface_hub 2.5.0`.
3. **Environment check (T1).** `.\scripts\check_env.ps1` (output in section 2.1).
4. **llama.cpp (T2A).** Chose build `b12774` and CUDA 12.4 (section 2.2). Downloaded both zips with `curl` into scratch folders, then extracted both into `.local\llama.cpp` with `Expand-Archive`. Note: extract the cudart zip only after its download has finished (see section 8).
5. **VC++ Redistributable.** See section 2.4.
6. **Models (T2B).** `.\.venv\Scripts\python.exe scripts\download_model.py` (Q8_0 default), then `--filename MiniCPM5-2B-Q4_K_M.gguf`. The script downloads with `hf_hub_download`, prints size and SHA-256, and compares against the SHA-256 the Hub records (`HfApi().get_paths_info`). It exits 1 on mismatch. It sets `HF_HUB_DISABLE_XET=1` by default (see section 8).
7. **Server (T3).** `.\scripts\start_server.ps1` (defaults: Q8_0, port 8080, context 16384, 99 GPU layers, KV f16, alias `MiniCPM5-2B`). The full command it runs is:
   ```
   llama-server.exe -m .local\models\MiniCPM5-2B-Q8_0.gguf --host 127.0.0.1 --port 8080 -c 16384 -ngl 99 -ctk f16 -ctv f16 -a MiniCPM5-2B --jinja -fa on -lv 4 --temp 1.0 --top-p 0.95 --min-p 0.0
   ```
   Each run is logged to `.local\logs\server-<time>-c<ctx>-<kv>.log` (UTF-8).
8. **Smoke tests (T4).** `python spikes\phase0\s1_health.py`, `s2_chat.py`, `s3_stream.py`.
9. **Tool calling (T5).** `python spikes\phase0\s4_tool_calls.py --runs 10` (about 70 requests). Then `python spikes\phase0\s4b_raw_output.py --runs 2` for the verbatim model output.
10. **Thinking (T6).** `python spikes\phase0\s5_thinking.py --runs 3 --tc1-runs 5`.
11. **Benchmarks (T7).** `.\spikes\phase0\run_bench_matrix.ps1` restarts the server for each row (B1–B5) and runs `s6_benchmark.py` against it. The run takes about 10 minutes.

The `--jinja` check from T5 (server without `--jinja`) was **not run**: the server filled `tool_calls` on every run, so the guide's conditional step did not apply.

---

## 4. Smoke tests (T4)

| Script | Result | Detail |
|---|---|---|
| `s1_health.py` | PASS | `/health` → `{"status":"ok"}`; `/v1/models` lists `MiniCPM5-2B`; `/props` `chat_template` is 9,059 chars and contains `<function name=`; `n_ctx` 16384 |
| `s2_chat.py` | PASS | Reply `391`. Usage: 36 prompt tokens, 87 completion tokens (most of them in `reasoning_content`). Timings: prefill 226.9 tok/s, generation 57.5 tok/s |
| `s3_stream.py` | PASS | Reply `391`. **Time to first token of any kind: 0.23 s. First visible content token: 2.32 s.** Total 2.34 s |

Raw results: `spikes\phase0\results\s1_health.json`, `s2_chat.json`, `s3_stream.json`.

**Key finding:** the model reasons before answering by default. The reasoning appears in `message.reasoning_content` (not in `content`) and takes about 2 s even for "17 × 23". Phase 1 must decide whether to keep thinking on (section 6).

---

## 5. Tool calling (T5)

### 5.1 Results table

Each case was run 10 times at the server's default sampling (temperature 1.0). "Parsed" means llama-server filled `message.tool_calls`. "Raw XML" means the call appeared as `<function …>` text in `message.content`.

| Case | User message | Valid | Parsed by server | Raw XML | Notes |
|---|---|---|---|---|---|
| TC1 | What's the weather in Paris? | **10/10** | 10/10 | 0/10 | always `get_weather` with `city="Paris"` |
| TC2 | Create hello.py … prints Hello and today's date. | **10/10** | 10/10 | 0/10 | `write_file`, path `hello.py`, multi-line content (about 60–80 chars, with `\n`) |
| TC3 | List the files in the current folder. | **10/10** | 10/10 | 0/10 | `run_command` with `Get-ChildItem` |
| TC4 | Weather in Paris and in Tokyo? | **10/10** | 10/10 | 0/10 | **two calls in one reply**, every run (`Paris`, `Tokyo`) |
| TC5 | What is the capital of France? | **8/10** | 0/10 | 0/10 | 2 runs **refused** ("I don't have access to geographical knowledge…"); the other 8 answered Paris without a tool |
| TC6 | Round trip with `{"temp_c": 18, "sky": "cloudy"}` | **10/10** | n/a | n/a | final answer contains 18 °C and "cloudy" every run |

Raw data: `spikes\phase0\results\tool_calls.json` (60 request/response pairs in `runs`, plus a summary).

The server parsed all 40 tool-call replies (TC1–TC4), and no raw XML ever reached the client. The model never wrote a malformed call, and no reasoning text contained `<function` either (checked across all 60 runs).

### 5.2 Raw examples

**(a) Server-parsed format**, verbatim `message` from TC1 run 1 (`tool_calls` populated, `content` empty):

```json
{
  "content": "",
  "tool_calls": [
    {
      "type": "function",
      "function": {"name": "get_weather", "arguments": "{\"city\":\"Paris\"}"},
      "id": "3cLkDe8zyrlygbhBd2VaTr2999LiKQ4K"
    }
  ]
}
```

Note that `arguments` is a JSON **string**, and a multi-line value (TC2) arrives as a JSON-escaped string with `\n`. Phase 1 must `json.loads` it.

**(b) The model's raw output** (before llama-server parses anything), from `s4b_raw_output.py`. Taken as the token-by-token text, after the reasoning block, for each case:

TC1:
```
</think>

<function name="get_weather"><param name="city">Paris</param></function><|im_end|>
```

TC2 (multi-line content, CDATA-wrapped):
```
</think>

<function name="write_file"><param name="path">hello.py</param><param name="content"><![CDATA[print("Hello")
from datetime import datetime
print(datetime.now())]]></param></function><|im_end|>
```

TC4 (two calls in one reply, run 1; run 2 is identical):
```
</think>

<function name="get_weather"><param name="city">Paris</param></function>
<function name="get_weather"><param name="city">Tokyo</param></function><|im_end|>
```

TC5 refusal (run 1):
```
</think>

I don't have access to geographical knowledge or tools that can retrieve capital city information. ...
```

Raw data: `spikes\phase0\results\raw_output.json` (`verbatim_text`, `token_ids` for each sample).

**Important for Phase 1:** the `content` string returned by the native `/completion` endpoint has the `<function …>`, `<param …>`, `</param>` and `</function>` tags **removed**, because they are special tokens. Build any raw-text parser from the token stream (`return_tokens: true`, then detokenise each token), not from `content`. Phase 1 should use `/v1/chat/completions` and rely on `tool_calls`, and keep the raw-XML parser only as a fallback.

### 5.3 Conclusions for Phase 1

- Use `/v1/chat/completions` with `tools`. Read `message.tool_calls`; parse `function.arguments` with `json.loads`.
- Keep a fallback parser for the raw format (`<function name="…">`, `<param name="…">…</param>`, `<![CDATA[…]]>`). It was never needed in Phase 0, but the template uses it and a server update could change the behaviour.
- Expect two calls in one reply for multi-item requests, and handle a list.
- Put a guard around tool use: if the user asks a plain question, the model may refuse (TC5), and with thinking off it may answer about a tool's subject without calling it (section 6).

---

## 6. Thinking mode (T6)

### 6.1 How to toggle, and where the output goes

- **Toggle per request:** `"chat_template_kwargs": {"enable_thinking": true}` or `false` in the request body.
- **Default:** thinking is **on**. Server default settings were not changed.
- **Where the reasoning goes:** with the default `--reasoning-format auto`, the reasoning text is in `message.reasoning_content`, and `message.content` holds only the answer. No `<think>` tags appeared in `content` in any run. (The alternative `--reasoning-format` values were not tried; the default was not confusing.)
- **Raw form:** the model still writes `</think>` (the opening tag is part of the template), which the server strips from `content`.

### 6.2 Comparison

Bat-and-ball question, 3 runs per mode:

| Thinking | Correct | Median completion tokens | Median time | Reasoning location |
|---|---|---|---|---|
| on | 3/3 | 1,250 | 19.2 s | `reasoning_content` |
| off | 3/3 | 253 | 3.8 s | none |

Tool call TC1, 5 runs per mode:

| Thinking | Valid | Median completion tokens | Median time |
|---|---|---|---|
| on | **5/5** | 78 | 1.18 s |
| off | **4/5** | 16 | 0.25 s |

The one failure with thinking off (run 1) produced **no tool call** and a made-up answer: "The current weather in Paris is sunny with a mild breeze." The model did not call the tool.

**Does thinking make tool calls more reliable?** The sample is too small to say for certain. The 5/5 vs 4/5 difference is one run. The failure mode is real, though, and it is the kind thinking may prevent.

**Is it worth the extra time?** For a tool turn, thinking costs about 1 s more (1.2 s vs 0.25 s). For a hard reasoning question it costs about 15 s more (19 s vs 3.8 s). Recommendation for Phase 1: default `enable_thinking: false` for ordinary turns and tool calls, and turn it on only for requests the user marks as hard, or when the model must plan several steps. Re-check this with a bigger sample in Phase 1.

Raw data: `spikes\phase0\results\thinking.json`.

---

## 7. Benchmarks (T7)

### 7.1 Method

`spikes\phase0\s6_benchmark.py` against each running server, with `run_bench_matrix.ps1` restarting the server per row. For each row:
- one unmeasured warm-up request;
- a **short prompt** (74 tokens; the guide targeted about 100) and a **long prompt** (4,111 tokens: a log of 200 lines and a question);
- both ask for 300 output tokens, with `ignore_eos: true`. All runs produced exactly 300 tokens;
- 3 runs per prompt. Each run: one non-streaming request (for llama-server's `timings`), then one streaming request (for time to first token);
- `cache_prompt: false`, so prefill numbers are not cache hits;
- VRAM via `nvidia-smi --query-gpu=memory.used` after each request (whole-GPU figure, includes the display);
- the layers check reads the server log written at startup.

Medians are reported. **Time to first token** is the first token of any kind (reasoning included), because thinking is on by default.

### 7.2 Results

| Row | Model | Context | KV | Layers on GPU | VRAM max (MiB) | Short: prefill tok/s | Short: gen tok/s | Short: TTFT | Long: prefill tok/s | Long: gen tok/s | Long: TTFT |
|---|---|---|---|---|---|---|---|---|---|---|---|
| B1 | Q8_0 | 8192 | f16 | 43/43 yes | 2,915 | 2,333 | 66.6 | 0.04 s | 3,741 | 62.0 | 1.10 s |
| **B2** | Q8_0 | 16384 | f16 | 43/43 yes | **3,259** | 2,333 | 66.5 | 0.04 s | 3,738 | 62.1 | 1.10 s |
| B3 | Q8_0 | 32768 | q8_0 | 43/43 yes | 3,327 | 2,138 | 63.4 | 0.04 s | 3,560 | 55.7 | 1.16 s |
| B4 | Q8_0 | 32768 | f16 | 43/43 yes | 3,852 | **576** | 61.5 | 0.14 s | **767** | 56.8 | **5.36 s** |
| B5 | Q4_K_M | 16384 | f16 | 43/43 yes | 2,290 | 2,622 | **100.6** | 0.04 s | 3,605 | **90.6** | 1.15 s |

Memory details from the startup logs (CUDA0 buffers):

| Row | Model buffer | KV cache | Compute buffer | Startup projection |
|---|---|---|---|---|
| B1 | 2,279.73 MiB | 336 MiB | 60 MiB | — |
| B2 | 2,279.73 MiB | 672 MiB | 68 MiB | — |
| B3 | 2,279.73 MiB | 714 MiB | 85 MiB | 3,081 MiB projected vs 3,295 MiB free |
| B4 | 2,279.73 MiB | 1,344 MiB | 85 MiB | **3,708 MiB projected vs 3,295 MiB free** ("cannot meet free memory target of 1024 MiB") |
| B5 | 1,340.64 MiB | 672 MiB | 68 MiB | — |

Raw data: `spikes\phase0\results\bench_B1_…json` to `bench_B5_…json`. Matrix log: `.local\logs\phase0-run-logs\bench_matrix3.log`.

### 7.3 Interpretation

- **Speed target met.** B2 generates at 62 tok/s, about twice the 30 tok/s target.
- **B4 does not fit comfortably.** It loads, but it needs more VRAM than is free at startup, and prefill drops about 5× (3,700 → 770 tok/s; TTFT 5.4 s on the long prompt). The GPU is almost full (3.85 GB of 4.1 GB). The most likely cause is that Windows' display driver (WDDM) pages GPU memory into system RAM when it runs out. This was not confirmed with a separate test.
- **B3 is the way to 32K.** Context 32,768 with a q8_0 KV cache costs about 10% generation speed and about 0.07 GB more VRAM than B2, and it keeps the prefill fast.
- **Q4_K_M is about 45% faster at generation** (91 vs 62 tok/s on the long prompt) and uses about 1 GB less VRAM. **Its answer quality was not tested in Phase 0.** Do not switch to it until we have run the tool-calling cases on it.

### 7.4 Recommendation

**Phase 1 default: B2** (Q8_0, `-c 16384`, `-ctk f16 -ctv f16`, `--jinja`, `-fa on`, `--min-p 0.0`). It keeps all 43 layers on the GPU with about 0.8 GB of VRAM headroom, generates at 62 tok/s, and prefills at about 3,700 tok/s. Use B3 when a session needs more than 16K tokens of context. Q4_K_M looks faster, but it needs a quality test before we use it.

### 7.5 Not done

- **B6, speculative decoding (stretch):** not attempted. The time-box was optional and the core tasks were the priority.

---

## 8. Problems hit and fixes (running log)

| # | Problem | Cause | Fix |
|---|---|---|---|
| 1 | GitHub `releases/latest` (v1.1.0) had no binaries, only `nightly-tag.txt` | The release is a tag; binaries are published under build numbers | Used build `b12774`, which the v1.1.0 asset file points to |
| 2 | Model download stalled at 0 bytes; `Invoke-WebRequest` also stalled | The `hf-xet` accelerated transport stalled on this network (plain HTTPS worked) | `download_model.py` sets `HF_HUB_DISABLE_XET=1` by default; set it to `0` to retry Xet |
| 3 | `HfApi.list_repo_files(timeout=…)` raised TypeError | `huggingface_hub` 2.5 has no `timeout` argument there | Removed the argument; timeouts set through environment variables |
| 4 | A process filter stopped more processes than intended (PowerShell hosts matched by command line) | Filter matched on command text | Refused by the tool before running; narrowed to `python.exe` and the download children |
| 5 | `Expand-Archive` failed with exit 53 | The cudart zip was still being written by `curl` | Waited for the download to finish, then extracted |
| 6 | `llama-server.exe` exited with `0xC0000135` (DLL not found) | Missing CUDA runtime DLLs | Extracted the cudart zip into the same folder |
| 7 | Still exits with `0xC0000135` after cudart | Microsoft C++ runtime (`MSVCP140.dll`, `VCRUNTIME140_1.dll`) not installed; confirmed by reading the import tables with `pefile` | Installed the VC++ 2015–2022 x64 Redistributable (approved, signed by Microsoft) |
| 8 | Default port is now **9931**, not 8080 | llama.cpp changed the default between versions | `start_server.ps1` always passes `--port` |
| 9 | Startup log: `failed to fit params … n_gpu_layers already set by user to 99, abort` | Harmless: the auto-fit check is skipped because we fix `-ngl 99`; the server still loads all 43 layers | None needed; noted so nobody is alarmed |
| 10 | Log showed no `offloaded N/N layers` line | Default log verbosity (3) hides model-load details | `start_server.ps1` passes `-lv 4` (parameter `-LogVerbosity`, default 4) |
| 11 | Layer check said "None" for every benchmark row | `Tee-Object` in Windows PowerShell 5.1 writes UTF-16; the benchmark read UTF-8 | Logs are now written as UTF-8 with a `StreamWriter`; the benchmark also reads UTF-16 logs from before the fix |
| 12 | Benchmark prefill numbers were wrong (`prompt_n=1` on repeat runs) | Prompt caching reused the previous prompt | `cache_prompt: false` in every benchmark request |
| 13 | First matrix results were invalid (B2 ran with B1's settings; B4 used B3's log) | A PowerShell race: the health check treated "llama-server not started yet" as "exited", then stopped a server that was still starting | Orchestrator waits on the wrapper process's exit, waits for port 8080 to be free, and passes `--expect-ctx` so the benchmark refuses a stale server. Invalid results were deleted and the matrix rerun |
| 14 | `Remove-Item` in the scratch folder was refused by the tool | Path policy | Left the partial/duplicate downloads there (harmless, outside the repo) |
| 15 | `ruff` reported `BLE001` (blind `except`) | Intentional broad catches in the download script | Marked with `# noqa: BLE001` and a reason |
| 16 | Stray llama-server processes from earlier runs | Background starts not stopped | `run_bench_matrix.ps1` stops servers before and after each row |

---

## 9. Open questions and risks for Phase 1

1. **Refusals with tools in context (TC5, 2 of 10).** The model sometimes refuses to answer a plain question because its tools do not cover it. Phase 1 should test this on the real CLI, and consider a system-prompt line such as "answer general questions directly; use tools only when they are needed".
2. **Made-up tool results with thinking off (TC1, 1 of 5).** The model answered the weather without calling the tool. Thinking reduces this on a small sample, but not to zero. Phase 1 should check tool results against actual tool calls. The 5-run sample is too small for a firm rate; test with 30+ runs.
3. **Thinking costs time.** It adds about 1 s to every tool turn and about 15 s to hard questions. Decide the default per request type (section 6).
4. **Multi-call and multi-turn behaviour was tested only in part.** TC4 (two calls) and TC6 (one round trip) pass. Longer conversations, several rounds of tools, and very large tool outputs were not tested.
5. **VRAM headroom is small.** At B2 about 0.8 GB is free. Other GPU apps (browsers, video) reduce it; B4 shows what happens when it runs out (5× slower prefill). Phase 1 should check free VRAM at startup and warn the user.
6. **Q4_K_M quality is unknown.** It is faster and smaller, but we have not run TC1–TC6 on it. Do that before choosing it.
7. **Security defaults of the server.** It is bound to `127.0.0.1` as the guide requires. Startup warnings show **no API key** and **CORS allows all origins** (`common`: "no API key is set and CORS allows all origins"). The built-in web UI is also on by default. Localhost-only limits exposure, but Phase 1 should consider `--no-webui` and/or `--api-key` from an environment variable (not hard-coded).
8. **Speculative decoding (B6)** could speed generation further. Not tested.
9. **Parallel slots.** The server started 4 slots (`n_slots = 4`, `kv_unified = true`). A single-user CLI may want `-np 1`; not measured.
10. **`--reasoning-format` alternatives** were not tried.

---

## 10. Exit criteria (from the guide, section 7)

| Criterion | Status |
|---|---|
| `start_server.ps1` starts Q8_0 with all layers on the GPU | ✅ 43/43 (every benchmark row) |
| Generation speed measured at the recommended configuration (target ≥ 30 tok/s) | ✅ 62.1 tok/s (B2, long prompt); 66.5 tok/s (B2, short prompt) |
| Tool calls: parsed `tool_calls` or raw XML, with saved examples of each | ✅ Parsed every time; raw XML examples captured from token output (section 5.2) |
| Tool-call success rates for TC1–TC6 | ✅ TC1–TC4 10/10, TC5 8/10, TC6 10/10 |
| Thinking toggle understood and documented | ✅ Section 6 |
| `docs/phase0-findings.md` complete; scripts and results in the layout | ✅ This file. Extra files: `spikes\phase0\s4b_raw_output.py`, `spikes\phase0\run_bench_matrix.ps1`, `.local\llama-server-help.txt`, `.local\logs\` |
| Nothing committed or pushed to git | ✅ No git used |

### Files produced

- `scripts\check_env.ps1`, `scripts\download_model.py`, `scripts\start_server.ps1`
- `spikes\phase0\requirements.txt`, `common.py`, `s1_health.py`, `s2_chat.py`, `s3_stream.py`, `s4_tool_calls.py`, `s4b_raw_output.py`, `s5_thinking.py`, `s6_benchmark.py`, `run_bench_matrix.ps1`
- `spikes\phase0\results\`: `s1_health.json`, `s2_chat.json`, `s3_stream.json`, `tool_calls.json`, `raw_output.json`, `thinking.json`, `bench_B1_…` to `bench_B5_…`
- `.local\llama.cpp\` (binaries), `.local\models\` (two GGUF files), `.local\logs\` (server and run logs)
- `docs\phase0-findings.md` (this file)
