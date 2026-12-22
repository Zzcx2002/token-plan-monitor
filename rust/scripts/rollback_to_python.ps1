[CmdletBinding()]
param(
    [string]$InstallRoot = "E:\token-plan-monitor\dist",
    [string]$DataDir = "",
    [switch]$NoLaunch
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$sw = [Diagnostics.Stopwatch]::StartNew()

$activeDir = Join-Path $InstallRoot "TokenPlanMonitor"
$activeExe = Join-Path $activeDir "TokenPlanMonitor.exe"
$pyBackupDir = Join-Path $InstallRoot "TokenPlanMonitor-py-0.4.0"
$rsParkedDir = Join-Path $InstallRoot "TokenPlanMonitor-rs"

if (-not (Test-Path -LiteralPath $pyBackupDir -PathType Container)) {
    throw "Python 0.4.0 backup directory not found: $pyBackupDir"
}

function Stop-ProcessAtExactPathBounded([string]$ExePath, [int]$GraceMs = 1500) {
    $target = [System.IO.Path]::GetFullPath($ExePath)
    foreach ($p in (Get-Process -Name "TokenPlanMonitor" -ErrorAction SilentlyContinue)) {
        $matchesTarget = $false
        try {
            if ($p.Path -and ([System.IO.Path]::GetFullPath($p.Path) -ieq $target)) {
                $matchesTarget = $true
            }
        }
        catch {
            continue
        }
        if (-not $matchesTarget) {
            continue
        }
        try {
            if ($p.MainWindowHandle -ne [IntPtr]::Zero) {
                $null = $p.CloseMainWindow()
                $null = $p.WaitForExit($GraceMs)
            }
            else {
                $null = $p.WaitForExit(200)
            }
            if (-not $p.HasExited) {
                Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
                $null = $p.WaitForExit(1000)
            }
        }
        catch {
            # Process already exited.
        }
    }
}

# 1. Gracefully stop Rust exe at exact path (<= 1.5s bounded wait).
Stop-ProcessAtExactPathBounded -ExePath $activeExe -GraceMs 1500

# 2. Preserve portable data/ directory if present inside activeDir (O(1) same-volume rename).
$activeData = Join-Path $activeDir "data"
$pyData = Join-Path $pyBackupDir "data"
if ((Test-Path -LiteralPath $activeData -PathType Container) -and (-not (Test-Path -LiteralPath $pyData -PathType Container))) {
    Move-Item -LiteralPath $activeData -Destination $pyData
}

# 3. Atomically park active dir at TokenPlanMonitor-rs and restore TokenPlanMonitor-py-0.4.0.
if (Test-Path -LiteralPath $rsParkedDir) {
    $staleParked = Join-Path $InstallRoot ("TokenPlanMonitor-rs-prev-" + [DateTime]::Now.ToString("yyyyMMdd-HHmmss-fff"))
    Move-Item -LiteralPath $rsParkedDir -Destination $staleParked
}
if (Test-Path -LiteralPath $activeDir -PathType Container) {
    Move-Item -LiteralPath $activeDir -Destination $rsParkedDir
}
Move-Item -LiteralPath $pyBackupDir -Destination $activeDir

# 4. Relaunch restored Python executable (unless -NoLaunch) and confirm alive.
$launchedPid = $null
if (-not $NoLaunch) {
    if (-not (Test-Path -LiteralPath $activeExe -PathType Leaf)) {
        throw "Restored Python executable missing: $activeExe"
    }
    $prevDataEnv = $env:TOKEN_PLAN_MONITOR_DATA_DIR
    try {
        if ($DataDir) {
            $env:TOKEN_PLAN_MONITOR_DATA_DIR = $DataDir
        }
        $proc = Start-Process -FilePath $activeExe -WorkingDirectory $activeDir -PassThru
        Start-Sleep -Milliseconds 300
        $proc.Refresh()
        if ($proc.HasExited) {
            throw "Restored Python process exited immediately (code $($proc.ExitCode))"
        }
        $launchedPid = $proc.Id
    }
    finally {
        if ($DataDir) {
            if ($null -eq $prevDataEnv) {
                Remove-Item Env:TOKEN_PLAN_MONITOR_DATA_DIR -ErrorAction SilentlyContinue
            }
            else {
                $env:TOKEN_PLAN_MONITOR_DATA_DIR = $prevDataEnv
            }
        }
    }
}

$sw.Stop()
$elapsedMs = [int64][math]::Round($sw.Elapsed.TotalMilliseconds)
$under5s = $elapsedMs -lt 5000

[ordered]@{
    ok             = $true
    elapsed_ms     = $elapsedMs
    under_5s       = $under5s
    active_runtime = "python-0.4.0"
    active_exe     = $activeExe
    parked_rust    = $rsParkedDir
    launched_pid   = $launchedPid
} | ConvertTo-Json -Depth 4
