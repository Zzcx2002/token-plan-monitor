[CmdletBinding()]
param(
    [string]$InstallRoot = "E:\token-plan-monitor\dist",
    [string]$DataDir = "",
    [string]$QuitHelperExe = "",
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

function Test-SupportsQuitRunning([string]$ExePath) {
    if (-not $ExePath -or -not (Test-Path -LiteralPath $ExePath -PathType Leaf)) {
        return $false
    }
    try {
        $verText = [string](Get-Item -LiteralPath $ExePath -ErrorAction Stop).VersionInfo.FileVersion
        if (-not $verText -or -not ($verText -match '^\s*(\d+\.\d+(?:\.\d+){0,2})\b')) {
            return $false
        }
        $parsed = $null
        if (-not [System.Version]::TryParse($Matches[1], [ref]$parsed)) {
            return $false
        }
        $norm = [System.Version]::new(
            $parsed.Major,
            $parsed.Minor,
            [Math]::Max(0, $parsed.Build),
            [Math]::Max(0, $parsed.Revision)
        )
        return ($norm -ge [System.Version]::new(0, 4, 0, 0))
    }
    catch {
        return $false
    }
}

function Invoke-QuitRunningHelper(
    [string]$HelperExe,
    [string]$EnvDataDir = "",
    [int]$TimeoutMs = 1000,
    [bool]$AllowWithoutVersionCheck = $false
) {
    if ($TimeoutMs -le 0 -or -not $HelperExe -or -not (Test-Path -LiteralPath $HelperExe -PathType Leaf)) {
        return $false
    }
    if (-not $AllowWithoutVersionCheck -and -not (Test-SupportsQuitRunning $HelperExe)) {
        return $false
    }
    $prev = $env:TOKEN_PLAN_MONITOR_DATA_DIR
    try {
        if ($EnvDataDir) {
            $env:TOKEN_PLAN_MONITOR_DATA_DIR = $EnvDataDir
        }
        $psi = [Diagnostics.ProcessStartInfo]::new($HelperExe)
        $psi.Arguments = "--quit-running"
        $psi.UseShellExecute = $false
        $psi.CreateNoWindow = $true
        $proc = [Diagnostics.Process]::Start($psi)
        if ($null -ne $proc) {
            if (-not $proc.WaitForExit($TimeoutMs)) {
                try {
                    $proc.Kill()
                }
                catch {
                    # Helper already exited.
                }
            }
        }
        return $true
    }
    catch {
        # Best-effort graceful signal; caller falls back to CloseMainWindow / Stop-Process.
        return $false
    }
    finally {
        if ($null -eq $prev) {
            Remove-Item Env:TOKEN_PLAN_MONITOR_DATA_DIR -ErrorAction SilentlyContinue
        }
        else {
            $env:TOKEN_PLAN_MONITOR_DATA_DIR = $prev
        }
    }
}

function Stop-ProcessAtExactPathBounded(
    [string]$ExePath,
    [string]$EnvDataDir = "",
    [string]$QuitHelperExe = "",
    [int]$GraceMs = 2800
) {
    $target = [System.IO.Path]::GetFullPath($ExePath)
    $matches = @()
    foreach ($p in (Get-Process -Name "TokenPlanMonitor" -ErrorAction SilentlyContinue)) {
        try {
            if ($p.Path -and ([System.IO.Path]::GetFullPath($p.Path) -ieq $target)) {
                $matches += $p
            }
        }
        catch {
            continue
        }
    }
    if ($matches.Count -eq 0) {
        return
    }
    # Single shared deadline across helper signaling and exit polling (no stacked waits).
    $deadline = [DateTime]::UtcNow.AddMilliseconds($GraceMs)
    $helperBudgetMs = [int][Math]::Max(0, [Math]::Min(1000, ($deadline - [DateTime]::UtcNow).TotalMilliseconds))
    # 1. Signal Rust Quit Event gracefully only via explicit QuitHelperExe or >= 0.4.0.0 binary.
    if ($QuitHelperExe) {
        $null = Invoke-QuitRunningHelper -HelperExe $QuitHelperExe -EnvDataDir $EnvDataDir -TimeoutMs $helperBudgetMs -AllowWithoutVersionCheck $true
    }
    else {
        $null = Invoke-QuitRunningHelper -HelperExe $ExePath -EnvDataDir $EnvDataDir -TimeoutMs $helperBudgetMs
    }
    # 2. Also ask any visible window to close cleanly.
    foreach ($p in $matches) {
        try {
            if (-not $p.HasExited -and $p.MainWindowHandle -ne [IntPtr]::Zero) {
                $null = $p.CloseMainWindow()
            }
        }
        catch {
            # Already exited.
        }
    }
    # 3. Wait until shared deadline (<= GraceMs total) before falling back to Force kill.
    while ([DateTime]::UtcNow -lt $deadline) {
        $alive = $false
        foreach ($p in $matches) {
            try {
                $p.Refresh()
                if (-not $p.HasExited) {
                    $alive = $true
                    break
                }
            }
            catch {
                # Exited.
            }
        }
        if (-not $alive) {
            return
        }
        Start-Sleep -Milliseconds 50
    }
    foreach ($p in $matches) {
        try {
            $p.Refresh()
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

function Start-DetachedProcess([string]$ExePath, [string]$WorkDir, [string]$EnvDataDir = "") {
    # Prefer detached WMI Win32_Process.Create so the child survives parent Job Object close.
    try {
        $startup = ([wmiclass]"\\.\root\cimv2:Win32_ProcessStartup").CreateInstance()
        $startup.ShowWindow = 1
        $envList = [System.Collections.Generic.List[string]]::new()
        $dict = [System.Environment]::GetEnvironmentVariables("Process")
        foreach ($k in $dict.Keys) {
            if ([string]::IsNullOrEmpty([string]$k)) {
                continue
            }
            if ($k -ieq "TOKEN_PLAN_MONITOR_DATA_DIR") {
                continue
            }
            $envList.Add("$k=$($dict[$k])")
        }
        if ($EnvDataDir) {
            $envList.Add("TOKEN_PLAN_MONITOR_DATA_DIR=$EnvDataDir")
        }
        $startup.EnvironmentVariables = $envList.ToArray()
        $cmdLine = '"' + $ExePath + '"'
        $wmiProc = [wmiclass]"\\.\root\cimv2:Win32_Process"
        $res = $wmiProc.Create($cmdLine, $WorkDir, $startup)
        if ($null -ne $res -and [uint32]$res.ReturnValue -eq 0 -and [int]$res.ProcessId -gt 0) {
            $wmiPid = [int]$res.ProcessId
            # Launch is committed once WMI returns 0 + valid PID; never fall back and double-launch.
            $proc = Get-Process -Id $wmiPid -ErrorAction SilentlyContinue
            return [pscustomobject]@{
                Process      = $proc
                ProcessId    = $wmiPid
                LaunchMethod = "wmi"
            }
        }
        Write-Warning "WMI Win32_Process.Create returned $($res.ReturnValue); falling back to Start-Process"
    }
    catch {
        Write-Warning "WMI Win32_Process.Create failed ($($_.Exception.Message)); falling back to Start-Process"
    }

    $prev = $env:TOKEN_PLAN_MONITOR_DATA_DIR
    try {
        if ($EnvDataDir) {
            $env:TOKEN_PLAN_MONITOR_DATA_DIR = $EnvDataDir
        }
        $proc = Start-Process -FilePath $ExePath -WorkingDirectory $WorkDir -PassThru
        return [pscustomobject]@{
            Process      = $proc
            ProcessId    = $proc.Id
            LaunchMethod = "start-process"
        }
    }
    finally {
        if ($null -eq $prev) {
            Remove-Item Env:TOKEN_PLAN_MONITOR_DATA_DIR -ErrorAction SilentlyContinue
        }
        else {
            $env:TOKEN_PLAN_MONITOR_DATA_DIR = $prev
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

# 1. Gracefully stop Rust exe via --quit-running (single shared <= 2.8s deadline before Force fallback).
$quitDataDir = $DataDir
if (-not $quitDataDir) {
    if ($env:TOKEN_PLAN_MONITOR_DATA_DIR) {
        $quitDataDir = $env:TOKEN_PLAN_MONITOR_DATA_DIR
    }
    else {
        $portableCand = Join-Path $activeDir "data"
        if (Test-Path -LiteralPath $portableCand -PathType Container) {
            $quitDataDir = $portableCand
        }
    }
}
Stop-ProcessAtExactPathBounded -ExePath $activeExe -EnvDataDir $quitDataDir -QuitHelperExe $QuitHelperExe -GraceMs 2800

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
$launchMethod = $null
if (-not $NoLaunch) {
    if (-not (Test-Path -LiteralPath $activeExe -PathType Leaf)) {
        throw "Restored Python executable missing: $activeExe"
    }
    $launch = Start-DetachedProcess -ExePath $activeExe -WorkDir $activeDir -EnvDataDir $DataDir
    $proc = $launch.Process
    $launchMethod = $launch.LaunchMethod
    if ($null -eq $proc) {
        throw "Restored Python process (PID $($launch.ProcessId)) exited immediately after $launchMethod launch"
    }
    Start-Sleep -Milliseconds 300
    $proc.Refresh()
    if ($proc.HasExited) {
        throw "Restored Python process exited immediately (code $($proc.ExitCode))"
    }
    $launchedPid = $launch.ProcessId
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
    launch_method  = $launchMethod
} | ConvertTo-Json -Depth 4
