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

function Get-RelativeSubPath([string]$Child, [string]$Parent) {
    if (-not $Child) {
        return $null
    }
    $c = [System.IO.Path]::GetFullPath($Child).TrimEnd('\')
    $p = [System.IO.Path]::GetFullPath($Parent).TrimEnd('\') + '\'
    if ($c.StartsWith($p, [System.StringComparison]::OrdinalIgnoreCase)) {
        return $c.Substring($p.Length)
    }
    return $null
}

$rbStamp = [DateTime]::Now.ToString("yyyyMMdd-HHmmss-fff")

# 1. Gracefully stop Rust exe at exact path (<= 1.5s bounded wait).
Stop-ProcessAtExactPathBounded -ExePath $activeExe -GraceMs 1500

# 2. Preserve portable data directory inside activeDir (O(1) same-volume rename).
#    If stale data already exists inside TokenPlanMonitor-py-0.4.0, park it safely first so
#    live portable data is NEVER stranded or lost.
$portableRel = Get-RelativeSubPath -Child $DataDir -Parent $activeDir
if (-not $portableRel) {
    $portableRel = "data"
}
$activeData = Join-Path $activeDir $portableRel
$pyData = Join-Path $pyBackupDir $portableRel
$parkedStalePyData = $null
$movedPortableData = $false
if (Test-Path -LiteralPath $activeData -PathType Container) {
    if (Test-Path -LiteralPath $pyData -PathType Container) {
        $pyDataParent = Split-Path -Parent $pyData
        $pyDataLeaf = Split-Path -Leaf $pyData
        $parkedStalePyData = Join-Path $pyDataParent ("$pyDataLeaf-stale-$rbStamp")
        Move-Item -LiteralPath $pyData -Destination $parkedStalePyData
    }
    $pyDataParent = Split-Path -Parent $pyData
    if (-not (Test-Path -LiteralPath $pyDataParent -PathType Container)) {
        New-Item -ItemType Directory -Path $pyDataParent -Force | Out-Null
    }
    Move-Item -LiteralPath $activeData -Destination $pyData
    $movedPortableData = $true
}

# 3. Atomically park active dir at TokenPlanMonitor-rs and restore TokenPlanMonitor-py-0.4.0.
if (Test-Path -LiteralPath $rsParkedDir) {
    $staleParked = Join-Path $InstallRoot ("TokenPlanMonitor-rs-prev-" + $rbStamp)
    Move-Item -LiteralPath $rsParkedDir -Destination $staleParked
}
$parkedActiveToRs = $false
try {
    if (Test-Path -LiteralPath $activeDir -PathType Container) {
        Move-Item -LiteralPath $activeDir -Destination $rsParkedDir
        $parkedActiveToRs = $true
    }
    Move-Item -LiteralPath $pyBackupDir -Destination $activeDir
}
catch {
    if ($parkedActiveToRs -and (Test-Path -LiteralPath $rsParkedDir) -and (-not (Test-Path -LiteralPath $activeDir))) {
        Move-Item -LiteralPath $rsParkedDir -Destination $activeDir
    }
    if ($movedPortableData -and (Test-Path -LiteralPath $pyData) -and (-not (Test-Path -LiteralPath $activeData))) {
        Move-Item -LiteralPath $pyData -Destination $activeData
    }
    if ($parkedStalePyData -and (Test-Path -LiteralPath $parkedStalePyData) -and (-not (Test-Path -LiteralPath $pyData))) {
        Move-Item -LiteralPath $parkedStalePyData -Destination $pyData
    }
    throw
}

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
