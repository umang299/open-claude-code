# `scripts/`: setup and operations

Scripts you run by hand around occ. Run them from the repo root. Background on the server is in
[docs/MODEL-SERVING.md](../docs/MODEL-SERVING.md).

| Script | What it does | When |
|---|---|---|
| `start_server.ps1` | Starts llama-server with the documented settings, after checking files, port and free VRAM | every working session, in its own terminal |
| `download_model.py` | Downloads a MiniCPM5-2B GGUF into `.local/models/` and verifies its SHA-256 | once per machine (or per model file) |
| `check_env.ps1` | Prints GPU, VRAM, driver/CUDA version, Python, free disk, GPU processes | new machine; "why is it slow?" |
| `token_budget.py` | Measures the system prompt and tool schemas in tokens with the server's `/tokenize` | after changing the prompt or a tool |

---

## `start_server.ps1`

```powershell
.\scripts\start_server.ps1                                  # the default: row B2 (Q8_0, 16K, f16 KV)
.\scripts\start_server.ps1 -CtxSize 32768 -KvCacheType q8_0 # row B3: 32K context
.\scripts\start_server.ps1 -ModelPath .local\models\MiniCPM5-2B-Q4_K_M.gguf
.\scripts\start_server.ps1 -DryRun                          # checks + print the command; start nothing
```

| Parameter | Default | Meaning |
|---|---|---|
| `-ModelPath` | `.local\models\MiniCPM5-2B-Q8_0.gguf` | GGUF to load |
| `-Port` | `8080` | always passed explicitly (llama.cpp's own default changed to 9931) |
| `-CtxSize` | `16384` | context in tokens |
| `-GpuLayers` | `99` | layers on the GPU (99 = all) |
| `-KvCacheType` | `f16` | `f16` or `q8_0` |
| `-Alias` | `MiniCPM5-2B` | model name the server reports |
| `-ServerDir` | `.local\llama.cpp` | where `llama-server.exe` (or a newer `llama.exe serve`) lives |
| `-LogVerbosity` | `4` | 4 shows the layer-offload and buffer lines |
| `-NoLog` | off | do not write `.local\logs\server-*.log` |
| `-Parallel` | `1` | server slots (`-np`) |
| `-WebUi` | off | turn the built-in web UI back on |
| `-MinFreeVramMiB` | `3100` | warn (yellow) below this much free GPU memory |
| `-DryRun` | off | run every check and print the command, but do not start |

Always added: `--host 127.0.0.1 --jinja -fa on --temp 1.0 --top-p 0.95 --min-p 0.0`, and
`--api-key` if `OCC_API_KEY` is set (shown as `***`). Each flag's reason is in
[MODEL-SERVING.md §3](../docs/MODEL-SERVING.md#3-the-server-command-flag-by-flag).

It stops with a clear message if the model or server binary is missing or the port is in use.
The log is written as UTF-8 with a `StreamWriter`, because `Tee-Object` in Windows PowerShell 5.1
writes UTF-16. Stop the server with Ctrl+C (or `Stop-Process -Name llama-server` for one started
in a hidden window).

## `download_model.py`

```powershell
python scripts\download_model.py                                   # MiniCPM5-2B-Q8_0.gguf
python scripts\download_model.py --filename MiniCPM5-2B-Q4_K_M.gguf
```

Uses `huggingface_hub.hf_hub_download` from `openbmb/MiniCPM5-2B-GGUF`, then compares the file's
SHA-256 with the one the Hub records and exits 1 on a mismatch. It sets `HF_HUB_DISABLE_XET=1` by
default, because the Xet transport stalled at 0 bytes on this network (set it to `0` to retry Xet).
No token is needed; the model is public.

## `check_env.ps1`

Prints, in order: GPU name, total and free VRAM, driver version and the **CUDA version the driver
supports** (choose a llama.cpp CUDA build at or below it); Python version; free disk space (fails
below `-MinFreeDiskGB`, default 10); and the processes using the GPU. Listing GPU processes may need
an elevated shell.

## `token_budget.py`

```powershell
python scripts\token_budget.py       # the server must be running
```

Counts tokens with the model's own tokenizer (`POST /tokenize`) for the system prompt and for all
tool schemas, and checks them against the budgets (≤ 350 and ≤ 1,200). Last measured: 337 and
1,042 (Git Bash). Run it after any change to `occ/agent/prompts.py`, a tool's `description`, or an
`Args` model.
