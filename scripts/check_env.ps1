<#
.SYNOPSIS
    Prints the machine facts needed for the Phase 0 model-serving spike.

.DESCRIPTION
    Reports, in order:
      1. GPU name, total/free VRAM, driver version and the CUDA version the driver supports
         (all from nvidia-smi; the CUDA version is in its header line).
      2. Python version and free disk space on the drive that holds the repo (need >= 10 GB).
      3. Processes currently using the GPU (browsers and games eat VRAM).

    Exits with code 1 if nvidia-smi or Python is missing, or if free disk space is below the minimum.

.EXAMPLE
    .\scripts\check_env.ps1
#>

[CmdletBinding()]
param(
    [double]$MinFreeDiskGB = 10
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$DriveLetter = (Split-Path -Qualifier $RepoRoot).TrimEnd(':')

function Write-Section([string]$Title) {
    Write-Host ""
    Write-Host ("=" * 70)
    Write-Host $Title
    Write-Host ("=" * 70)
}

function Fail([string]$Message) {
    Write-Host "FAIL: $Message" -ForegroundColor Red
    exit 1
}

# ---- 1. GPU --------------------------------------------------------------
Write-Section "1. GPU and driver"

$smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
if (-not $smi) {
    Fail "nvidia-smi not found on PATH. Install or repair the NVIDIA driver, then re-run."
}

$header = & nvidia-smi
$headerText = $header -join "`n"
Write-Host $headerText

$query = & nvidia-smi --query-gpu=name,memory.total,memory.free,driver_version --format=csv,noheader,nounits
$fields = ($query | Select-Object -First 1) -split ',\s*'
if ($fields.Count -eq 4) {
    Write-Host ""
    Write-Host ("GPU name       : {0}" -f $fields[0])
    Write-Host ("Total VRAM     : {0} MiB" -f $fields[1])
    Write-Host ("Free VRAM      : {0} MiB" -f $fields[2])
    Write-Host ("Driver version : {0}" -f $fields[3])
}

$cudaMatch = [regex]::Match($headerText, 'CUDA Version:\s*([0-9]+\.[0-9]+)')
if (-not $cudaMatch.Success) {
    $cudaMatch = [regex]::Match($headerText, 'CUDA UMD Version:\s*([0-9]+\.[0-9]+)')
}
if ($cudaMatch.Success) {
    Write-Host ("Driver CUDA    : {0}   <-- write this down for T2 (pick a llama.cpp CUDA build <= this)" -f $cudaMatch.Groups[1].Value) -ForegroundColor Yellow
} else {
    Write-Host "WARN: could not find a CUDA version in the nvidia-smi header." -ForegroundColor Yellow
}

# ---- 2. Python and disk --------------------------------------------------
Write-Section "2. Python and disk"

$py = Get-Command python -ErrorAction SilentlyContinue
if (-not $py) {
    Fail "python not found on PATH. Activate the project venv (.\.venv\Scripts\Activate.ps1) and re-run."
}
Write-Host ("Python         : {0}" -f (& python --version 2>&1))

$drive = Get-PSDrive -Name $DriveLetter -ErrorAction Stop
$freeGB = [math]::Round($drive.Free / 1GB, 2)
$totalGB = [math]::Round(($drive.Used + $drive.Free) / 1GB, 2)
Write-Host ("Disk {0}:         : {1} GB free of {2} GB" -f $DriveLetter, $freeGB, $totalGB)

if ($freeGB -lt $MinFreeDiskGB) {
    Fail ("Only {0} GB free on {1}:, need at least {2} GB (model files are ~3 GB; llama.cpp and the cudart DLLs add more). Free space and re-run." -f $freeGB, $DriveLetter, $MinFreeDiskGB)
}
Write-Host ("OK: free disk space is at least {0} GB." -f $MinFreeDiskGB) -ForegroundColor Green

# ---- 3. GPU processes ----------------------------------------------------
Write-Section "3. Processes using the GPU"
Write-Host "(Close browsers and games before benchmarking; they consume VRAM.)"
& nvidia-smi --query-compute-apps=pid,process_name,used_memory --format=csv
Write-Host "(Processes shown as [Insufficient Permissions] need an elevated shell to be named.)"
Write-Host ""
Write-Host "Environment check complete." -ForegroundColor Green
exit 0
