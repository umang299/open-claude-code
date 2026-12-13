#!/usr/bin/env bash
# Start the MiniCPM5-2B llama-server on Linux with the documented Phase 0 settings (row B2).
#
# Settings:
#   --host 127.0.0.1    the server is never reachable from the network
#   --jinja             use the chat template stored in the GGUF (needed for tool calling)
#   -fa on              flash attention
#   --temp 1.0 --top-p 0.95 --min-p 0.0 --repeat-penalty 1.05
#                       --min-p 0.0 is required: llama.cpp's default of 0.05 makes this model
#                       repeat itself (MiniCPM docs)
#   -np 1, --no-webui (unless --webui), -lv 4
#
# The API key is never put on a command line (any local program can read those with `ps`):
#   - if ~/.occ/api_key exists (create it with --new-key), it is passed as --api-key-file;
#   - else, if OCC_API_KEY is set, it is handed over through a pipe (--api-key-file /dev/fd/N)
#     and removed from the server's environment;
#   - else the server runs without a key (it still listens on 127.0.0.1 only).
# occ uses the same order (the file first, then the variable), so both always agree.
#
# Before starting it checks that the binary and the model exist, that the port is free, and how
# much GPU memory is free (a warning only). The server output is copied to .local/logs/.
# Stop the server with Ctrl+C.
#
# Usage: scripts/start_server.sh [options]   (--help lists them)
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODEL_NAME="MiniCPM5-2B-Q8_0.gguf"
KEY_FILE="${OCC_API_KEY_FILE:-$HOME/.occ/api_key}"

if [[ -f "$REPO_ROOT/.local/models/$MODEL_NAME" ]]; then
    MODEL="$REPO_ROOT/.local/models/$MODEL_NAME"
else
    MODEL="$HOME/models/$MODEL_NAME"
fi
SERVER="$HOME/llama.cpp/build/bin/llama-server"
PORT=8080
CTX_SIZE=16384
GPU_LAYERS=99
KV_CACHE_TYPE=f16
ALIAS="MiniCPM5-2B"
LOG_VERBOSITY=4
PARALLEL=1
WEBUI=0
NO_LOG=0
MIN_FREE_VRAM_MIB=3100
DRY_RUN=0
NEW_KEY=0

usage() {
    cat <<EOF
Usage: scripts/start_server.sh [options]

  --model PATH            GGUF model file (default: $MODEL)
  --server PATH           llama-server binary (default: $SERVER)
  --port N                port on 127.0.0.1 (default: $PORT)
  --ctx-size N            context size (default: $CTX_SIZE; use 32768 with --kv-cache-type q8_0)
  --gpu-layers N          layers on the GPU (default: $GPU_LAYERS)
  --kv-cache-type T       f16 or q8_0 (default: $KV_CACHE_TYPE)
  --alias NAME            model alias (default: $ALIAS)
  --log-verbosity N       llama-server -lv (default: $LOG_VERBOSITY)
  --parallel N            server slots, 1-16 (default: $PARALLEL)
  --webui                 turn the built-in web UI on (off by default)
  --no-log                do not copy the output to .local/logs/
  --min-free-vram-mib N   warn below this much free GPU memory (default: $MIN_FREE_VRAM_MIB)
  --new-key               create a new random API key in $KEY_FILE (0600) and exit
  --dry-run               run every check and print the command, but do not start the server
  -h, --help              this help
EOF
}

fail() {
    echo "ERROR: $1" >&2
    [[ -n "${2:-}" ]] && echo "  What to check: $2" >&2
    exit 1
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --model) MODEL="$2"; shift 2 ;;
        --server) SERVER="$2"; shift 2 ;;
        --port) PORT="$2"; shift 2 ;;
        --ctx-size) CTX_SIZE="$2"; shift 2 ;;
        --gpu-layers) GPU_LAYERS="$2"; shift 2 ;;
        --kv-cache-type) KV_CACHE_TYPE="$2"; shift 2 ;;
        --alias) ALIAS="$2"; shift 2 ;;
        --log-verbosity) LOG_VERBOSITY="$2"; shift 2 ;;
        --parallel) PARALLEL="$2"; shift 2 ;;
        --webui) WEBUI=1; shift ;;
        --no-log) NO_LOG=1; shift ;;
        --min-free-vram-mib) MIN_FREE_VRAM_MIB="$2"; shift 2 ;;
        --new-key) NEW_KEY=1; shift ;;
        --dry-run) DRY_RUN=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) usage >&2; fail "unknown option: $1" ;;
    esac
done

# ---- 0. A new API key, if asked -------------------------------------------------
if [[ $NEW_KEY -eq 1 ]]; then
    umask 077
    mkdir -p "$(dirname "$KEY_FILE")"
    od -An -N16 -tx1 /dev/urandom | tr -d ' \n' > "$KEY_FILE"
    echo >> "$KEY_FILE"
    chmod 600 "$KEY_FILE"
    echo "Wrote a new API key to $KEY_FILE (mode 600). Restart the server to use it."
    exit 0
fi

# ---- 1. Check the arguments, the binary and the model ---------------------------
setup_hint="see docs/MODEL-SERVING.md"
[[ "$KV_CACHE_TYPE" == "f16" || "$KV_CACHE_TYPE" == "q8_0" ]] ||
    fail "--kv-cache-type must be f16 or q8_0, not $KV_CACHE_TYPE"
[[ "$PARALLEL" =~ ^[0-9]+$ && "$PARALLEL" -ge 1 && "$PARALLEL" -le 16 ]] ||
    fail "--parallel must be between 1 and 16"
[[ "$PORT" =~ ^[0-9]+$ && "$PORT" -ge 1024 && "$PORT" -le 65535 ]] ||
    fail "port $PORT is out of range" "use a port between 1024 and 65535"
[[ -x "$SERVER" ]] ||
    fail "llama-server not found or not executable: $SERVER" \
        "build llama.cpp with CUDA in ~/llama.cpp, or pass --server PATH; $setup_hint"
[[ -f "$MODEL" ]] ||
    fail "model file not found: $MODEL" \
        "run: .venv/bin/python scripts/download_model.py   (or pass --model PATH)"

# ---- 2. Check the port ------------------------------------------------------------
if command -v ss >/dev/null 2>&1; then
    if [[ -n "$(ss -ltnH "sport = :$PORT" 2>/dev/null)" ]]; then
        fail "port $PORT is already in use" \
            "another llama-server may still be running (stop it with: pkill llama-server), or pass --port"
    fi
fi

# ---- 2b. Check free VRAM. A warning only: the server still starts. -------------
# Row B2 needs about 3,020 MiB; with less, prefill can slow down sharply.
free_vram=""
if command -v nvidia-smi >/dev/null 2>&1; then
    free_vram="$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits 2>/dev/null |
        head -n1 | tr -d ' ' || true)"
fi
if [[ ! "$free_vram" =~ ^[0-9]+$ ]]; then
    echo "Could not read free VRAM with nvidia-smi; continuing without the check."
elif [[ "$free_vram" -lt "$MIN_FREE_VRAM_MIB" ]]; then
    echo "WARNING: only $free_vram MiB of GPU memory is free. Row B2 needs about 3,020 MiB." \
        "Close GPU-heavy apps for the best speed. Starting anyway." >&2
else
    echo "Free GPU memory: $free_vram MiB (threshold $MIN_FREE_VRAM_MIB MiB)."
fi

# ---- 2c. Build the command ----------------------------------------------------------
args=(
    -m "$MODEL"
    --host 127.0.0.1
    --port "$PORT"
    -c "$CTX_SIZE"
    -ngl "$GPU_LAYERS"
    -ctk "$KV_CACHE_TYPE" -ctv "$KV_CACHE_TYPE"
    -a "$ALIAS"
    --jinja
    -fa on
    -np "$PARALLEL"
    -lv "$LOG_VERBOSITY"
    --temp 1.0 --top-p 0.95 --min-p 0.0 --repeat-penalty 1.05
)
[[ $WEBUI -eq 1 ]] || args+=(--no-webui)

key_source="none"
if [[ -f "$KEY_FILE" ]]; then
    if [[ -n "$(find "$KEY_FILE" -perm /077 2>/dev/null)" ]]; then
        echo "WARNING: $KEY_FILE is readable by other users; run: chmod 600 $KEY_FILE" >&2
    fi
    key_source="file"
    file_key="$(grep -v '^[[:space:]]*#' "$KEY_FILE" | grep -m1 '[^[:space:]]' | tr -d '[:space:]' || true)"
    if [[ -n "${OCC_API_KEY:-}" && "$OCC_API_KEY" != "$file_key" ]]; then
        echo "NOTE: OCC_API_KEY is also set and differs from $KEY_FILE; the server uses the file." >&2
        echo "      occ does the same. To avoid confusion, remove OCC_API_KEY (on WSL it may come" >&2
        echo "      from Windows through WSLENV: drop 'OCC_API_KEY/u' from the Windows WSLENV variable)." >&2
    fi
    unset file_key
elif [[ -n "${OCC_API_KEY:-}" ]]; then
    key_source="env"
fi

echo
echo "Starting the model server:"
case "$key_source" in
    file) echo "  API key: from $KEY_FILE (--api-key-file)" ;;
    env) echo "  API key: from OCC_API_KEY, passed through a pipe (never on the command line)" ;;
    none) echo "  API key: none. Create one with: scripts/start_server.sh --new-key" ;;
esac
printf ' %q' "$SERVER" "${args[@]}"
[[ "$key_source" != "none" ]] && printf ' --api-key-file <%s>' "$key_source"
echo
echo
echo "Endpoint: http://127.0.0.1:$PORT   (model alias: $ALIAS)"
echo "Stop with Ctrl+C."
echo

if [[ $DRY_RUN -eq 1 ]]; then
    echo "Dry run: not starting the server."
    exit 0
fi

# ---- 3. Run in the foreground, copying the output to a log file --------------------
if [[ $NO_LOG -eq 0 ]]; then
    log_dir="$REPO_ROOT/.local/logs"
    mkdir -p "$log_dir"
    log_file="$log_dir/server-$(date +%Y%m%d-%H%M%S)-c$CTX_SIZE-$KV_CACHE_TYPE.log"
    echo "Log file: $log_file"
    echo
    exec > >(tee -a "$log_file") 2>&1
fi

# `exec` replaces this shell, so Ctrl+C reaches llama-server directly.
case "$key_source" in
    file)
        unset OCC_API_KEY # not needed by the server; keep it out of /proc/<pid>/environ
        exec "$SERVER" "${args[@]}" --api-key-file "$KEY_FILE"
        ;;
    env)
        key="$OCC_API_KEY"
        unset OCC_API_KEY # keep it out of the server's environment (/proc/<pid>/environ)
        exec "$SERVER" "${args[@]}" --api-key-file <(printf '%s\n' "$key")
        ;;
    none) exec "$SERVER" "${args[@]}" ;;
esac
