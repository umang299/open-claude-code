#!/usr/bin/env bash
# Print the machine facts occ and the model server depend on.
#
# Reports, in order:
#   1. GPU name, total/free VRAM, driver version and the CUDA version the driver supports;
#   2. Python version, bash, and free disk space on the file system that holds the repo
#      (need >= 10 GB);
#   3. processes currently using the GPU (browsers and games eat VRAM).
#
# Exits with 1 if nvidia-smi or python3 is missing, or if free disk space is below the minimum.
# Usage: scripts/check_env.sh [min-free-disk-gb]
set -uo pipefail

MIN_FREE_DISK_GB="${1:-10}"
REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

section() {
    printf '\n%s\n%s\n%s\n' "$(printf '=%.0s' {1..70})" "$1" "$(printf '=%.0s' {1..70})"
}
fail() {
    echo "FAIL: $1" >&2
    exit 1
}

section "1. GPU and driver"
command -v nvidia-smi >/dev/null 2>&1 ||
    fail "nvidia-smi not found on PATH. Install or repair the NVIDIA driver (in WSL: the Windows driver), then re-run."
nvidia-smi
echo
nvidia-smi --query-gpu=name,memory.total,memory.free,driver_version --format=csv,noheader,nounits |
    head -n1 | awk -F', *' '{
        printf "GPU name       : %s\nTotal VRAM     : %s MiB\nFree VRAM      : %s MiB\nDriver version : %s\n",
               $1, $2, $3, $4 }'

section "2. Python, bash and disk"
command -v python3 >/dev/null 2>&1 || fail "python3 not found on PATH."
echo "python3        : $(python3 --version 2>&1)"
if [[ -x "$REPO_ROOT/.venv/bin/python" ]]; then
    echo "venv python    : $("$REPO_ROOT/.venv/bin/python" --version 2>&1)"
else
    echo "venv python    : missing (create it: python3 -m venv .venv)"
fi
echo "bash           : $(command -v bash) ($BASH_VERSION)"
if grep -qi microsoft /proc/version 2>/dev/null; then
    echo "kernel         : WSL2 ($(uname -r))"
    case "$REPO_ROOT" in
        /mnt/*) echo "WARNING: the repo is on a Windows drive ($REPO_ROOT); keep it under ~ for speed." ;;
    esac
else
    echo "kernel         : $(uname -r)"
fi
free_kb="$(df -Pk "$REPO_ROOT" | awk 'NR==2 {print $4}')"
free_gb=$((free_kb / 1024 / 1024))
echo "free disk      : $free_gb GB on $(df -P "$REPO_ROOT" | awk 'NR==2 {print $6}') (need >= $MIN_FREE_DISK_GB GB)"
[[ "$free_gb" -ge "$MIN_FREE_DISK_GB" ]] || fail "only $free_gb GB free; need $MIN_FREE_DISK_GB GB."

section "3. Processes using the GPU"
apps="$(nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv,noheader 2>/dev/null)"
if [[ -n "$apps" ]]; then
    echo "$apps"
else
    echo "(none reported; in WSL, Windows processes are not listed here)"
fi
echo
echo "OK"
