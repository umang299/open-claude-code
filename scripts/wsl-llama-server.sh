#!/usr/bin/env bash
# Runs llama-server inside WSL for scripts/start_server.ps1.
#
# Usage: wsl-llama-server.sh <path-to-llama-server> [llama-server arguments...]
#
# The API key is read from the environment (OCC_API_KEY, passed in from Windows through WSLENV)
# and added here, so it never appears on the Windows command line of wsl.exe. `exec` replaces this
# shell with the server, so Ctrl+C in the Windows terminal reaches llama-server directly.
set -euo pipefail

server="$1"
shift

if [ -n "${OCC_API_KEY:-}" ]; then
    exec "$server" "$@" --api-key "$OCC_API_KEY"
fi
exec "$server" "$@"
