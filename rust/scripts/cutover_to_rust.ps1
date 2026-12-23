[CmdletBinding()]
param(
    [string]$InstallRoot = "E:\token-plan-monitor\dist",
    [string]$DataDir = "",
    [string]$StagedExe = "",
    [switch]$DryRun,
    [switch]$NoLaunch,
    [switch]$SkipVault
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$rustDir = Split-Path -Parent $scriptDir
$rollbackScript = Join-Path $scriptDir "rollback_to_python.ps1"

if (-not $StagedExe) {
    $StagedExe = Join-Path $rustDir "target\staged\TokenPlanMonitor.exe"
}

$activeDir = Join-Path $InstallRoot "TokenPlanMonitor"
$activeExe = Join-Path $activeDir "TokenPlanMonitor.exe"
$pyBackupDir = Join-Path $InstallRoot "TokenPlanMonitor-py-0.4.0"
$rsStageDir = Join-Path $InstallRoot "TokenPlanMonitor-rs"

if (-not $DataDir) {
    $portableData = Join-Path $activeDir "data"
    if (Test-Path -LiteralPath $portableData -PathType Container) {
        $DataDir = $portableData
    }
    else {
        $DataDir = Join-Path $env:LOCALAPPDATA "TokenPlanMonitor"
    }
}

$maxBytes = 6 * 1024 * 1024

function Get-ProcessesAtExactPath([string]$ExePath) {
    $target = [System.IO.Path]::GetFullPath($ExePath)
    $hits = @()
    foreach ($p in (Get-Process -Name "TokenPlanMonitor" -ErrorAction SilentlyContinue)) {
        try {
            if ($p.Path -and ([System.IO.Path]::GetFullPath($p.Path) -ieq $target)) {
                $hits += $p
            }
        }
        catch {
            # Ignore exited or inaccessible processes.
        }
    }
    return $hits
}

function Invoke-QuitRunningHelper([string]$HelperExe, [string]$EnvDataDir = "", [int]$TimeoutMs = 1000) {
    if (-not $HelperExe -or -not (Test-Path -LiteralPath $HelperExe -PathType Leaf)) {
        return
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
    }
    catch {
        # Best-effort graceful signal; caller falls back to CloseMainWindow / Stop-Process.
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

function Stop-ProcessAtExactPath([string]$ExePath, [string]$EnvDataDir = "", [string]$QuitHelperExe = "", [int]$GraceMs = 2800) {
    $targets = @(Get-ProcessesAtExactPath $ExePath)
    if ($targets.Count -eq 0) {
        return
    }
    # Single shared deadline across helper signaling and exit polling (no stacked waits).
    $deadline = [DateTime]::UtcNow.AddMilliseconds($GraceMs)
    # 1. Signal Rust Quit Event gracefully first (handles tray-hidden MainWindowHandle == 0).
    if ($QuitHelperExe) {
        $helperBudgetMs = [int][Math]::Max(0, [Math]::Min(1000, ($deadline - [DateTime]::UtcNow).TotalMilliseconds))
        if ($helperBudgetMs -gt 0) {
            Invoke-QuitRunningHelper -HelperExe $QuitHelperExe -EnvDataDir $EnvDataDir -TimeoutMs $helperBudgetMs
        }
    }
    # 2. Also ask any visible window to close cleanly (covers Python v0.4.0).
    foreach ($p in $targets) {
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
        foreach ($p in $targets) {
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
    foreach ($p in $targets) {
        try {
            $p.Refresh()
            if (-not $p.HasExited) {
                Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
                $null = $p.WaitForExit(1000)
            }
        }
        catch {
            # Already exited.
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

function Get-Win32Probe([int]$ProcessId) {
    if (-not ("TpmWin32Probe" -as [type])) {
        Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;
public static class TpmWin32Probe {
    [DllImport("user32.dll")]
    public static extern uint GetGuiResources(IntPtr hProcess, uint uiFlags);

    [DllImport("ntdll.dll")]
    private static extern int NtQuerySystemInformation(uint cls, IntPtr buf, uint len, out uint retLen);

    [StructLayout(LayoutKind.Sequential)]
    private struct UnicodeString {
        public ushort Length;
        public ushort MaxLength;
        public IntPtr Buffer;
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct SpiPrefix {
        public uint NextEntryOffset;
        public uint NumberOfThreads;
        public long WorkingSetPrivateSize;
        public uint HardFaultCount;
        public uint NumberOfThreadsHighWatermark;
        public ulong CycleTime;
        public long CreateTime;
        public long UserTime;
        public long KernelTime;
        public UnicodeString ImageName;
        public int BasePriority;
        public IntPtr UniqueProcessId;
    }

    public static long GetPrivateWorkingSetBytes(int pid) {
        uint size = 512 * 1024;
        for (int attempt = 0; attempt < 6; attempt++) {
            IntPtr buf = Marshal.AllocHGlobal((int)size);
            try {
                uint retLen;
                int status = NtQuerySystemInformation(5, buf, size, out retLen);
                if (status == unchecked((int)0xC0000004)) {
                    size = Math.Max(size * 2, retLen + 65536);
                    continue;
                }
                if (status != 0) return -1;
                long offset = 0;
                while (true) {
                    IntPtr ptr = new IntPtr(buf.ToInt64() + offset);
                    SpiPrefix entry = (SpiPrefix)Marshal.PtrToStructure(ptr, typeof(SpiPrefix));
                    if (entry.UniqueProcessId.ToInt64() == pid) {
                        return entry.WorkingSetPrivateSize;
                    }
                    if (entry.NextEntryOffset == 0) break;
                    offset += entry.NextEntryOffset;
                }
                return -1;
            }
            finally {
                Marshal.FreeHGlobal(buf);
            }
        }
        return -1;
    }
}
"@
    }
    $p = Get-Process -Id $ProcessId -ErrorAction Stop
    $gdi = [int][TpmWin32Probe]::GetGuiResources($p.Handle, 0)
    $privBytes = [int64][TpmWin32Probe]::GetPrivateWorkingSetBytes($ProcessId)
    if ($privBytes -lt 0) {
        $privBytes = [int64]$p.WorkingSet64
    }
    return [pscustomobject]@{
        PrivateWsMb = [math]::Round($privBytes / 1MB, 3)
        TotalWsMb   = [math]::Round($p.WorkingSet64 / 1MB, 3)
        GdiObjects  = $gdi
    }
}

function Copy-DirectoryExcludingBackups([string]$Source, [string]$Dest) {
    New-Item -ItemType Directory -Path $Dest -Force | Out-Null
    foreach ($item in (Get-ChildItem -LiteralPath $Source -Force)) {
        if ($item.PSIsContainer -and $item.Name -like ".pre-rust-backup-*") {
            continue
        }
        $target = Join-Path $Dest $item.Name
        if ($item.PSIsContainer) {
            Copy-DirectoryExcludingBackups -Source $item.FullName -Dest $target
        }
        else {
            Copy-Item -LiteralPath $item.FullName -Destination $target -Force
        }
    }
}

function Get-RelativeSubPath([string]$Child, [string]$Parent) {
    $c = [System.IO.Path]::GetFullPath($Child).TrimEnd('\')
    $p = [System.IO.Path]::GetFullPath($Parent).TrimEnd('\') + '\'
    if ($c.StartsWith($p, [System.StringComparison]::OrdinalIgnoreCase)) {
        return $c.Substring($p.Length)
    }
    return $null
}

function Test-StageContainsPortableData([string]$StageDir, [string]$PortableRel) {
    if (-not (Test-Path -LiteralPath $StageDir -PathType Container)) {
        return $null
    }
    $checks = @((Join-Path $StageDir "data"))
    if ($PortableRel) {
        $relPath = Join-Path $StageDir $PortableRel
        if ($checks -notcontains $relPath) {
            $checks += $relPath
        }
    }
    foreach ($cand in $checks) {
        if (Test-Path -LiteralPath $cand -PathType Container) {
            return $cand
        }
    }
    $backups = @(Get-ChildItem -LiteralPath $StageDir -Directory -Filter ".pre-rust-backup-*" -Recurse -ErrorAction SilentlyContinue)
    if ($backups.Count -gt 0) {
        return $backups[0].FullName
    }
    $ledgers = @(Get-ChildItem -LiteralPath $StageDir -File -Filter "ledger.sqlite3" -Recurse -ErrorAction SilentlyContinue)
    if ($ledgers.Count -gt 0) {
        return $ledgers[0].FullName
    }
    return $null
}

# Step 1: Pre-flight validate staged exe.
if (-not (Test-Path -LiteralPath $StagedExe -PathType Leaf)) {
    throw "Staged executable not found: $StagedExe"
}
$stagedInfo = Get-Item -LiteralPath $StagedExe
if ($stagedInfo.Length -gt $maxBytes) {
    throw "Staged executable exceeds 6.0 MB limit: $($stagedInfo.Length) bytes"
}

function Invoke-GuiCli {
    param(
        [string]$ExePath,
        [string[]]$ArgList,
        [string]$StdinText = $null
    )
    $psi = [Diagnostics.ProcessStartInfo]::new($ExePath)
    $psi.Arguments = ($ArgList | ForEach-Object { if ($_ -match '\s') { '"' + $_ + '"' } else { $_ } }) -join ' '
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardInput = ($null -ne $StdinText)
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $proc = [Diagnostics.Process]::Start($psi)
    if ($null -ne $StdinText) {
        $proc.StandardInput.Write($StdinText)
        $proc.StandardInput.Close()
    }
    $outTask = $proc.StandardOutput.ReadToEndAsync()
    $errTask = $proc.StandardError.ReadToEndAsync()
    $proc.WaitForExit()
    $stdout = $outTask.GetAwaiter().GetResult()
    $stderr = $errTask.GetAwaiter().GetResult()
    return [pscustomobject]@{
        ExitCode = $proc.ExitCode
        StdOut   = $stdout
        StdErr   = $stderr
    }
}

$prevDataEnv = $env:TOKEN_PLAN_MONITOR_DATA_DIR
$preflightDir = Join-Path $env:TEMP ("tpm-cutover-preflight-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $preflightDir -Force | Out-Null
try {
    $env:TOKEN_PLAN_MONITOR_DATA_DIR = $preflightDir
    $scArgs = @("--self-check")
    if ($SkipVault) {
        $scArgs += "--skip-vault"
    }
    $scRes = Invoke-GuiCli -ExePath $StagedExe -ArgList $scArgs
    if ($scRes.ExitCode -ne 0) {
        throw "Pre-flight --self-check failed (exit $($scRes.ExitCode)): $($scRes.StdOut) $($scRes.StdErr)"
    }
    $hookRes = Invoke-GuiCli -ExePath $StagedExe -ArgList @("agent-hook", "--agent", "antigravity") -StdinText "{}"
    if ($hookRes.ExitCode -ne 0 -or $hookRes.StdOut.Trim() -ne "{}") {
        throw "Pre-flight agent-hook failed (exit $($hookRes.ExitCode)): '$($hookRes.StdOut)'"
    }
}
finally {
    if ($null -eq $prevDataEnv) {
        Remove-Item Env:TOKEN_PLAN_MONITOR_DATA_DIR -ErrorAction SilentlyContinue
    }
    else {
        $env:TOKEN_PLAN_MONITOR_DATA_DIR = $prevDataEnv
    }
    Remove-Item -LiteralPath $preflightDir -Recurse -Force -ErrorAction SilentlyContinue
}

if ($DryRun) {
    [ordered]@{
        ok           = $true
        dry_run      = $true
        install_root = $InstallRoot
        active_exe   = $activeExe
        py_backup    = $pyBackupDir
        rs_stage     = $rsStageDir
        data_dir     = $DataDir
        staged_exe   = (Resolve-Path -LiteralPath $StagedExe).Path
        staged_bytes = [int64]$stagedInfo.Length
    } | ConvertTo-Json -Depth 4
    return
}

if (-not (Test-Path -LiteralPath $activeDir -PathType Container)) {
    throw "Active install directory not found: $activeDir"
}

$portableRel = Get-RelativeSubPath -Child $DataDir -Parent $activeDir
$isPortableData = [bool]$portableRel
$stamp = [DateTime]::Now.ToString("yyyyMMdd-HHmmss-fff")
$backupDir = Join-Path $DataDir ".pre-rust-backup-$stamp"

function Restore-OriginalExeIfWasRunning([bool]$WasRunning, [bool]$SkipLaunch, [string]$ExePath, [string]$WorkDir, [string]$EnvDataDir) {
    if ($SkipLaunch -or (-not $WasRunning) -or (-not (Test-Path -LiteralPath $ExePath -PathType Leaf))) {
        return
    }
    try {
        $null = Start-DetachedProcess -ExePath $ExePath -WorkDir $WorkDir -EnvDataDir $EnvDataDir
    }
    catch {
        Write-Warning "Failed to relaunch original executable after cutover abort: $($_.Exception.Message)"
    }
}

# Step 2: Record whether active exe was running, then stop it FIRST so .jsonl files are quiescent.
$wasRunning = (@(Get-ProcessesAtExactPath $activeExe).Count -gt 0)
if ($wasRunning) {
    Stop-ProcessAtExactPath -ExePath $activeExe -EnvDataDir $DataDir -QuitHelperExe $StagedExe -GraceMs 2800
    $stopWaitUntil = [DateTime]::UtcNow.AddMilliseconds(500)
    while (([DateTime]::UtcNow -lt $stopWaitUntil) -and (@(Get-ProcessesAtExactPath $activeExe).Count -gt 0)) {
        Start-Sleep -Milliseconds 50
    }
}

# Steps 3-5: Backup snapshot, --migrate-only, stage guard, portable data move, and atomic swap.
# On any pre-cutover failure, recover directories and relaunch original exe ONLY if it was running.
$migJson = $null
$prevDataEnv = $env:TOKEN_PLAN_MONITOR_DATA_DIR
$movedPortableData = $false
$srcData = $null
$dstData = $null
$parkedOldDir = $null
try {
    New-Item -ItemType Directory -Path $DataDir -Force | Out-Null
    Copy-DirectoryExcludingBackups -Source $DataDir -Dest $backupDir

    $env:TOKEN_PLAN_MONITOR_DATA_DIR = $DataDir
    $migRes = Invoke-GuiCli -ExePath $StagedExe -ArgList @("--migrate-only")
    $migExit = $migRes.ExitCode
    $migOut = $migRes.StdOut
    if ($migExit -ne 0) {
        throw "--migrate-only failed (exit $migExit): $migOut $($migRes.StdErr)"
    }
    $migJson = $migOut.Trim() | ConvertFrom-Json
    if (-not $migJson.ok -or -not $migJson.jsonl_intact) {
        throw "--migrate-only reported unsafe state: $migOut"
    }

    # Step 5: Cold-backup active Python dir as TokenPlanMonitor-py-0.4.0, stage TokenPlanMonitor-rs, atomic swap.
    if (Test-Path -LiteralPath $rsStageDir) {
        $foundData = Test-StageContainsPortableData -StageDir $rsStageDir -PortableRel $portableRel
        if ($foundData) {
            throw "Refusing to remove $rsStageDir because it contains portable data: $foundData"
        }
        Remove-Item -LiteralPath $rsStageDir -Recurse -Force
    }
    New-Item -ItemType Directory -Path $rsStageDir -Force | Out-Null
    Copy-Item -LiteralPath $StagedExe -Destination (Join-Path $rsStageDir "TokenPlanMonitor.exe") -Force
    $manifestCandidate = Join-Path (Split-Path -Parent $StagedExe) "release_manifest.json"
    if (Test-Path -LiteralPath $manifestCandidate -PathType Leaf) {
        Copy-Item -LiteralPath $manifestCandidate -Destination (Join-Path $rsStageDir "release_manifest.json") -Force
    }

    if ($isPortableData) {
        $srcData = Join-Path $activeDir $portableRel
        $dstData = Join-Path $rsStageDir $portableRel
        if (Test-Path -LiteralPath $srcData -PathType Container) {
            $dstParent = Split-Path -Parent $dstData
            if (-not (Test-Path -LiteralPath $dstParent -PathType Container)) {
                New-Item -ItemType Directory -Path $dstParent -Force | Out-Null
            }
            Move-Item -LiteralPath $srcData -Destination $dstData
            $movedPortableData = $true
        }
    }

    if (-not (Test-Path -LiteralPath $pyBackupDir)) {
        Move-Item -LiteralPath $activeDir -Destination $pyBackupDir
        $parkedOldDir = $pyBackupDir
    }
    else {
        $tmpOld = Join-Path $InstallRoot ("TokenPlanMonitor-prev-" + $stamp)
        Move-Item -LiteralPath $activeDir -Destination $tmpOld
        $parkedOldDir = $tmpOld
    }
    Move-Item -LiteralPath $rsStageDir -Destination $activeDir
}
catch {
    $preCutoverErr = $_.Exception.Message
    # Immediate swap recovery if rename or portable move failed mid-flight.
    if ($parkedOldDir -and (Test-Path -LiteralPath $parkedOldDir) -and (-not (Test-Path -LiteralPath $activeDir))) {
        Move-Item -LiteralPath $parkedOldDir -Destination $activeDir
    }
    if ($movedPortableData -and $dstData -and $srcData -and (Test-Path -LiteralPath $dstData) -and (-not (Test-Path -LiteralPath $srcData))) {
        $srcParent = Split-Path -Parent $srcData
        if (-not (Test-Path -LiteralPath $srcParent -PathType Container)) {
            New-Item -ItemType Directory -Path $srcParent -Force | Out-Null
        }
        Move-Item -LiteralPath $dstData -Destination $srcData
    }
    Restore-OriginalExeIfWasRunning -WasRunning $wasRunning -SkipLaunch ([bool]$NoLaunch) -ExePath $activeExe -WorkDir $activeDir -EnvDataDir $DataDir
    throw "Pre-cutover failed (wasRunning=$wasRunning): $preCutoverErr"
}
finally {
    if ($null -eq $prevDataEnv) {
        Remove-Item Env:TOKEN_PLAN_MONITOR_DATA_DIR -ErrorAction SilentlyContinue
    }
    else {
        $env:TOKEN_PLAN_MONITOR_DATA_DIR = $prevDataEnv
    }
}

# Step 6: Launch and verify steady-state health (>= 3.0s settle, 8.0s deadline); auto-rollback on failure.
$privateWsMb = 0.0
$gdiCount = 0
$gpuDlls = @()
$launchedPid = $null
$launchMethod = $null

if (-not $NoLaunch) {
    $prevDataEnv = $env:TOKEN_PLAN_MONITOR_DATA_DIR
    try {
        $env:TOKEN_PLAN_MONITOR_DATA_DIR = $DataDir
        $launch = Start-DetachedProcess -ExePath $activeExe -WorkDir $activeDir -EnvDataDir $DataDir
        $proc = $launch.Process
        $launchMethod = $launch.LaunchMethod
        $launchedPid = $launch.ProcessId
        if ($null -eq $proc) {
            throw "Rust process (PID $launchedPid) exited immediately after $launchMethod launch"
        }

        $startUtc = [DateTime]::UtcNow
        $settleUntil = $startUtc.AddSeconds(3.0)
        $deadline = $startUtc.AddSeconds(8.0)
        $gpuPatterns = @("^d3d11\.dll$", "^d3d12\.dll$", "^d2d1\.dll$", "^dcomp\.dll$", "^dxgi\.dll$", "^opengl32\.dll$", "^vulkan-1\.dll$", "^nvwgf2umx\.dll$", "^d3d10warp\.dll$", "^nvapi")
        $healthPassed = $false
        $lastFailReason = ""
        $totalWsMb = 0.0

        while ([DateTime]::UtcNow -lt $deadline) {
            Start-Sleep -Milliseconds 250
            $proc.Refresh()
            if ($proc.HasExited) {
                throw "Rust process exited prematurely with code $($proc.ExitCode)"
            }
            if ([DateTime]::UtcNow -lt $settleUntil) {
                continue
            }

            $probe = Get-Win32Probe -ProcessId $proc.Id
            $privateWsMb = $probe.PrivateWsMb
            $totalWsMb = $probe.TotalWsMb
            $gdiCount = $probe.GdiObjects

            $gpuDlls = @()
            foreach ($mod in $proc.Modules) {
                foreach ($pat in $gpuPatterns) {
                    if ($mod.ModuleName -imatch $pat) {
                        $gpuDlls += $mod.ModuleName
                    }
                }
            }
            if ($gpuDlls.Count -gt 0) {
                throw "Health check failed: GPU DLLs loaded: $($gpuDlls -join ', ')"
            }
            if ($privateWsMb -le 15.0 -and $gdiCount -lt 30) {
                $healthPassed = $true
                break
            }
            $lastFailReason = "Private WS ${privateWsMb} MB (Total WS ${totalWsMb} MB), GDI objects $gdiCount"
        }
        $proc.Refresh()
        if ($proc.HasExited) {
            throw "Rust process exited during health check (code $($proc.ExitCode))"
        }
        if (-not $healthPassed) {
            throw "Health check failed after 8.0s steady-state window: $lastFailReason"
        }
    }
    catch {
        $errMsg = $_.Exception.Message
        Write-Warning "Cutover health check failed ($errMsg); triggering rollback_to_python.ps1"
        $rbParams = @{ InstallRoot = $InstallRoot }
        if ($DataDir) {
            $rbParams.DataDir = $DataDir
        }
        if ($NoLaunch) {
            $rbParams.NoLaunch = $true
        }
        & $rollbackScript @rbParams
        throw "Cutover aborted and rolled back to Python: $errMsg"
    }
    finally {
        if ($null -eq $prevDataEnv) {
            Remove-Item Env:TOKEN_PLAN_MONITOR_DATA_DIR -ErrorAction SilentlyContinue
        }
        else {
            $env:TOKEN_PLAN_MONITOR_DATA_DIR = $prevDataEnv
        }
    }
}

[ordered]@{
    ok                = $true
    active_runtime    = "rust"
    active_exe        = $activeExe
    py_backup         = $pyBackupDir
    data_dir          = $DataDir
    backup_dir        = $backupDir
    portable_data     = $isPortableData
    migrated_events   = [int64]$migJson.migrated_events
    dual_write_compat = [int]$migJson.dual_write_compat
    jsonl_intact      = [bool]$migJson.jsonl_intact
    launched_pid      = $launchedPid
    launch_method     = $launchMethod
    working_set_mb    = $privateWsMb
    gdi_objects       = $gdiCount
    gpu_dlls          = $gpuDlls
} | ConvertTo-Json -Depth 5
