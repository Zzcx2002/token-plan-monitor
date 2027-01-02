# Thin Windows PowerShell 5.1 wrapper for unified precheck (SSOT: scripts/precheck_policy.json + precheck_eval.py).
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/precheck.ps1 `
#     [-WaveScope <dual-w4-tooling|dual-h4b|dual-h4a|dual-h3|dual-h2|dual-h1|win-only|macos-only|macos-m2|strict>] [-BaseRef <ref>] [-Mode <fast|quick|full>] [-Blacklist <file|csv>] [-OutJson <path>]

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch {}

$BaseRef = 'origin/main'
$Mode = 'fast'
$WaveScope = ''
$ExtraBlacklistArg = ''
$ReceiptPath = ''

$i = 0
while ($i -lt $args.Count) {
    $tok = [string]$args[$i]
    $val = $null
    $key = $tok
    if ($tok -match '^(--[a-z-]+|-[A-Za-z][A-Za-z0-9-]*)=(.*)$') {
        $key = $Matches[1]
        $val = $Matches[2]
    }
    switch ($key) {
        { $_ -in @('-Base', '--base', '-BaseRef', '--base-ref') } {
            if ($null -eq $val) { $i++; if ($i -ge $args.Count) { [Console]::Error.WriteLine("Missing value for $key"); exit 1 }; $val = [string]$args[$i] }
            $BaseRef = $val
        }
        { $_ -in @('-Mode', '--mode') } {
            if ($null -eq $val) { $i++; if ($i -ge $args.Count) { [Console]::Error.WriteLine("Missing value for $key"); exit 1 }; $val = [string]$args[$i] }
            $Mode = $val.ToLowerInvariant()
        }
        { $_ -in @('-WaveScope', '--wave-scope') } {
            if ($null -eq $val) { $i++; if ($i -ge $args.Count) { [Console]::Error.WriteLine("Missing value for $key"); exit 1 }; $val = [string]$args[$i] }
            $WaveScope = $val.ToLowerInvariant()
        }
        { $_ -in @('-Blacklist', '--blacklist') } {
            if ($null -eq $val) { $i++; if ($i -ge $args.Count) { [Console]::Error.WriteLine("Missing value for $key"); exit 1 }; $val = [string]$args[$i] }
            $ExtraBlacklistArg = $val
        }
        { $_ -in @('-Receipt', '--receipt', '-OutJson', '--out-json') } {
            if ($null -eq $val) { $i++; if ($i -ge $args.Count) { [Console]::Error.WriteLine("Missing value for $key"); exit 1 }; $val = [string]$args[$i] }
            $ReceiptPath = $val
        }
        default {
            [Console]::Error.WriteLine("Unknown argument: $tok")
            exit 1
        }
    }
    $i++
}

if ($Mode -eq 'quick') { $Mode = 'fast' }
if ($Mode -ne 'fast' -and $Mode -ne 'full') {
    [Console]::Error.WriteLine("Invalid --mode '$Mode' (expected 'fast' or 'full')")
    exit 1
}

function Invoke-Native {
    param([string]$FilePath, [string[]]$Arguments, [string]$WorkingDir = '')
    $oldDir = Get-Location
    $oldEap = $ErrorActionPreference
    try {
        if (-not [string]::IsNullOrWhiteSpace($WorkingDir)) { Set-Location -LiteralPath $WorkingDir }
        $ErrorActionPreference = 'Continue'
        $callArgs = if ($FilePath -eq 'git') { @('-c', 'core.quotepath=false') + $Arguments } else { $Arguments }
        $out = & $FilePath @callArgs 2>&1
        $code = $LASTEXITCODE
        $lines = @()
        if ($null -ne $out) { foreach ($item in $out) { $lines += [string]$item } }
        return [pscustomobject]@{ ExitCode = $code; Lines = $lines }
    } finally {
        $ErrorActionPreference = $oldEap
        Set-Location -LiteralPath $oldDir
    }
}

function Resolve-PythonExe {
    param([string]$RootDir)
    $localVenv = Join-Path (Join-Path $RootDir '.venv') (Join-Path 'Scripts' 'python.exe')
    if (Test-Path -LiteralPath $localVenv -PathType Leaf) { return $localVenv }
    $commonRes = Invoke-Native -FilePath 'git' -Arguments @('rev-parse', '--path-format=absolute', '--git-common-dir') -WorkingDir $RootDir
    if ($commonRes.ExitCode -eq 0 -and $commonRes.Lines.Count -gt 0) {
        $commonParent = Split-Path -Parent $commonRes.Lines[0].Trim()
        if (-not [string]::IsNullOrWhiteSpace($commonParent)) {
            $sharedVenv = Join-Path (Join-Path $commonParent '.venv') (Join-Path 'Scripts' 'python.exe')
            if (Test-Path -LiteralPath $sharedVenv -PathType Leaf) { return $sharedVenv }
        }
    }
    if (-not [string]::IsNullOrWhiteSpace($env:TPM_PYTHON) -and (Test-Path -LiteralPath $env:TPM_PYTHON -PathType Leaf)) {
        return $env:TPM_PYTHON
    }
    return 'python'
}

$topRes = Invoke-Native -FilePath 'git' -Arguments @('rev-parse', '--show-toplevel')
if ($topRes.ExitCode -ne 0 -or $topRes.Lines.Count -eq 0) { [Console]::Error.WriteLine('Failed to resolve git repository root'); exit 1 }
$RepoRoot = [System.IO.Path]::GetFullPath($topRes.Lines[0].Trim())
$RustDir = Join-Path $RepoRoot 'rust'
$PolicyPath = Join-Path (Join-Path $RepoRoot 'scripts') 'precheck_policy.json'
$EvalScript = Join-Path (Join-Path $RepoRoot 'scripts') 'precheck_eval.py'
$Policy = Get-Content -LiteralPath $PolicyPath -Raw -Encoding UTF8 | ConvertFrom-Json

if ([string]::IsNullOrWhiteSpace($WaveScope)) { $WaveScope = [string]$Policy.default_wave_scope }
$MaxBytes = [int64]$Policy.max_release_win_bytes

$baseRes = Invoke-Native -FilePath 'git' -Arguments @('rev-parse', '--verify', "$BaseRef^{commit}") -WorkingDir $RepoRoot
if ($baseRes.ExitCode -ne 0 -or $baseRes.Lines.Count -eq 0) { [Console]::Error.WriteLine("Failed to resolve --base ref '$BaseRef'"); exit 1 }
$BaseSha = $baseRes.Lines[0].Trim()
$headRes = Invoke-Native -FilePath 'git' -Arguments @('rev-parse', 'HEAD') -WorkingDir $RepoRoot
if ($headRes.ExitCode -ne 0 -or $headRes.Lines.Count -eq 0) { [Console]::Error.WriteLine('Failed to resolve HEAD commit'); exit 1 }
$HeadSha = $headRes.Lines[0].Trim()

if ([string]::IsNullOrWhiteSpace($ReceiptPath)) {
    $baseOut = if (-not [string]::IsNullOrWhiteSpace($env:CARGO_TARGET_DIR)) { $env:CARGO_TARGET_DIR } else { Join-Path $RustDir 'target' }
    $ReceiptPath = Join-Path $baseOut 'precheck_receipt.json'
}
$ReceiptPath = [System.IO.Path]::GetFullPath($ReceiptPath)
$PyExe = Resolve-PythonExe -RootDir $RepoRoot

if ([string]::IsNullOrWhiteSpace($env:TZ)) { $env:TZ = 'UTC' }
$env:TPM_TEST_NO_ACTIVATE = '1'
$env:TPM_NO_TRAY = '1'

function Test-PathSameOrUnder {
    param([string]$Candidate, [string]$Root)
    if ([string]::IsNullOrWhiteSpace($Candidate) -or [string]::IsNullOrWhiteSpace($Root)) { return $false }
    $c = [System.IO.Path]::GetFullPath($Candidate).TrimEnd('\', '/')
    $r = [System.IO.Path]::GetFullPath($Root).TrimEnd('\', '/')
    return ($c -ieq $r) -or $c.StartsWith($r + '\', [System.StringComparison]::OrdinalIgnoreCase) -or $c.StartsWith($r + '/', [System.StringComparison]::OrdinalIgnoreCase)
}

function Sync-RepoRootCacheStamp {
    param([string]$CacheDir, [string]$ExpectedRepoRoot, [string]$CargoTargetDir, [switch]$OnlyIfExists)
    if ([string]::IsNullOrWhiteSpace($CacheDir)) { return }
    $full = [System.IO.Path]::GetFullPath($CacheDir)
    $pathRoot = [System.IO.Path]::GetPathRoot($full)
    $repoFull = [System.IO.Path]::GetFullPath($ExpectedRepoRoot)
    if (($full.TrimEnd('\', '/') -ieq $pathRoot.TrimEnd('\', '/')) -or ($full.TrimEnd('\', '/') -ieq $repoFull.TrimEnd('\', '/'))) {
        throw "Refusing unsafe cache path: $full"
    }
    if (-not [string]::IsNullOrWhiteSpace($CargoTargetDir)) {
        $ctFull = [System.IO.Path]::GetFullPath($CargoTargetDir)
        if ((Test-PathSameOrUnder -Candidate $full -Root $ctFull) -or (Test-PathSameOrUnder -Candidate $ctFull -Root $full)) {
            throw "Refusing cache path overlapping CARGO_TARGET_DIR: $full"
        }
    }
    $exists = Test-Path -LiteralPath $full -PathType Container
    if ($OnlyIfExists -and -not $exists) { return }
    $stampPath = Join-Path $full '.repo_root'
    $needWipe = $false
    if ($exists) {
        if (Test-Path -LiteralPath $stampPath -PathType Leaf) {
            $prev = (Get-Content -LiteralPath $stampPath -Raw -Encoding UTF8).Trim()
            if ($prev -ine $repoFull) { $needWipe = $true }
        } else {
            $needWipe = $true
        }
    }
    if ($needWipe) {
        Remove-Item -LiteralPath $full -Recurse -Force
        Write-Output "CACHE_STAMP_WIPE=1 path=$full"
    }
    if (-not (Test-Path -LiteralPath $full -PathType Container)) {
        New-Item -ItemType Directory -Force -Path $full | Out-Null
    }
    [System.IO.File]::WriteAllText($stampPath, "$repoFull`n", (New-Object System.Text.UTF8Encoding($false)))
}

$EffectiveCargoTarget = if (-not [string]::IsNullOrWhiteSpace($env:CARGO_TARGET_DIR)) { $env:CARGO_TARGET_DIR } else { Join-Path $RustDir 'target' }
$PrecheckScratch = if (-not [string]::IsNullOrWhiteSpace($env:TPM_PRECHECK_SCRATCH)) { $env:TPM_PRECHECK_SCRATCH } else { Join-Path ([System.IO.Path]::GetTempPath()) 'tpm-precheck-scratch' }
Sync-RepoRootCacheStamp -CacheDir $PrecheckScratch -ExpectedRepoRoot $RepoRoot -CargoTargetDir $EffectiveCargoTarget
Sync-RepoRootCacheStamp -CacheDir (Join-Path $RepoRoot '.pytest_cache') -ExpectedRepoRoot $RepoRoot -CargoTargetDir $EffectiveCargoTarget -OnlyIfExists

# Gate 1: cargo fmt + cargo clippy
$fmtPassed = $false; $clippyPassed = $false; $fmtDetail = ''
if (Test-Path -LiteralPath (Join-Path $RustDir 'Cargo.toml') -PathType Leaf) {
    $fmtRes = Invoke-Native -FilePath 'cargo' -Arguments @('fmt', '--all', '--', '--check') -WorkingDir $RustDir
    $fmtPassed = ($fmtRes.ExitCode -eq 0)
    if (-not $fmtPassed) { $fmtDetail = ($fmtRes.Lines | Select-Object -First 20) -join '; ' }
    $clippyRes = Invoke-Native -FilePath 'cargo' -Arguments @('clippy', '--workspace', '--all-targets', '--locked', '--', '-D', 'warnings') -WorkingDir $RustDir
    $clippyPassed = ($clippyRes.ExitCode -eq 0)
    if (-not $clippyPassed) {
        $tail = ($clippyRes.Lines | Select-Object -Last 20) -join '; '
        $fmtDetail = if ([string]::IsNullOrEmpty($fmtDetail)) { $tail } else { "$fmtDetail | $tail" }
    }
} else {
    $fmtDetail = 'Missing rust/Cargo.toml'
}

# Gate 5: tpm-oracle unit tests + full-mode oracle_diff.py --all
$oraclePassed = $false; $oracleCount = 0; $oracleFixtures = 0; $oracleDiffs = 0; $oracleDetail = ''
if (Test-Path -LiteralPath (Join-Path (Join-Path $RustDir 'crates') (Join-Path 'tpm-oracle' 'Cargo.toml')) -PathType Leaf) {
    $orRes = Invoke-Native -FilePath 'cargo' -Arguments @('test', '-p', 'tpm-oracle', '--locked') -WorkingDir $RustDir
    foreach ($ln in $orRes.Lines) { if ($ln -match 'test result: ok\.\s+(\d+)\s+passed') { $oracleCount += [int]$Matches[1] } }
    if ($orRes.ExitCode -ne 0) {
        $oracleDetail = ($orRes.Lines | Select-Object -Last 20) -join '; '
    } elseif ($Mode -eq 'full') {
        $obRes = Invoke-Native -FilePath 'cargo' -Arguments @('build', '--release', '-p', 'tpm-oracle', '--locked') -WorkingDir $RustDir
        if ($obRes.ExitCode -ne 0) {
            $oracleDetail = 'oracle release build failed: ' + (($obRes.Lines | Select-Object -Last 15) -join '; ')
        } else {
            $targetBase = if (-not [string]::IsNullOrWhiteSpace($env:CARGO_TARGET_DIR)) { $env:CARGO_TARGET_DIR } else { Join-Path $RustDir 'target' }
            $oracleBin = Join-Path (Join-Path $targetBase 'release') 'tpm-oracle.exe'
            $odScript = Join-Path (Join-Path $RepoRoot 'scripts') 'oracle_diff.py'
            $odRes = Invoke-Native -FilePath $PyExe -Arguments @($odScript, '--all', '--oracle-bin', $oracleBin) -WorkingDir $RepoRoot
            foreach ($ln in $odRes.Lines) { if ($ln -match 'TOTAL:\s+(\d+)\s+fixtures,\s+(\d+)\s+diff') { $oracleFixtures = [int]$Matches[1]; $oracleDiffs = [int]$Matches[2] } }
            $oraclePassed = ($odRes.ExitCode -eq 0) -and ($oracleFixtures -ge 184) -and ($oracleDiffs -eq 0)
            $oracleDetail = if ($oraclePassed) { "unit=$oracleCount passed; oracle_diff=$oracleFixtures/$oracleFixtures $oracleDiffs diff" } else { "oracle_diff failed (exit=$($odRes.ExitCode), fixtures=$oracleFixtures, diff=$oracleDiffs): " + (($odRes.Lines | Select-Object -Last 10) -join '; ') }
        }
    } else {
        $oraclePassed = $true
        $oracleDetail = "unit=$oracleCount passed (oracle_diff runs in full mode)"
    }
} else {
    $oracleDetail = 'Missing rust/crates/tpm-oracle/Cargo.toml'
}

# Gate 6: release-win build + verify_release_gates.ps1 (full mode only)
$BinarySha256 = ''
if ($Mode -eq 'full') {
    $relPassed = $false; $relDetail = ''; $relSize = 0
    $buildRes = Invoke-Native -FilePath 'cargo' -Arguments @('build', '--profile', 'release-win', '-p', 'tpm-win', '--locked') -WorkingDir $RustDir
    if ($buildRes.ExitCode -ne 0) {
        $relDetail = ($buildRes.Lines | Select-Object -Last 20) -join '; '
    } else {
        $targetBase = if (-not [string]::IsNullOrWhiteSpace($env:CARGO_TARGET_DIR)) { $env:CARGO_TARGET_DIR } else { Join-Path $RustDir 'target' }
        $exePath = Join-Path (Join-Path $targetBase 'release-win') 'tpm-win.exe'
        if (-not (Test-Path -LiteralPath $exePath -PathType Leaf)) {
            $relDetail = "Missing release-win binary: $exePath"
        } else {
            $relSize = (Get-Item -LiteralPath $exePath).Length
            $BinarySha256 = (Get-FileHash -LiteralPath $exePath -Algorithm SHA256).Hash.ToLowerInvariant()
            $gateScript = Join-Path (Join-Path $RustDir 'scripts') 'verify_release_gates.ps1'
            $vgRes = Invoke-Native -FilePath 'powershell' -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $gateScript, '-ExePath', $exePath, '-MaxBytes', "$MaxBytes") -WorkingDir $RepoRoot
            $relPassed = ($relSize -le $MaxBytes) -and ($vgRes.ExitCode -eq 0)
            $relDetail = "bytes=$relSize (limit=$MaxBytes), verify_release_gates_exit=$($vgRes.ExitCode)"
        }
    }
    $relGate = [ordered]@{ passed = $relPassed; status = $(if ($relPassed) { 'passed' } else { 'failed' }); bytes = $relSize; detail = $relDetail }
} else {
    $relGate = [ordered]@{ passed = $null; status = 'skipped'; bytes = 0; detail = 'skipped in fast mode' }
}

$gatesIn = [ordered]@{
    fmt_clippy = [ordered]@{ passed = ($fmtPassed -and $clippyPassed); fmt_passed = $fmtPassed; clippy_passed = $clippyPassed; detail = $fmtDetail }
    oracle = [ordered]@{
        passed = $oraclePassed
        passed_count = $(if ($Mode -eq 'full') { $oracleFixtures } else { $oracleCount })
        unit_tests_passed = $oracleCount
        oracle_fixtures = $oracleFixtures
        oracle_diffs = $oracleDiffs
        detail = $oracleDetail
    }
    release_win = $relGate
}

$tmpIn = [System.IO.Path]::GetTempFileName()
try {
    [System.IO.File]::WriteAllText($tmpIn, ($gatesIn | ConvertTo-Json -Depth 6), (New-Object System.Text.UTF8Encoding($false)))
    $evalArgs = @($EvalScript, '--repo-root', $RepoRoot, '--policy', $PolicyPath, '--base-ref', $BaseRef, '--base-sha', $BaseSha, '--head-sha', $HeadSha, '--mode', $Mode, '--wave-scope', $WaveScope, '--receipt', $ReceiptPath, '--gates-in', $tmpIn)
    if (-not [string]::IsNullOrWhiteSpace($ExtraBlacklistArg)) { $evalArgs += @('--extra-blacklist', $ExtraBlacklistArg) }
    if (-not [string]::IsNullOrWhiteSpace($BinarySha256)) { $evalArgs += @('--binary-sha256', $BinarySha256) }
    & $PyExe @evalArgs
    exit $LASTEXITCODE
} finally {
    if (Test-Path -LiteralPath $tmpIn) { Remove-Item -LiteralPath $tmpIn -Force -ErrorAction SilentlyContinue }
}
