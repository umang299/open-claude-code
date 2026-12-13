# `scripts/`: setup and operations

Scripts you run by hand around occ. Run them from the repo root. Background on the server is in
[docs/MODEL-SERVING.md](../docs/MODEL-SERVING.md).

| Script | What it does | When |
|---|---|---|
| `start_server.sh` | Starts llama-server with the documented settings, after checking the files, the port and free VRAM; creates the API key with `--new-key` | every working session, in its own terminal |
| `download_model.py` | Downloads a MiniCPM5-2B GGUF into `.local/models/` and verifies its SHA-256 | once per machine (or per model file) |
| `check_env.sh` | Prints GPU, VRAM, driver/CUDA version, Python, bash, free disk, GPU processes | new machine; "why is it slow?" |
| `token_budget.py` | Measures the system prompt and tool schemas in tokens with the server's `/tokenize` | after changing the prompt or a tool |

The `.sh` files must keep their executable bit and LF line endings. If an editor on the Windows
side of WSL drops the bit, run `chmod +x scripts/*.sh` (or call them as `bash scripts/…`).

---

## `start_server.sh`

```bash
scripts/start_server.sh                                     # the default: row B2 (Q8_0, 16K, f16 KV)
scripts/start_server.sh --ctx-size 32768 --kv-cache-type q8_0   # row B3: 32K context
scripts/start_server.sh --model ~/models/MiniCPM5-2B-Q4_K_M.gguf
scripts/start_server.sh --dry-run                           # checks + print the command; start nothing
scripts/start_server.sh --new-key                           # create ~/.occ/api_key (0600) and exit
```

| Option | Default | Meaning |
|---|---|---|
| `--model` | `.local/models/MiniCPM5-2B-Q8_0.gguf`, else `~/models/…` | GGUF to load |
| `--server` | `~/llama.cpp/build/bin/llama-server` | the llama-server binary |
| `--port` | `8080` | always passed explicitly (llama.cpp's own default changed to 9931) |
| `--ctx-size` | `16384` | context in tokens |
| `--gpu-layers` | `99` | layers on the GPU (99 = all) |
| `--kv-cache-type` | `f16` | `f16` or `q8_0` |
| `--alias` | `MiniCPM5-2B` | model name the server reports |
| `--log-verbosity` | `4` | 4 shows the layer-offload and buffer lines |
| `--no-log` | off | do not copy the output to `.local/logs/server-*.log` |
| `--parallel` | `1` | server slots (`-np`) |
| `--webui` | off | turn the built-in web UI back on |
| `--min-free-vram-mib` | `3100` | warn below this much free GPU memory |
| `--new-key` | | write a new random key to `~/.occ/api_key` (or `$OCC_API_KEY_FILE`) and exit |
| `--dry-run` | off | run every check and print the command, but do not start |

Always added: `--host 127.0.0.1 --jinja -fa on --temp 1.0 --top-p 0.95 --min-p 0.0 --repeat-penalty 1.05 --no-webui`.
Each flag's reason is in [MODEL-SERVING.md §3](../docs/MODEL-SERVING.md#3-the-server-command-flag-by-flag).

**The API key is never on a command line**, because any local process (including a command the
model runs) can read command lines with `ps`:
- if `~/.occ/api_key` exists, the server gets `--api-key-file ~/.occ/api_key` (a warning is shown
  if the file is readable by other users);
- else, if `OCC_API_KEY` is set, the key goes through a pipe (`--api-key-file /dev/fd/N`) and the
  variable is removed from the server's environment;
- else the server runs without a key.

It stops with a clear message if the server binary or the model is missing, or the port is in use.
The script `exec`s the server, so Ctrl+C reaches it directly. If it was left running in the
background, stop it with `pkill llama-server`.

## `download_model.py`

```bash
.venv/bin/python scripts/download_model.py                                   # MiniCPM5-2B-Q8_0.gguf
.venv/bin/python scripts/download_model.py --filename MiniCPM5-2B-Q4_K_M.gguf
```

Uses `huggingface_hub.hf_hub_download` from `openbmb/MiniCPM5-2B-GGUF`, then compares the file's
SHA-256 with the one the Hub records and exits 1 on a mismatch. It sets `HF_HUB_DISABLE_XET=1` by
default, because the Xet transport stalled at 0 bytes on this network (set it to `0` to retry Xet).
No token is needed; the model is public. (`huggingface_hub` is not an occ dependency: install it
in the venv first if needed.)

## `check_env.sh`

Prints, in order: GPU name, total and free VRAM, driver version and the **CUDA version the driver
supports** (choose a llama.cpp CUDA build at or below it); Python, the venv and bash; whether this
is WSL2 (and a warning if the repo is under `/mnt/`); free disk space (fails below the first
argument, default 10 GB); and the processes using the GPU. In WSL, Windows processes that use the
GPU are not listed.

## `token_budget.py`

```bash
.venv/bin/python scripts/token_budget.py       # the server must be running
```

Counts tokens with the model's own tokenizer (`POST /tokenize`) for the system prompt and for all
tool schemas, and checks them against the budgets (≤ 350 and ≤ 1,200). It reads the server address
and API key from the occ config. Last measured (2026-12-03, Linux, bash): **334 and 1,020**. Run it
after any change to `occ/agent/prompts.py`, a tool's `description`, or an `Args` model.
