<#
.SYNOPSIS
    Runs the T7 configuration matrix: restarts llama-server for each row and benchmarks it.

.DESCRIPTION
    For each row it:
      1. stops any running llama-server,
      2. starts scripts\start_server.ps1 with that row's model, context and KV cache settings,
      3. waits for GET /health to return ok (or for the server to exit, which counts as a failed row),
      4. runs spikes\phase0\s6_benchmark.py --label <row label>,
      5. stops the server again.
    A row whose server does not start (for example, a context that does not fit in VRAM) is saved
    as a failed result in results\bench_<label>.json so the report can record it.

    Run from the repo root:  .\spikes\phase0\run_bench_matrix.ps1
#>

[CmdletBinding()]
param(
    [int]$HealthTimeoutSeconds = 240,
    [string[]]$Only = @()
)

$ErrorActionPreference = 'Continue'
$RepoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
Set-Location $RepoRoot
$Port = 8080
$ResultsDir = Join-Path $RepoRoot "spikes\phase0\results"
$Python = Join-Path $RepoRoot ".venv\Scripts\python.exe"

$Q8 = ".local\models\MiniCPM5-2B-Q8_0.gguf"
$Q4 = ".local\models\MiniCPM5-2B-Q4_K_M.gguf"

# Each row: label, model, context size, KV cache type.
$Rows = @(
    @{ Label = "B1_Q8_ctx8k_f16";     Model = $Q8; Ctx = 8192;  Kv = "f16"  },
    @{ Label = "B2_Q8_ctx16k_f16";    Model = $Q8; Ctx = 16384; Kv = "f16"  },
    @{ Label = "B3_Q8_ctx32k_q8";     Model = $Q8; Ctx = 32768; Kv = "q8_0" },
    @{ Label = "B4_Q8_ctx32k_f16";    Model = $Q8; Ctx = 32768; Kv = "f16"  },
    @{ Label = "B5_Q4KM_ctx16k_f16";  Model = $Q4; Ctx = 16384; Kv = "f16"  }
)

function Test-PortListening {
    return [bool](Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue)
}

function Stop-Server {
    Get-Process -Name llama-server -ErrorAction SilentlyContinue | ForEach-Object {
        Stop-Process -Id $_.Id -Force -ErrorAction SilentlyContinue
    }
    # Wait until the port is really free, so the next row cannot reach an old server.
    $deadline = (Get-Date).AddSeconds(30)
    while ((Test-PortListening) -and ((Get-Date) -lt $deadline)) { Start-Sleep -Seconds 1 }
    if (Test-PortListening) { Write-Host "WARNING: port $Port is still in use after stopping" -ForegroundColor Yellow }
}

# $Wrapper is the PowerShell process that runs start_server.ps1. It stays alive for as long as
# llama-server runs, so its exit (not a missing llama-server process) is the reliable signal that
# the server has gone. Checking for llama-server itself raced with the process starting up.
function Wait-ForHealth {
    param($Wrapper, [int]$TimeoutSeconds)
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        if ($Wrapper.HasExited) { return "exited" }
        try {
            $health = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/health" -TimeoutSec 3
            if ($health.status -eq "ok") { return "ok" }
        } catch {
            # not listening yet
        }
        Start-Sleep -Seconds 2
    }
    return "timeout"
}

function Get-RowLog {
    param([datetime]$Since)
    $logDir = Join-Path $RepoRoot ".local\logs"
    Get-ChildItem -Path $logDir -Filter "*.log" -ErrorAction SilentlyContinue |
        Where-Object { $_.CreationTime -ge $Since.AddSeconds(-2) } |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
}

function Save-FailedRow {
    param([string]$Label, [string]$Reason, [int]$Ctx, [string]$Kv, [string]$Model)
    New-Item -ItemType Directory -Force -Path $ResultsDir | Out-Null
    $payload = [ordered]@{
        name          = "bench_$Label"
        saved_at_utc  = (Get-Date).ToUniversalTime().ToString("o")
        base_url      = "http://127.0.0.1:$Port"
        data          = [ordered]@{
            label      = $Label
            status     = "server_failed_to_start"
            reason     = $Reason
            model      = $Model
            n_ctx      = $Ctx
            kv_cache   = $Kv
        }
    }
    $payload | ConvertTo-Json -Depth 6 | Set-Content -Path (Join-Path $ResultsDir "bench_$Label.json") -Encoding utf8
}

Stop-Server
foreach ($row in $Rows) {
    if ($Only.Count -gt 0 -and -not ($Only -contains $row.Label)) { continue }
    Write-Host ""
    Write-Host ("=" * 70)
    Write-Host ("Row {0}: model={1} ctx={2} kv={3}" -f $row.Label, $row.Model, $row.Ctx, $row.Kv) -ForegroundColor Cyan
    Write-Host ("=" * 70)

    $rowStart = Get-Date
    $wrapper = Start-Process -FilePath "powershell.exe" -PassThru -WindowStyle Hidden -ArgumentList @(
        "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", (Join-Path $RepoRoot "scripts\start_server.ps1"),
        "-ModelPath", $row.Model, "-CtxSize", $row.Ctx, "-KvCacheType", $row.Kv
    )
    $state = Wait-ForHealth -Wrapper $wrapper -TimeoutSeconds $HealthTimeoutSeconds
    if ($state -eq "ok") {
        $log = Get-RowLog -Since $rowStart
        $benchArgs = @(
            (Join-Path $RepoRoot "spikes\phase0\s6_benchmark.py"),
            "--label", $row.Label,
            "--expect-ctx", $row.Ctx,
            "--note", ("model={0} ctx={1} kv={2}" -f $row.Model, $row.Ctx, $row.Kv)
        )
        if ($log) { $benchArgs += @("--log", $log.FullName) }
        & $Python @benchArgs
        if ($LASTEXITCODE -ne 0) { Write-Host "benchmark failed for $($row.Label)" -ForegroundColor Red }
    } else {
        Write-Host "Server did not become healthy ($state) for $($row.Label)." -ForegroundColor Yellow
        Save-FailedRow -Label $row.Label -Reason $state -Ctx $row.Ctx -Kv $row.Kv -Model $row.Model
    }
    Stop-Server
    if (-not $wrapper.HasExited) { Stop-Process -Id $wrapper.Id -Force -ErrorAction SilentlyContinue }
}
Write-Host ""
Write-Host "Benchmark matrix finished." -ForegroundColor Green
