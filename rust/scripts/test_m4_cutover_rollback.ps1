[CmdletBinding()]
param(
    [switch]$SkipBuild
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$rustDir = Split-Path -Parent $scriptDir
$verifyScript = Join-Path $scriptDir "verify_release_gates.ps1"
$cutoverScript = Join-Path $scriptDir "cutover_to_rust.ps1"
$rollbackScript = Join-Path $scriptDir "rollback_to_python.ps1"

$sandboxRoot = Join-Path $env:TEMP ("tpm-m4-sandbox-" + [Guid]::NewGuid().ToString("N"))
$installRoot = Join-Path $sandboxRoot "dist"
$activeDir = Join-Path $installRoot "TokenPlanMonitor"
$activeExe = Join-Path $activeDir "TokenPlanMonitor.exe"
$dataDir = Join-Path $sandboxRoot "data"
$eventsDir = Join-Path $dataDir "metered\events"
$stagedDir = Join-Path $sandboxRoot "staged"

function Stop-SandboxExact([string]$ExePath) {
    $target = [System.IO.Path]::GetFullPath($ExePath)
    foreach ($p in (Get-Process -Name "TokenPlanMonitor" -ErrorAction SilentlyContinue)) {
        try {
            if ($p.Path -and ([System.IO.Path]::GetFullPath($p.Path) -ieq $target)) {
                Stop-Process -Id $p.Id -Force -ErrorAction SilentlyContinue
                $null = $p.WaitForExit(1500)
            }
        }
        catch {
            # Ignore exited process.
        }
    }
}

$prodPidBefore = Get-Process -Id 40324 -ErrorAction SilentlyContinue
$emptyHome = Join-Path $sandboxRoot "empty_home"
$isoEnvNames = @(
    "CLAUDE_CONFIG_DIR", "CODEX_HOME", "ANTIGRAVITY_BRAIN_DIR", "OPENCLAW_HOME",
    "XDG_DATA_HOME", "MIMOCODE_DATA_DIR", "OPENCODE_DATA_DIR", "HERMES_HOME",
    "ORCA_USER_DATA_DIR"
)
$savedEnv = @{}
foreach ($k in $isoEnvNames) {
    $savedEnv[$k] = [System.Environment]::GetEnvironmentVariable($k, "Process")
}
try {
    New-Item -ItemType Directory -Path $activeDir -Force | Out-Null
    New-Item -ItemType Directory -Path $eventsDir -Force | Out-Null
    New-Item -ItemType Directory -Path $stagedDir -Force | Out-Null
    New-Item -ItemType Directory -Path $emptyHome -Force | Out-Null
    # Isolate sandbox from host user agent logs (preventing real logs from entering %TEMP%).
    foreach ($k in $isoEnvNames) {
        [System.Environment]::SetEnvironmentVariable($k, (Join-Path $emptyHome $k), "Process")
    }

    # Seed sandbox Python v0.4.0 stub executable that optionally appends valid JSONL lines
    # continuously every 40ms until terminated (proves stop-before-migrate race immunity).
    Add-Type -OutputAssembly $activeExe -OutputType WindowsApplication -TypeDefinition @"
using System;
using System.IO;
using System.Text;
using System.Threading;
public static class StubProgram {
    public static void Main(string[] args) {
        if (args.Length >= 1 && !string.IsNullOrEmpty(args[0])) {
            string path = args[0];
            int seq = 0;
            using (var fs = new FileStream(path, FileMode.Append, FileAccess.Write, FileShare.ReadWrite)) {
                while (true) {
                    seq++;
                    string ts = DateTime.UtcNow.ToString("yyyy-MM-ddTHH:mm:ss.fffZ");
                    string line = "{\"v\":1,\"id\":\"ev-live-" + seq + "\",\"t\":\"" + ts + "\",\"account_id\":\"ds_sb\",\"provider\":\"deepseek\",\"model\":\"deepseek-chat\",\"usage\":{\"input_tokens\":10,\"output_tokens\":5,\"cache_read_tokens\":0,\"cache_write_tokens\":0,\"reasoning_tokens\":0,\"requests\":1},\"estimated_cost\":\"0.000100\",\"cache_saved_cost\":null,\"currency\":\"CNY\",\"source\":\"local_log\"}\n";
                    byte[] bytes = Encoding.UTF8.GetBytes(line);
                    fs.Write(bytes, 0, bytes.Length);
                    fs.Flush();
                    Thread.Sleep(40);
                }
            }
        }
        Thread.Sleep(60000);
    }
}
"@

    # Seed sandbox data_dir matching Python v0.4.0 schema.
    '{"schema_version":1,"settings":{"accounts":[],"alert":{"threshold_percent":10}}}' |
        Set-Content -LiteralPath (Join-Path $dataDir "config.json") -Encoding UTF8
    '{"schema_version":1,"agents":{"enabled":true}}' |
        Set-Content -LiteralPath (Join-Path $dataDir "agents.json") -Encoding UTF8
    '{"schema_version":1,"accounts":[],"proxy":{"enabled":false,"port":18765}}' |
        Set-Content -LiteralPath (Join-Path $dataDir "metered.json") -Encoding UTF8
    '{"schema_version":1,"style":"compact"}' |
        Set-Content -LiteralPath (Join-Path $dataDir "widget.json") -Encoding UTF8
    '{"schema_version":1,"theme":"system"}' |
        Set-Content -LiteralPath (Join-Path $dataDir "appearance.json") -Encoding UTF8

    $jsonlPath = Join-Path $eventsDir "2026-12.jsonl"
    $lines = @(
        '{"v":1,"id":"ev-sb-1","t":"2026-12-01T08:00:00Z","account_id":"ds_sb","provider":"deepseek","model":"deepseek-chat","usage":{"input_tokens":100,"output_tokens":50,"cache_read_tokens":20,"cache_write_tokens":0,"reasoning_tokens":0,"requests":1},"estimated_cost":"0.001200","cache_saved_cost":"0.000100","currency":"CNY","source":"local_log"}',
        '{"v":1,"id":"ev-sb-2","t":"2026-12-02T09:15:00Z","account_id":"oa_sb","provider":"openai_compatible","model":"o3","usage":{"input_tokens":200,"output_tokens":40,"cache_read_tokens":0,"cache_write_tokens":0,"reasoning_tokens":10,"requests":1,"reasoning_included_in_output":false},"estimated_cost":"0.003333","cache_saved_cost":null,"currency":"USD","source":"local_proxy"}'
    )
    [System.IO.File]::WriteAllText($jsonlPath, ($lines -join "`n") + "`n", [System.Text.UTF8Encoding]::new($false))
    $jsonlHashBefore = (Get-FileHash -LiteralPath $jsonlPath -Algorithm SHA256).Hash.ToLowerInvariant()

    # Start sandbox Python stub (completely isolated from PID 40324).
    $pyProc = Start-Process -FilePath $activeExe -WorkingDirectory $activeDir -PassThru
    Start-Sleep -Milliseconds 200
    if ($pyProc.HasExited) {
        throw "Sandbox Python stub exited early"
    }

    # 1. Build, verify via verify_release_gates.ps1, and stage release binary.
    if (-not $SkipBuild) {
        Push-Location $rustDir
        try {
            & cargo build --profile release-win -p tpm-win --locked
            if ($LASTEXITCODE -ne 0) {
                throw "cargo build --profile release-win -p tpm-win --locked failed (exit $LASTEXITCODE)"
            }
        }
        finally {
            Pop-Location
        }
    }
    $targetBase = if (-not [string]::IsNullOrWhiteSpace($env:CARGO_TARGET_DIR)) { $env:CARGO_TARGET_DIR } else { Join-Path $rustDir "target" }
    $releaseExe = Join-Path $targetBase "release-win\tpm-win.exe"
    if (-not (Test-Path -LiteralPath $releaseExe -PathType Leaf)) {
        throw "Release binary not found: $releaseExe"
    }
    $gateOut = (& powershell -NoProfile -ExecutionPolicy Bypass -File $verifyScript -ExePath $releaseExe -MaxBytes 6134169 | Out-String)
    $gateJson = $gateOut.Trim() | ConvertFrom-Json
    if (-not $gateJson.ok -or $gateJson.bytes -gt (6 * 1024 * 1024)) {
        throw "verify_release_gates.ps1 failed: $gateOut"
    }
    $stagedExe = Join-Path $stagedDir "TokenPlanMonitor.exe"
    Copy-Item -LiteralPath $releaseExe -Destination $stagedExe -Force

    # 2. Dry-run cutover sanity check.
    $dryOut = (& $cutoverScript -InstallRoot $installRoot -DataDir $dataDir -StagedExe $stagedExe -DryRun -SkipVault | Out-String)
    $dryJson = $dryOut.Trim() | ConvertFrom-Json
    if (-not $dryJson.ok -or -not $dryJson.dry_run) {
        throw "cutover_to_rust.ps1 -DryRun failed: $dryOut"
    }

    # 3. Live sandbox cutover (with --skip-vault).
    $cutOut = (& $cutoverScript -InstallRoot $installRoot -DataDir $dataDir -StagedExe $stagedExe -SkipVault | Out-String)
    $cutJson = $cutOut.Trim() | ConvertFrom-Json
    if (-not $cutJson.ok -or -not $cutJson.jsonl_intact) {
        throw "cutover_to_rust.ps1 failed: $cutOut"
    }

    # Verify backup folder, Python backup dir, ledger.sqlite3, jsonl hash unchanged.
    $preBackup = @(Get-ChildItem -LiteralPath $dataDir -Directory -Filter ".pre-rust-backup-*")
    if ($preBackup.Count -lt 1) {
        throw "Missing .pre-rust-backup-* directory in sandbox dataDir"
    }
    $pyBackupDir = Join-Path $installRoot "TokenPlanMonitor-py-0.4.0"
    if (-not (Test-Path -LiteralPath $pyBackupDir -PathType Container)) {
        throw "Missing TokenPlanMonitor-py-0.4.0 backup directory"
    }
    $ledgerPath = Join-Path $dataDir "metered\ledger.sqlite3"
    if (-not (Test-Path -LiteralPath $ledgerPath -PathType Leaf)) {
        throw "Missing migrated ledger.sqlite3"
    }
    $jsonlHashAfter = (Get-FileHash -LiteralPath $jsonlPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($jsonlHashBefore -ne $jsonlHashAfter) {
        throw "Source JSONL SHA-256 changed! before=$jsonlHashBefore after=$jsonlHashAfter"
    }
    if ([int]$cutJson.dual_write_compat -ne 1) {
        throw "Expected dual_write_compat=1, got $($cutJson.dual_write_compat)"
    }
    if ([int64]$cutJson.migrated_events -ne 2) {
        throw "Expected migrated_events=2, got $($cutJson.migrated_events)"
    }

    # Verify --self-check and agent-hook on cutover exe (warm run).
    $prevDataEnv = $env:TOKEN_PLAN_MONITOR_DATA_DIR
    try {
        $env:TOKEN_PLAN_MONITOR_DATA_DIR = $dataDir
        $scPsi = [Diagnostics.ProcessStartInfo]::new($activeExe)
        $scPsi.Arguments = "--self-check --skip-vault"
        $scPsi.UseShellExecute = $false
        $scPsi.CreateNoWindow = $true
        $scPsi.RedirectStandardOutput = $true
        $scPsi.RedirectStandardError = $true
        $scP = [Diagnostics.Process]::Start($scPsi)
        $scOutTask = $scP.StandardOutput.ReadToEndAsync()
        $scErrTask = $scP.StandardError.ReadToEndAsync()
        $scP.WaitForExit()
        $scOut = $scOutTask.GetAwaiter().GetResult()
        $scErr = $scErrTask.GetAwaiter().GetResult()
        if ($scP.ExitCode -ne 0) { throw "Post-cutover --self-check failed (exit=$($scP.ExitCode)): $scOut $scErr" }
        $scJson = $scOut.Trim() | ConvertFrom-Json
        if (-not $scJson.ok -or -not $scJson.dual_write_compat) {
            throw "Post-cutover --self-check JSON invalid: $scOut"
        }
        $hkPsi = [Diagnostics.ProcessStartInfo]::new($activeExe)
        $hkPsi.Arguments = "agent-hook --agent antigravity"
        $hkPsi.UseShellExecute = $false
        $hkPsi.CreateNoWindow = $true
        $hkPsi.RedirectStandardInput = $true
        $hkPsi.RedirectStandardOutput = $true
        $hkPsi.RedirectStandardError = $true
        $w = [Diagnostics.Process]::Start($hkPsi)
        $w.StandardInput.Write("{}")
        $w.StandardInput.Close()
        $wOutTask = $w.StandardOutput.ReadToEndAsync()
        $wErrTask = $w.StandardError.ReadToEndAsync()
        $w.WaitForExit()
        $null = $wOutTask.GetAwaiter().GetResult()
        $null = $wErrTask.GetAwaiter().GetResult()
        $hookSw = [Diagnostics.Stopwatch]::StartNew()
        $hp = [Diagnostics.Process]::Start($hkPsi)
        $hp.StandardInput.Write("{}")
        $hp.StandardInput.Close()
        $hOutTask = $hp.StandardOutput.ReadToEndAsync()
        $hErrTask = $hp.StandardError.ReadToEndAsync()
        $hp.WaitForExit()
        $hookOut = $hOutTask.GetAwaiter().GetResult()
        $hookErr = $hErrTask.GetAwaiter().GetResult()
        $hookSw.Stop()
        $hookMs = [math]::Round($hookSw.Elapsed.TotalMilliseconds, 2)
        if ($hp.ExitCode -ne 0 -or $hookOut.Trim() -ne "{}" -or $hookMs -ge 15.0) {
            throw "Post-cutover agent-hook check failed (exit=$($hp.ExitCode), ms=$hookMs, out='$hookOut', err='$hookErr')"
        }
    }
    finally {
        if ($null -eq $prevDataEnv) { Remove-Item Env:TOKEN_PLAN_MONITOR_DATA_DIR -ErrorAction SilentlyContinue }
        else { $env:TOKEN_PLAN_MONITOR_DATA_DIR = $prevDataEnv }
    }

    # 4. Verify direct --quit-running graceful exit (exit code 0, well under 2800ms) + no-instance exit 0.
    $qgDataDir = Join-Path $sandboxRoot "quit_graceful_data"
    New-Item -ItemType Directory -Path $qgDataDir -Force | Out-Null
    $prevDataEnv = $env:TOKEN_PLAN_MONITOR_DATA_DIR
    $gracefulQuitOk = $false
    $gracefulQuitMs = -1
    try {
        $env:TOKEN_PLAN_MONITOR_DATA_DIR = $qgDataDir
        $qgNoop = Start-Process -FilePath $stagedExe -ArgumentList @("--quit-running") -NoNewWindow -Wait -PassThru
        if ($qgNoop.ExitCode -ne 0) {
            throw "--quit-running with no running instance exited $($qgNoop.ExitCode)"
        }
        $qgProc = Start-Process -FilePath $stagedExe -WorkingDirectory $stagedDir -PassThru
        Start-Sleep -Milliseconds 600
        $qgProc.Refresh()
        if ($qgProc.HasExited) {
            throw "Graceful-quit test Rust process exited early (code $($qgProc.ExitCode))"
        }
        $qgSw = [Diagnostics.Stopwatch]::StartNew()
        $qgSig = Start-Process -FilePath $stagedExe -ArgumentList @("--quit-running") -NoNewWindow -Wait -PassThru
        if ($qgSig.ExitCode -ne 0) {
            throw "--quit-running signal exited $($qgSig.ExitCode)"
        }
        $exited = $qgProc.WaitForExit(2800)
        $qgSw.Stop()
        $gracefulQuitMs = [int64][math]::Round($qgSw.Elapsed.TotalMilliseconds)
        if (-not $exited) {
            Stop-Process -Id $qgProc.Id -Force -ErrorAction SilentlyContinue
            throw "Rust process did not exit gracefully within 2800ms of --quit-running"
        }
        if ($qgProc.ExitCode -ne 0) {
            throw "Rust process exited with non-zero code $($qgProc.ExitCode) after --quit-running"
        }
        $gracefulQuitOk = $true
    }
    finally {
        if ($null -eq $prevDataEnv) { Remove-Item Env:TOKEN_PLAN_MONITOR_DATA_DIR -ErrorAction SilentlyContinue }
        else { $env:TOKEN_PLAN_MONITOR_DATA_DIR = $prevDataEnv }
    }

    # 4b. Atomic <5s rollback to Python 0.4.0.
    $rbOut = (& $rollbackScript -InstallRoot $installRoot -DataDir $dataDir | Out-String)
    $rbJson = $rbOut.Trim() | ConvertFrom-Json
    if (-not $rbJson.ok -or -not $rbJson.under_5s -or ([int64]$rbJson.elapsed_ms -ge 5000)) {
        throw "rollback_to_python.ps1 failed or exceeded 5s: $rbOut"
    }
    if (-not (Test-Path -LiteralPath (Join-Path $installRoot "TokenPlanMonitor-rs") -PathType Container)) {
        throw "Missing parked TokenPlanMonitor-rs directory after rollback"
    }
    $jsonlHashAfterRb = (Get-FileHash -LiteralPath $jsonlPath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($jsonlHashBefore -ne $jsonlHashAfterRb) {
        throw "JSONL SHA-256 changed after rollback!"
    }
    foreach ($f in @("config.json", "agents.json", "metered.json", "widget.json", "appearance.json")) {
        if (-not (Test-Path -LiteralPath (Join-Path $dataDir $f) -PathType Leaf)) {
            throw "Data loss after rollback: missing $f"
        }
    }

    # 4c. H-1 regression check: exe lacking VERSIONINFO >= 0.4.0.0 must NOT be invoked with --quit-running.
    $oldRoot = Join-Path $sandboxRoot "old_exe\dist"
    $oldActiveDir = Join-Path $oldRoot "TokenPlanMonitor"
    $oldActiveExe = Join-Path $oldActiveDir "TokenPlanMonitor.exe"
    $oldPyDir = Join-Path $oldRoot "TokenPlanMonitor-py-0.4.0"
    $oldDataDir = Join-Path $sandboxRoot "old_exe\data"
    $quitMarker = Join-Path $sandboxRoot "old_exe\quit_helper_invoked.marker"
    New-Item -ItemType Directory -Path $oldActiveDir -Force | Out-Null
    New-Item -ItemType Directory -Path $oldPyDir -Force | Out-Null
    New-Item -ItemType Directory -Path $oldDataDir -Force | Out-Null
    $escapedMarker = $quitMarker.Replace('\', '\\')
    Add-Type -OutputAssembly $oldActiveExe -OutputType WindowsApplication -TypeDefinition @"
using System;
using System.IO;
using System.Threading;
public static class OldStubProgram {
    public static void Main(string[] args) {
        if (args.Length >= 1 && args[0] == "--quit-running") {
            File.WriteAllText("$escapedMarker", "invoked");
            return;
        }
        Thread.Sleep(60000);
    }
}
"@
    $oldProc = Start-Process -FilePath $oldActiveExe -WorkingDirectory $oldActiveDir -PassThru
    Start-Sleep -Milliseconds 150
    $oldRbOut = (& $rollbackScript -InstallRoot $oldRoot -DataDir $oldDataDir -NoLaunch | Out-String)
    $oldRbJson = $oldRbOut.Trim() | ConvertFrom-Json
    $oldExeSkipQuitOk = $oldRbJson.ok -and $oldRbJson.under_5s -and (-not (Test-Path -LiteralPath $quitMarker))
    if (-not $oldExeSkipQuitOk) {
        throw "H-1 regression failed: ok=$($oldRbJson.ok) under_5s=$($oldRbJson.under_5s) markerExists=$(Test-Path -LiteralPath $quitMarker)"
    }
    $oldProc.Refresh()
    if (-not $oldProc.HasExited) {
        Stop-Process -Id $oldProc.Id -Force -ErrorAction SilentlyContinue
        throw "H-1 regression failed: old stub process still alive after rollback"
    }

    # 5. Adversarial portable data/ double-cycle + stale TokenPlanMonitor-py-0.4.0\data + stage guard.
    $pRoot = Join-Path $sandboxRoot "portable\dist"
    $pActiveDir = Join-Path $pRoot "TokenPlanMonitor"
    $pActiveExe = Join-Path $pActiveDir "TokenPlanMonitor.exe"
    $pDataDir = Join-Path $pActiveDir "custom_data"
    $pEventsDir = Join-Path $pDataDir "metered\events"
    $pPyBackupDir = Join-Path $pRoot "TokenPlanMonitor-py-0.4.0"
    $pRsStageDir = Join-Path $pRoot "TokenPlanMonitor-rs"
    New-Item -ItemType Directory -Path $pEventsDir -Force | Out-Null
    Copy-Item -LiteralPath $activeExe -Destination $pActiveExe -Force
    '{"schema_version":1,"settings":{"accounts":[],"alert":{"threshold_percent":10}}}' |
        Set-Content -LiteralPath (Join-Path $pDataDir "config.json") -Encoding UTF8
    'live-portable-marker' | Set-Content -LiteralPath (Join-Path $pDataDir "live_marker.txt") -Encoding UTF8
    $pJsonl = Join-Path $pEventsDir "2026-12.jsonl"
    [System.IO.File]::WriteAllText($pJsonl, ($lines -join "`n") + "`n", [System.Text.UTF8Encoding]::new($false))
    $pJsonlHash = (Get-FileHash -LiteralPath $pJsonl -Algorithm SHA256).Hash.ToLowerInvariant()

    # Cycle #1: cutover -> Rust (portable custom_data subpath preserved).
    $pCut1 = (& $cutoverScript -InstallRoot $pRoot -DataDir $pDataDir -StagedExe $stagedExe -SkipVault | Out-String) | ConvertFrom-Json
    if (-not $pCut1.ok -or -not $pCut1.portable_data) {
        throw "Portable cutover #1 failed"
    }
    if (-not (Test-Path -LiteralPath (Join-Path $pDataDir "live_marker.txt") -PathType Leaf)) {
        throw "Portable live_marker.txt missing after cutover #1"
    }

    # Plant stale TokenPlanMonitor-py-0.4.0\custom_data to simulate pre-existing stale backup data.
    $stalePyData = Join-Path $pPyBackupDir "custom_data"
    New-Item -ItemType Directory -Path $stalePyData -Force | Out-Null
    'stale-backup-marker' | Set-Content -LiteralPath (Join-Path $stalePyData "stale.txt") -Encoding UTF8

    # Rollback #1: stale backup data MUST be parked aside, live custom_data MUST stay active.
    $pRb1 = (& $rollbackScript -InstallRoot $pRoot -DataDir $pDataDir | Out-String) | ConvertFrom-Json
    if (-not $pRb1.ok -or -not $pRb1.under_5s) {
        throw "Portable rollback #1 failed or exceeded 5s"
    }
    if (-not (Test-Path -LiteralPath (Join-Path $pDataDir "live_marker.txt") -PathType Leaf)) {
        throw "Live portable data stranded during rollback with stale pyData!"
    }
    if (Test-Path -LiteralPath (Join-Path $pDataDir "stale.txt")) {
        throw "Stale backup data overwrote active portable data!"
    }
    $parkedStaleDirs = @(Get-ChildItem -LiteralPath $pActiveDir -Directory -Filter "custom_data-stale-*")
    if ($parkedStaleDirs.Count -lt 1 -or -not (Test-Path -LiteralPath (Join-Path $parkedStaleDirs[0].FullName "stale.txt"))) {
        throw "Stale pyData was not safely parked to custom_data-stale-*"
    }
    if ((Get-FileHash -LiteralPath $pJsonl -Algorithm SHA256).Hash.ToLowerInvariant() -ne $pJsonlHash) {
        throw "Portable JSONL SHA-256 changed after rollback #1!"
    }

    # Stage guard check: if TokenPlanMonitor-rs contains portable data, cutover MUST abort without deleting it.
    $sentinelDir = Join-Path $pRsStageDir "custom_data"
    New-Item -ItemType Directory -Path $sentinelDir -Force | Out-Null
    $sentinelFile = Join-Path $sentinelDir "sentinel.txt"
    'do-not-delete' | Set-Content -LiteralPath $sentinelFile -Encoding UTF8
    $guardBlocked = $false
    try {
        $null = & $cutoverScript -InstallRoot $pRoot -DataDir $pDataDir -StagedExe $stagedExe -SkipVault -NoLaunch
    }
    catch {
        if ($_.Exception.Message -match "Refusing to remove") {
            $guardBlocked = $true
        }
        else {
            throw
        }
    }
    if (-not $guardBlocked -or -not (Test-Path -LiteralPath $sentinelFile -PathType Leaf)) {
        throw "cutover_to_rust.ps1 did not protect portable data inside TokenPlanMonitor-rs!"
    }
    Remove-Item -LiteralPath $pRsStageDir -Recurse -Force

    # Cycle #2: second cutover -> Rust succeeds cleanly with zero data loss.
    $pCut2 = (& $cutoverScript -InstallRoot $pRoot -DataDir $pDataDir -StagedExe $stagedExe -SkipVault -NoLaunch | Out-String) | ConvertFrom-Json
    if (-not $pCut2.ok -or -not (Test-Path -LiteralPath (Join-Path $pDataDir "live_marker.txt") -PathType Leaf)) {
        throw "Portable cutover #2 failed or lost live_marker.txt"
    }
    if ((Get-FileHash -LiteralPath $pJsonl -Algorithm SHA256).Hash.ToLowerInvariant() -ne $pJsonlHash) {
        throw "Portable JSONL SHA-256 changed after cutover #2!"
    }
    Stop-SandboxExact -ExePath $pActiveExe

    # 5b. Continuous JSONL-append race scenario: stub writes events every 40ms until stopped.
    $rRoot = Join-Path $sandboxRoot "race\dist"
    $rActiveDir = Join-Path $rRoot "TokenPlanMonitor"
    $rActiveExe = Join-Path $rActiveDir "TokenPlanMonitor.exe"
    $rDataDir = Join-Path $rRoot "data"
    $rEventsDir = Join-Path $rDataDir "metered\events"
    New-Item -ItemType Directory -Path $rActiveDir -Force | Out-Null
    New-Item -ItemType Directory -Path $rEventsDir -Force | Out-Null
    Copy-Item -LiteralPath $activeExe -Destination $rActiveExe -Force
    '{"schema_version":1,"settings":{"accounts":[],"alert":{"threshold_percent":10}}}' |
        Set-Content -LiteralPath (Join-Path $rDataDir "config.json") -Encoding UTF8
    $rJsonl = Join-Path $rEventsDir "stub_race.2026-12.jsonl"
    [System.IO.File]::WriteAllText($rJsonl, ($lines -join "`n") + "`n", [System.Text.UTF8Encoding]::new($false))
    $rProc = Start-Process -FilePath $rActiveExe -ArgumentList @($rJsonl) -WorkingDirectory $rActiveDir -PassThru
    Start-Sleep -Milliseconds 300
    if ($rProc.HasExited) {
        throw "Race stub exited prematurely"
    }
    $rCut = (& $cutoverScript -InstallRoot $rRoot -DataDir $rDataDir -StagedExe $stagedExe -SkipVault | Out-String) | ConvertFrom-Json
    if (-not $rCut.ok -or -not $rCut.jsonl_intact) {
        throw "Continuous JSONL-append cutover failed"
    }
    $rNonEmptyLines = @([System.IO.File]::ReadAllLines($rJsonl) | Where-Object { -not [string]::IsNullOrWhiteSpace($_) })
    if ([int64]$rCut.migrated_events -ne [int64]$rNonEmptyLines.Count) {
        throw "Tail gap detected! migrated_events=$($rCut.migrated_events) vs jsonl_lines=$($rNonEmptyLines.Count)"
    }
    if ($rNonEmptyLines.Count -le 2) {
        throw "Race stub did not append any live events before cutover"
    }
    Stop-SandboxExact -ExePath $rActiveExe

    # 5c. HIGH-2 regression tests: $wasRunning semantics & Step 5 stage-guard relaunch.
    # Case 1: running + --migrate-only failure (corrupt ledger.sqlite3) -> MUST relaunch original exe.
    $c1Root = Join-Path $sandboxRoot "case1\dist"
    $c1Dir = Join-Path $c1Root "TokenPlanMonitor"
    $c1Exe = Join-Path $c1Dir "TokenPlanMonitor.exe"
    $c1Data = Join-Path $c1Root "data"
    New-Item -ItemType Directory -Path $c1Dir -Force | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $c1Data "metered") -Force | Out-Null
    Copy-Item -LiteralPath $activeExe -Destination $c1Exe -Force
    'NOT-A-VALID-SQLITE-DB' | Set-Content -LiteralPath (Join-Path $c1Data "metered\ledger.sqlite3") -Encoding ASCII
    $c1Old = Start-Process -FilePath $c1Exe -WorkingDirectory $c1Dir -PassThru
    Start-Sleep -Milliseconds 150
    $c1Failed = $false
    try {
        $null = & $cutoverScript -InstallRoot $c1Root -DataDir $c1Data -StagedExe $stagedExe -SkipVault
    }
    catch { $c1Failed = $true }
    Start-Sleep -Milliseconds 200
    $c1After = @(Get-Process -Name "TokenPlanMonitor" -ErrorAction SilentlyContinue | Where-Object { $_.Path -and ([System.IO.Path]::GetFullPath($_.Path) -ieq [System.IO.Path]::GetFullPath($c1Exe)) })
    if (-not $c1Failed -or -not $c1Old.HasExited -or $c1After.Count -lt 1) {
        throw "HIGH-2 Case1 failed: failed=$c1Failed oldExited=$($c1Old.HasExited) relaunched=$($c1After.Count)"
    }
    Stop-SandboxExact -ExePath $c1Exe

    # Case 2: NOT running + --migrate-only failure -> MUST NOT launch original exe.
    $c2Root = Join-Path $sandboxRoot "case2\dist"
    $c2Dir = Join-Path $c2Root "TokenPlanMonitor"
    $c2Exe = Join-Path $c2Dir "TokenPlanMonitor.exe"
    $c2Data = Join-Path $c2Root "data"
    New-Item -ItemType Directory -Path $c2Dir -Force | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $c2Data "metered") -Force | Out-Null
    Copy-Item -LiteralPath $activeExe -Destination $c2Exe -Force
    'NOT-A-VALID-SQLITE-DB' | Set-Content -LiteralPath (Join-Path $c2Data "metered\ledger.sqlite3") -Encoding ASCII
    $c2Failed = $false
    try {
        $null = & $cutoverScript -InstallRoot $c2Root -DataDir $c2Data -StagedExe $stagedExe -SkipVault
    }
    catch { $c2Failed = $true }
    Start-Sleep -Milliseconds 200
    $c2After = @(Get-Process -Name "TokenPlanMonitor" -ErrorAction SilentlyContinue | Where-Object { $_.Path -and ([System.IO.Path]::GetFullPath($_.Path) -ieq [System.IO.Path]::GetFullPath($c2Exe)) })
    if (-not $c2Failed -or $c2After.Count -ne 0) {
        throw "HIGH-2 Case2 failed: failed=$c2Failed unexpectedLaunch=$($c2After.Count)"
    }

    # Case 3: running + Step 5 stage-guard abort (NO -NoLaunch) -> MUST block deletion AND relaunch original exe.
    $c3Root = Join-Path $sandboxRoot "case3\dist"
    $c3Dir = Join-Path $c3Root "TokenPlanMonitor"
    $c3Exe = Join-Path $c3Dir "TokenPlanMonitor.exe"
    $c3Data = Join-Path $c3Dir "data"
    $c3StageSentinel = Join-Path $c3Root "TokenPlanMonitor-rs\data\sentinel.txt"
    New-Item -ItemType Directory -Path (Join-Path $c3Data "metered\events") -Force | Out-Null
    New-Item -ItemType Directory -Path (Split-Path -Parent $c3StageSentinel) -Force | Out-Null
    Copy-Item -LiteralPath $activeExe -Destination $c3Exe -Force
    'keep-me' | Set-Content -LiteralPath $c3StageSentinel -Encoding UTF8
    $c3Old = Start-Process -FilePath $c3Exe -WorkingDirectory $c3Dir -PassThru
    Start-Sleep -Milliseconds 150
    $c3Blocked = $false
    try {
        $null = & $cutoverScript -InstallRoot $c3Root -DataDir $c3Data -StagedExe $stagedExe -SkipVault
    }
    catch {
        if ($_.Exception.Message -match "Refusing to remove") { $c3Blocked = $true } else { throw }
    }
    Start-Sleep -Milliseconds 200
    $c3After = @(Get-Process -Name "TokenPlanMonitor" -ErrorAction SilentlyContinue | Where-Object { $_.Path -and ([System.IO.Path]::GetFullPath($_.Path) -ieq [System.IO.Path]::GetFullPath($c3Exe)) })
    if (-not $c3Blocked -or -not (Test-Path -LiteralPath $c3StageSentinel -PathType Leaf) -or $c3After.Count -lt 1) {
        throw "HIGH-2 Case3 failed: blocked=$c3Blocked sentinel=$(Test-Path -LiteralPath $c3StageSentinel) relaunched=$($c3After.Count)"
    }
    Stop-SandboxExact -ExePath $c3Exe

    # Verify production PID 40324 is untouched.
    $prodPidAfter = Get-Process -Id 40324 -ErrorAction SilentlyContinue
    $prodUntouched = ($null -eq $prodPidBefore) -or ($null -ne $prodPidAfter -and $prodPidAfter.StartTime -eq $prodPidBefore.StartTime)
    if (-not $prodUntouched) {
        throw "Production PID 40324 changed during sandbox test!"
    }

    [ordered]@{
        ok                       = $true
        sandbox_cleaned          = $true
        release_bytes            = [int64]$buildJson.bytes
        release_size_mb          = $buildJson.size_mb
        agent_hook_ms            = $hookMs
        cutover_ws_mb            = $cutJson.working_set_mb
        cutover_gdi              = $cutJson.gdi_objects
        cutover_gpu_dlls         = $cutJson.gpu_dlls
        cutover_launch_method    = $cutJson.launch_method
        rollback_launch_method   = $rbJson.launch_method
        graceful_quit_ok         = $gracefulQuitOk
        graceful_quit_ms         = $gracefulQuitMs
        old_exe_skip_quit_ok     = $oldExeSkipQuitOk
        migrated_events          = $cutJson.migrated_events
        dual_write_compat        = $cutJson.dual_write_compat
        jsonl_intact             = $true
        jsonl_sha256             = $jsonlHashBefore
        rollback_elapsed_ms      = $rbJson.elapsed_ms
        rollback_under_5s        = $rbJson.under_5s
        portable_double_cycle_ok = $true
        stale_pydata_parked_ok   = $true
        stage_guard_blocked_ok   = $guardBlocked
        portable_rb_elapsed_ms   = $pRb1.elapsed_ms
        live_append_race_ok      = $true
        live_append_migrated     = [int64]$rCut.migrated_events
        live_append_jsonl_lines  = [int64]$rNonEmptyLines.Count
        high2_running_mig_fail_ok   = $true
        high2_stopped_mig_fail_ok   = $true
        high2_running_guard_fail_ok = $true
        prod_pid_40324_ok        = $prodUntouched
    } | ConvertTo-Json -Depth 5
}
finally {
    foreach ($k in $isoEnvNames) {
        [System.Environment]::SetEnvironmentVariable($k, $savedEnv[$k], "Process")
    }
    Stop-SandboxExact -ExePath $activeExe
    Stop-SandboxExact -ExePath (Join-Path $sandboxRoot "old_exe\dist\TokenPlanMonitor\TokenPlanMonitor.exe")
    Stop-SandboxExact -ExePath (Join-Path $sandboxRoot "portable\dist\TokenPlanMonitor\TokenPlanMonitor.exe")
    Stop-SandboxExact -ExePath (Join-Path $sandboxRoot "race\dist\TokenPlanMonitor\TokenPlanMonitor.exe")
    Stop-SandboxExact -ExePath (Join-Path $sandboxRoot "case1\dist\TokenPlanMonitor\TokenPlanMonitor.exe")
    Stop-SandboxExact -ExePath (Join-Path $sandboxRoot "case2\dist\TokenPlanMonitor\TokenPlanMonitor.exe")
    Stop-SandboxExact -ExePath (Join-Path $sandboxRoot "case3\dist\TokenPlanMonitor\TokenPlanMonitor.exe")
    Start-Sleep -Milliseconds 150
    if (Test-Path -LiteralPath $sandboxRoot) {
        Remove-Item -LiteralPath $sandboxRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
