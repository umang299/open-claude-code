<#
.SYNOPSIS
    Starts the MiniCPM5-2B llama-server with the documented Phase 0 settings.

.DESCRIPTION
    Runs llama-server in the foreground, bound to 127.0.0.1 only, with the settings the Phase 0
    guide documents:
      - --jinja             use the chat template stored in the GGUF (needed for tool calling)
      - -fa                 flash attention
      - --temp 1.0 --top-p 0.95 --min-p 0.0
                            --min-p 0.0 is required: llama.cpp's default of 0.05 makes this
                            model repeat itself (MiniCPM docs).

    Before starting it checks that the model file and the server executable exist, prints the
    full command so it can be copied when debugging, and tees the server output to a log file in
    .local\logs\ (benchmarks read the log to confirm that all layers are on the GPU).

    Phase 1 changes:
      - the built-in web UI is OFF by default (--no-webui); -WebUi turns it back on;
      - if the environment variable OCC_API_KEY is set, it is passed as --api-key. The key is
        never printed: the displayed command shows *** instead;
      - -Parallel sets the number of server slots (-np, default 1 for a single-user CLI);
      - before starting, free VRAM is read with nvidia-smi. Below -MinFreeVramMiB (3,100) a yellow
        warning is printed, but the server still starts.

    Stop the server with Ctrl+C.

.EXAMPLE
    .\scripts\start_server.ps1
.EXAMPLE
    .\scripts\start_server.ps1 -CtxSize 32768 -KvCacheType q8_0
.EXAMPLE
    .\scripts\start_server.ps1 -DryRun -MinFreeVramMiB 99999
        Prints the checks and the command (with the key masked) without starting anything.
#>

[CmdletBinding()]
param(
    [string]$ModelPath = ".local\models\MiniCPM5-2B-Q8_0.gguf",
    [int]$Port = 8080,
    [int]$CtxSize = 16384,
    [int]$GpuLayers = 99,
    [ValidateSet("f16", "q8_0")]
    [string]$KvCacheType = "f16",
    [string]$Alias = "MiniCPM5-2B",
    [string]$ServerDir = ".local\llama.cpp",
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

function Resolve-RepoPath([string]$Path) {
    if ([System.IO.Path]::IsPathRooted($Path)) { return $Path }
    return Join-Path $RepoRoot $Path
}

function Stop-WithError([string]$Message, [string]$Hint) {
    Write-Host "ERROR: $Message" -ForegroundColor Red
    if ($Hint) { Write-Host "  What to check: $Hint" -ForegroundColor Yellow }
    exit 1
}

# ---- 1. Check the model file and the server executable ----------------------
$modelFile = Resolve-RepoPath $ModelPath
if (-not (Test-Path -LiteralPath $modelFile -PathType Leaf)) {
    Stop-WithError "model file not found: $modelFile" `
        "run: python scripts\download_model.py   (downloads MiniCPM5-2B-Q8_0.gguf into .local\models)"
}

$serverDirFull = Resolve-RepoPath $ServerDir
$serverExe = Join-Path $serverDirFull "llama-server.exe"
$serverArgsPrefix = @()
if (-not (Test-Path -LiteralPath $serverExe -PathType Leaf)) {
    $single = Join-Path $serverDirFull "llama.exe"
    if (Test-Path -LiteralPath $single -PathType Leaf) {
        # Newer llama.cpp builds may ship one executable that takes a subcommand.
        $serverExe = $single
        $serverArgsPrefix = @("serve")
    } else {
        Stop-WithError "no llama-server.exe (or llama.exe) found in $serverDirFull" `
            "unzip the llama.cpp Windows CUDA build AND its cudart zip into .local\llama.cpp (same folder). See the findings report, T2."
    }
}

# ---- 2. Build the command ----------------------------------------------------
if ($Port -lt 1024 -or $Port -gt 65535) { Stop-WithError "port $Port is out of range" "use a port between 1024 and 65535" }

$listening = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($listening) {
    Stop-WithError "port $Port is already in use (owning PID $($listening[0].OwningProcess))" `
        "another llama-server may still be running. Find it in Task Manager (or: Get-Process -Id $($listening[0].OwningProcess)) and stop it, or pass -Port."
}

# ---- 2b. Check free VRAM. A warning only: the server still starts. -----------
# The Phase 0 benchmark (row B2) needs about 3,020 MiB; below the threshold, prefill can slow down
# sharply because Windows pages GPU memory out to system RAM.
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
    $serverArgsPrefix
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

# The API key is passed to llama-server but never shown: the displayed command has *** instead.
$apiKey = $env:OCC_API_KEY
$displayArgs = @($cmdArgs | ForEach-Object { "$_" })
if (-not [string]::IsNullOrEmpty($apiKey)) {
    $cmdArgs += @("--api-key", $apiKey)
    $displayArgs += @("--api-key", "***")
    Write-Host "API key: set from OCC_API_KEY (masked in this output)." -ForegroundColor Cyan
} else {
    Write-Host "API key: none (OCC_API_KEY is not set). Fine for localhost only." -ForegroundColor DarkGray
}
$cmdArgs = @($cmdArgs | ForEach-Object { "$_" })

$displayCmd = '"' + $serverExe + '" ' + (($displayArgs | ForEach-Object { if ($_ -match '\s') { "`"$_`"" } else { $_ } }) -join ' ')
Write-Host ""
Write-Host "Starting model server:" -ForegroundColor Cyan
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
$serverWorkDir = Split-Path -Parent $serverExe
$runArgs = $cmdArgs
if ($NoLog) {
    & $serverExe @runArgs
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
    Push-Location $serverWorkDir
    try {
        & $serverExe @runArgs 2>&1 | ForEach-Object {
            $line = "$_"
            Write-Host $line
            $writer.WriteLine($line)
        }
    } finally {
        Pop-Location
        $writer.Dispose()
    }
}
exit $LASTEXITCODE
