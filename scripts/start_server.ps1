<#
.SYNOPSIS
    Starts the MiniCPM5-2B llama-server inside WSL2 with the documented Phase 0 settings.

.DESCRIPTION
    The model server runs only inside WSL2 (Ubuntu). The native Windows build of llama.cpp is not
    used: Windows Smart App Control blocks it because it is unsigned
    (content/issues/2026-12-02-smart-app-control-blocks-llama-server.md). wsl.exe is signed by
    Microsoft, and Linux programs inside WSL are not checked by Smart App Control. occ, on Windows,
    connects to http://127.0.0.1:8080: WSL forwards the port to Windows.

    Settings:
      - --host 127.0.0.1    the server is never reachable from the network
      - --jinja             use the chat template stored in the GGUF (needed for tool calling)
      - -fa on              flash attention
      - --temp 1.0 --top-p 0.95 --min-p 0.0
                            --min-p 0.0 is required: llama.cpp's default of 0.05 makes this
                            model repeat itself (MiniCPM docs)
      - -np 1, --no-webui (unless -WebUi), -lv 4

    Before starting it checks that WSL, the distribution, the server binary and the model exist,
    that the port is free, and how much GPU memory is free (a warning only). It prints the full
    command (the API key masked as ***) and writes the server output to .local\logs\ as UTF-8.

    The API key: if OCC_API_KEY is set on Windows, it is passed into WSL as an environment
    variable (WSLENV) and added by scripts/wsl-llama-server.sh. It is never put on the wsl.exe
    command line, where other Windows programs could read it.

    WSL setup (once): see docs/MODEL-SERVING.md. In short: WSL2 + Ubuntu-24.04, the CUDA toolkit
    for WSL, llama.cpp build b12774 built with -DGGML_CUDA=ON in ~/llama.cpp, and the model copied
    to ~/models.

    Stop the server with Ctrl+C.

.EXAMPLE
    .\scripts\start_server.ps1
.EXAMPLE
    .\scripts\start_server.ps1 -CtxSize 32768 -KvCacheType q8_0
.EXAMPLE
    .\scripts\start_server.ps1 -DryRun
        Runs every check and prints the command (with the key masked) without starting anything.
#>

[CmdletBinding()]
param(
    # Model file inside WSL ("~" is the Linux home folder).
    [string]$ModelPath = "~/models/MiniCPM5-2B-Q8_0.gguf",
    [int]$Port = 8080,
    [int]$CtxSize = 16384,
    [int]$GpuLayers = 99,
    [ValidateSet("f16", "q8_0")]
    [string]$KvCacheType = "f16",
    [string]$Alias = "MiniCPM5-2B",
    # WSL distribution that holds the Linux build.
    [string]$Distro = "Ubuntu-24.04",
    # llama-server binary inside WSL ("~" is the Linux home folder).
    [string]$LinuxServer = "~/llama.cpp/build/bin/llama-server",
    # Log verbosity. 3 hides the model-load details (layers offloaded, buffer sizes);
    # 4 (info) prints them, so the startup log can prove that all layers are on the GPU.
    [int]$LogVerbosity = 4,
    [switch]$NoLog,
    # Number of server slots. occ is a single-user CLI, so 1 is the default.
    [ValidateRange(1, 16)]
    [int]$Parallel = 1,
    # Turn the built-in web UI back on (it is off by default).
    [switch]$WebUi,
    # Free VRAM below this value (MiB) prints a warning. The value is a parameter so the check can
    # be tested with a fake threshold.
    [int]$MinFreeVramMiB = 3100,
    # Run every check and print the command, but do not start the server.
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot
# wsl.exe writes UTF-16 by default; WSL_UTF8 makes its own messages UTF-8. The server's output
# is UTF-8 as well, so read native output as UTF-8.
$env:WSL_UTF8 = "1"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

function Resolve-RepoPath([string]$Path) {
    if ([System.IO.Path]::IsPathRooted($Path)) { return $Path }
    return Join-Path $RepoRoot $Path
}

function Stop-WithError([string]$Message, [string]$Hint) {
    Write-Host "ERROR: $Message" -ForegroundColor Red
    if ($Hint) { Write-Host "  What to check: $Hint" -ForegroundColor Yellow }
    exit 1
}

# Run a program inside the WSL distribution and return its output (exit code in $LASTEXITCODE).
# --exec runs it directly, with no Linux shell to reinterpret the arguments.
function Invoke-Wsl([string[]]$Command) {
    return & wsl.exe -d $Distro --exec @Command 2>&1
}

$setupHint = "see the WSL setup steps in docs/MODEL-SERVING.md"

# ---- 1. Check WSL, the server binary and the model ---------------------------
if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
    Stop-WithError "wsl.exe not found: WSL is not installed" `
        "install it with 'wsl --install -d $Distro' in an Administrator PowerShell; $setupHint"
}
$distros = @(& wsl.exe --list --quiet 2>$null | ForEach-Object { ($_ -replace "`0", "").Trim() } | Where-Object { $_ })
if ($distros -notcontains $Distro) {
    Stop-WithError "WSL distribution '$Distro' not found (installed: $($distros -join ', '))" `
        "install it with 'wsl --install -d $Distro', or pass -Distro <name>"
}
$linuxHome = ((Invoke-Wsl @("sh", "-c", 'echo $HOME')) | Select-Object -Last 1).ToString().Trim()
if ($LASTEXITCODE -ne 0 -or -not $linuxHome.StartsWith("/")) {
    Stop-WithError "cannot start the WSL distribution '$Distro' ($linuxHome)" "run 'wsl -d $Distro' once by hand"
}
$expand = { param($p) if ($p.StartsWith("~/")) { $linuxHome + $p.Substring(1) } else { $p } }
$modelFile = & $expand $ModelPath
$linuxServerPath = & $expand $LinuxServer

Invoke-Wsl @("test", "-x", $linuxServerPath) | Out-Null
if ($LASTEXITCODE -ne 0) {
    Stop-WithError "llama-server not found in WSL: $linuxServerPath" `
        "build llama.cpp with CUDA in ~/llama.cpp, or pass -LinuxServer <path>; $setupHint"
}
Invoke-Wsl @("test", "-f", $modelFile) | Out-Null
if ($LASTEXITCODE -ne 0) {
    Stop-WithError "model file not found in WSL: $modelFile" `
        "copy it: cp /mnt/d/open-claude-code/.local/models/MiniCPM5-2B-Q8_0.gguf ~/models/   (or pass -ModelPath)"
}
$wrapper = ((Invoke-Wsl @("wslpath", "-a", (Join-Path $PSScriptRoot "wsl-llama-server.sh"))) | Select-Object -Last 1).ToString().Trim()
if ($LASTEXITCODE -ne 0 -or -not $wrapper.StartsWith("/")) {
    Stop-WithError "cannot translate the path of scripts\wsl-llama-server.sh for WSL ($wrapper)" ""
}

# ---- 2. Check the port -------------------------------------------------------
if ($Port -lt 1024 -or $Port -gt 65535) { Stop-WithError "port $Port is out of range" "use a port between 1024 and 65535" }

$listening = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($listening) {
    Stop-WithError "port $Port is already in use (owning PID $($listening[0].OwningProcess))" `
        "another llama-server may still be running (stop it with: wsl -d $Distro -- pkill llama-server), or pass -Port."
}

# ---- 2b. Check free VRAM. A warning only: the server still starts. -----------
# The Phase 0 benchmark (row B2) needs about 3,020 MiB; below the threshold, prefill can slow down
# sharply because Windows pages GPU memory out to system RAM. Windows and WSL share the GPU, so the
# Windows nvidia-smi is the right place to ask.
function Get-FreeVramMiB {
    try {
        $out = & nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits
        if ($LASTEXITCODE -ne 0 -or -not $out) { return $null }
        return [int](($out | Select-Object -First 1).ToString().Trim())
    } catch {
        return $null
    }
}

$freeVram = Get-FreeVramMiB
if ($null -eq $freeVram) {
    Write-Host "Could not read free VRAM with nvidia-smi; continuing without the check." -ForegroundColor DarkYellow
} elseif ($freeVram -lt $MinFreeVramMiB) {
    $warning = ("WARNING: only {0:N0} MiB of GPU memory is free. Row B2 needs about 3,020 MiB. " +
        "Close GPU-heavy apps (browsers, video, games) for the best speed. Starting anyway.") `
        -f $freeVram
    Write-Host $warning -ForegroundColor Yellow
} else {
    $ok = "Free GPU memory: {0:N0} MiB (threshold {1:N0} MiB)." -f $freeVram, $MinFreeVramMiB
    Write-Host $ok -ForegroundColor Green
}

# ---- 2c. Build the command -----------------------------------------------------
$ctk = $KvCacheType
$cmdArgs = @(
    "-d", $Distro, "--exec", "bash", $wrapper, $linuxServerPath,
    "-m", $modelFile,
    "--host", "127.0.0.1",
    "--port", $Port,
    "-c", $CtxSize,
    "-ngl", $GpuLayers,
    "-ctk", $ctk, "-ctv", $ctk,
    "-a", $Alias,
    "--jinja",
    "-fa", "on",
    "-np", $Parallel,
    "-lv", $LogVerbosity,
    "--temp", "1.0", "--top-p", "0.95", "--min-p", "0.0"
)
if (-not $WebUi) { $cmdArgs += "--no-webui" }
$cmdArgs = @($cmdArgs | ForEach-Object { "$_" })
$displayArgs = @($cmdArgs)

# The API key is never shown and never put on the command line: it is passed into WSL as an
# environment variable, and wsl-llama-server.sh adds --api-key there.
$apiKey = $env:OCC_API_KEY
if (-not [string]::IsNullOrEmpty($apiKey)) {
    $shared = @(($env:WSLENV -split ":") | Where-Object { $_ -and $_ -notmatch "^OCC_API_KEY(/|$)" })
    $env:WSLENV = (@($shared) + "OCC_API_KEY/u") -join ":"
    $displayArgs += @("--api-key", "***")
    Write-Host "API key: set from OCC_API_KEY (masked in this output)." -ForegroundColor Cyan
} else {
    Write-Host "API key: none (OCC_API_KEY is not set). Fine for localhost only." -ForegroundColor DarkGray
}

$displayCmd = 'wsl.exe ' + (($displayArgs | ForEach-Object { if ($_ -match '\s') { "`"$_`"" } else { $_ } }) -join ' ')
Write-Host ""
Write-Host "Starting model server in WSL ($Distro):" -ForegroundColor Cyan
Write-Host $displayCmd
Write-Host ""
Write-Host "Endpoint: http://127.0.0.1:$Port   (model alias: $Alias)"
Write-Host "Stop with Ctrl+C."
Write-Host ""

if ($DryRun) {
    Write-Host "Dry run: not starting the server." -ForegroundColor Cyan
    exit 0
}

# ---- 3. Run in the foreground, logging a copy of the output -------------------
# llama-server writes its log to stderr. With 'Stop', PowerShell turns those native stderr
# lines into terminating errors when they are redirected, so relax it for the server run only.
$ErrorActionPreference = 'Continue'
if ($NoLog) {
    & wsl.exe @cmdArgs
} else {
    $logDir = Resolve-RepoPath ".local\logs"
    New-Item -ItemType Directory -Force -Path $logDir | Out-Null
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $logFile = Join-Path $logDir "server-$stamp-c$CtxSize-$ctk.log"
    Write-Host "Log file: $logFile"
    Write-Host ""
    # Tee-Object writes UTF-16 in Windows PowerShell 5.1, which the benchmark cannot read as text,
    # so write the log as UTF-8 ourselves and echo each line to the console.
    $writer = New-Object System.IO.StreamWriter($logFile, $false, (New-Object System.Text.UTF8Encoding($false)))
    $writer.AutoFlush = $true
    try {
        & wsl.exe @cmdArgs 2>&1 | ForEach-Object {
            $line = "$_"
            Write-Host $line
            $writer.WriteLine($line)
        }
    } finally {
        $writer.Dispose()
    }
}
exit $LASTEXITCODE
