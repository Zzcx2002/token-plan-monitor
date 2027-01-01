# Unified deterministic precheck gate for TokenPlanMonitor (Windows PowerShell 5.1 compatible).
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/precheck.ps1 `
#     [-WaveScope <macos-m2|win|strict|dual-h1>] [--base <ref>] [--mode <fast|full>] [--blacklist <file|csv>] [--receipt <path>]

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch {}

# Parse CLI flags supporting `-Flag value`, `--flag value`, and `=` forms.
$BaseRef = 'origin/main'
$Mode = 'fast'
$WaveScope = 'macos-m2'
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
        { $_ -eq '-Base' -or $_ -eq '--base' } {
            if ($null -eq $val) {
                $i++
                if ($i -ge $args.Count) { [Console]::Error.WriteLine("Missing value for $key"); exit 1 }
                $val = [string]$args[$i]
            }
            $BaseRef = $val
        }
        { $_ -eq '-Mode' -or $_ -eq '--mode' } {
            if ($null -eq $val) {
                $i++
                if ($i -ge $args.Count) { [Console]::Error.WriteLine("Missing value for $key"); exit 1 }
                $val = [string]$args[$i]
            }
            $Mode = $val.ToLowerInvariant()
        }
        { $_ -eq '-WaveScope' -or $_ -eq '--wave-scope' } {
            if ($null -eq $val) {
                $i++
                if ($i -ge $args.Count) { [Console]::Error.WriteLine("Missing value for $key"); exit 1 }
                $val = [string]$args[$i]
            }
            $WaveScope = $val.ToLowerInvariant()
        }
        { $_ -eq '-Blacklist' -or $_ -eq '--blacklist' } {
            if ($null -eq $val) {
                $i++
                if ($i -ge $args.Count) { [Console]::Error.WriteLine("Missing value for $key"); exit 1 }
                $val = [string]$args[$i]
            }
            $ExtraBlacklistArg = $val
        }
        { $_ -eq '-Receipt' -or $_ -eq '--receipt' } {
            if ($null -eq $val) {
                $i++
                if ($i -ge $args.Count) { [Console]::Error.WriteLine("Missing value for $key"); exit 1 }
                $val = [string]$args[$i]
            }
            $ReceiptPath = $val
        }
        default {
            [Console]::Error.WriteLine("Unknown argument: $tok")
            exit 1
        }
    }
    $i++
}

if ($Mode -ne 'fast' -and $Mode -ne 'full') {
    [Console]::Error.WriteLine("Invalid --mode '$Mode' (expected 'fast' or 'full')")
    exit 1
}
if ($WaveScope -ne 'macos-m2' -and $WaveScope -ne 'win' -and $WaveScope -ne 'strict' -and $WaveScope -ne 'dual-h1') {
    [Console]::Error.WriteLine("Invalid -WaveScope '$WaveScope' (expected 'macos-m2', 'win', 'strict', or 'dual-h1')")
    exit 1
}

function Invoke-Native {
    param(
        [string]$FilePath,
        [string[]]$Arguments,
        [string]$WorkingDir = ''
    )
    $oldDir = Get-Location
    $oldEap = $ErrorActionPreference
    try {
        if (-not [string]::IsNullOrWhiteSpace($WorkingDir)) {
            Set-Location -LiteralPath $WorkingDir
        }
        $ErrorActionPreference = 'Continue'
        $callArgs = $Arguments
        if ($FilePath -eq 'git') {
            $callArgs = @('-c', 'core.quotepath=false') + $Arguments
        }
        $out = & $FilePath @callArgs 2>&1
        $code = $LASTEXITCODE
        $lines = @()
        if ($null -ne $out) {
            foreach ($item in $out) {
                $lines += [string]$item
            }
        }
        return [pscustomobject]@{ ExitCode = $code; Lines = $lines; Text = ($lines -join "`n") }
    } finally {
        $ErrorActionPreference = $oldEap
        Set-Location -LiteralPath $oldDir
    }
}

function Get-Sha256HexFromBytes {
    param([byte[]]$Bytes)
    $sha = [System.Security.Cryptography.SHA256]::Create()
    try {
        $hash = $sha.ComputeHash($Bytes)
        return (($hash | ForEach-Object { $_.ToString('x2') }) -join '')
    } finally {
        $sha.Dispose()
    }
}

function Test-BlacklistMatch {
    param(
        [string]$RelPath,
        [string[]]$Rules
    )
    $norm = $RelPath.Replace('\', '/')
    if ($norm.StartsWith('./')) { $norm = $norm.Substring(2) }
    foreach ($rule in $Rules) {
        $r = $rule.Trim().Replace('\', '/')
        if ([string]::IsNullOrWhiteSpace($r) -or $r.StartsWith('#')) { continue }
        if ($r.StartsWith('./')) { $r = $r.Substring(2) }
        if ($r.EndsWith('/**')) {
            $prefix = $r.Substring(0, $r.Length - 2)
            if ($norm.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)) { return $true }
        } elseif ($r.EndsWith('/')) {
            if ($norm.StartsWith($r, [System.StringComparison]::OrdinalIgnoreCase)) { return $true }
        } elseif ($r.Contains('*') -or $r.Contains('?')) {
            if ($norm -like $r) { return $true }
        } else {
            if ($norm.Equals($r, [System.StringComparison]::OrdinalIgnoreCase)) { return $true }
        }
    }
    return $false
}

function Test-BannedScanTarget {
    param([string]$RelPath)
    $norm = $RelPath.Replace('\', '/')
    if ($norm.StartsWith('./')) { $norm = $norm.Substring(2) }
    if ($norm -like 'scripts/precheck.*' -or $norm -like 'tests/*' -or $norm -like '*/tests/*') {
        return $false
    }
    if ($norm -like 'rust/crates/tpm-win/src/*.rs') {
        $leaf = [System.IO.Path]::GetFileName($norm)
        if ($leaf -eq 'tests.rs' -or $leaf -like '*_tests.rs' -or $leaf -like '*_test.rs') {
            return $false
        }
        return $true
    }
    if ($norm -like 'macos-app/Sources/*.swift') { return $true }
    if ($norm -like 'site/src/*') { return $true }
    if ($norm -like 'README*.md') { return $true }
    return $false
}

function Parse-AddedLinesFromDiff {
    param([string[]]$DiffLines)
    $hits = @()
    $currentFile = ''
    foreach ($line in $DiffLines) {
        if ($line.StartsWith('+++ b/')) {
            $currentFile = $line.Substring(6).Trim()
            continue
        }
        if ($line.StartsWith('+++ /dev/null')) {
            $currentFile = ''
            continue
        }
        if ($line.StartsWith('+') -and -not $line.StartsWith('+++')) {
            if (-not [string]::IsNullOrEmpty($currentFile)) {
                $hits += [pscustomobject]@{ File = $currentFile; Text = $line.Substring(1) }
            }
        }
    }
    return $hits
}

# Resolve git repository root from current working directory (supports isolated temp repos).
$topRes = Invoke-Native -FilePath 'git' -Arguments @('rev-parse', '--show-toplevel')
if ($topRes.ExitCode -ne 0 -or $topRes.Lines.Count -eq 0) {
    [Console]::Error.WriteLine('Failed to resolve git repository root')
    exit 1
}
$RepoRoot = [System.IO.Path]::GetFullPath($topRes.Lines[0].Trim())
$RustDir = Join-Path $RepoRoot 'rust'

$baseRes = Invoke-Native -FilePath 'git' -Arguments @('rev-parse', '--verify', "$BaseRef^{commit}") -WorkingDir $RepoRoot
if ($baseRes.ExitCode -ne 0 -or $baseRes.Lines.Count -eq 0) {
    [Console]::Error.WriteLine("Failed to resolve --base ref '$BaseRef'")
    exit 1
}
$BaseSha = $baseRes.Lines[0].Trim()

$headRes = Invoke-Native -FilePath 'git' -Arguments @('rev-parse', 'HEAD') -WorkingDir $RepoRoot
if ($headRes.ExitCode -ne 0 -or $headRes.Lines.Count -eq 0) {
    [Console]::Error.WriteLine('Failed to resolve HEAD commit')
    exit 1
}
$HeadSha = $headRes.Lines[0].Trim()

if ([string]::IsNullOrWhiteSpace($ReceiptPath)) {
    if (-not [string]::IsNullOrWhiteSpace($env:CARGO_TARGET_DIR)) {
        $ReceiptPath = Join-Path $env:CARGO_TARGET_DIR 'precheck_receipt.json'
    } else {
        $ReceiptPath = Join-Path $RepoRoot 'rust\target\precheck_receipt.json'
    }
}
$ReceiptPath = [System.IO.Path]::GetFullPath($ReceiptPath)

# Enforce headless test guardrails.
$env:TPM_TEST_NO_ACTIVATE = '1'
$env:TPM_NO_TRAY = '1'

# Permanent Wave R12A protected blacklist.
$BlacklistRules = @(
    'rust/Cargo.toml',
    'rust/Cargo.lock',
    'rust/.cargo/config.toml',
    'rust/crates/tpm-core/Cargo.toml',
    'rust/crates/tpm-win/Cargo.toml',
    'rust/crates/tpm-ffi/Cargo.toml',
    'rust/crates/tpm-core/src/vault/slots.rs',
    'rust/crates/tpm-core/src/ledger/ddl.rs',
    'rust/crates/tpm-core/src/agent/grouping_format.rs',
    'rust/crates/tpm-core/src/agent/grouping.rs',
    'rust/crates/tpm-core/src/presentation/agent_labels.rs',
    'rust/crates/tpm-oracle/**',
    'rust/scripts/verify_release_gates.ps1',
    'site/**',
    'README*.md',
    'docs/**',
    'src/**',
    'assets/brand_icons/**',
    'assets/design-tokens.json',
    'assets/app.*',
    '.github/workflows/pages.yml',
    '.github/workflows/release.yml'
)

switch ($WaveScope) {
    'macos-m2' {
        $BlacklistRules += 'rust/crates/tpm-core/src/schema/config.rs'
        $BlacklistRules += 'rust/crates/tpm-core/src/vault/slots_hookup.rs'
        $BlacklistRules += 'rust/crates/tpm-win/**'
    }
    'win' {
        $BlacklistRules += 'rust/crates/tpm-core/src/schema/config.rs'
        $BlacklistRules += 'rust/crates/tpm-core/src/vault/slots_hookup.rs'
        $BlacklistRules += 'macos-app/**'
    }
    'strict' {
        $BlacklistRules += 'rust/crates/tpm-core/src/schema/config.rs'
        $BlacklistRules += 'rust/crates/tpm-core/src/vault/slots_hookup.rs'
        $BlacklistRules += 'macos-app/**'
        $BlacklistRules += 'rust/crates/tpm-win/**'
    }
    'dual-h1' {
        $BlacklistRules += 'assets/**'
    }
}

$ExtraBlacklistRules = @()
if (-not [string]::IsNullOrWhiteSpace($ExtraBlacklistArg)) {
    if (Test-Path -LiteralPath $ExtraBlacklistArg -PathType Leaf) {
        $extraLines = [System.IO.File]::ReadAllLines($ExtraBlacklistArg)
        foreach ($el in $extraLines) {
            $t = $el.Trim()
            if (-not [string]::IsNullOrWhiteSpace($t) -and -not $t.StartsWith('#')) {
                $ExtraBlacklistRules += $t
                $BlacklistRules += $t
            }
        }
    } else {
        foreach ($part in $ExtraBlacklistArg.Split(',')) {
            $t = $part.Trim()
            if (-not [string]::IsNullOrWhiteSpace($t)) {
                $ExtraBlacklistRules += $t
                $BlacklistRules += $t
            }
        }
    }
}

$Gates = [ordered]@{}

# Gate 1: cargo fmt + cargo clippy
$fmtPassed = $false
$clippyPassed = $false
$fmtDetail = ''
if (Test-Path -LiteralPath (Join-Path $RustDir 'Cargo.toml') -PathType Leaf) {
    $fmtRes = Invoke-Native -FilePath 'cargo' -Arguments @('fmt', '--all', '--', '--check') -WorkingDir $RustDir
    $fmtPassed = ($fmtRes.ExitCode -eq 0)
    if (-not $fmtPassed) {
        $fmtDetail = ($fmtRes.Lines | Select-Object -First 20) -join '; '
    }
    $clippyRes = Invoke-Native -FilePath 'cargo' -Arguments @('clippy', '--workspace', '--all-targets', '--locked', '--', '-D', 'warnings') -WorkingDir $RustDir
    $clippyPassed = ($clippyRes.ExitCode -eq 0)
    if (-not $clippyPassed) {
        $tail = ($clippyRes.Lines | Select-Object -Last 20) -join '; '
        if ([string]::IsNullOrEmpty($fmtDetail)) { $fmtDetail = $tail } else { $fmtDetail = "$fmtDetail | $tail" }
    }
} else {
    $fmtDetail = 'Missing rust/Cargo.toml'
}
$Gates['fmt_clippy'] = [ordered]@{
    passed = ($fmtPassed -and $clippyPassed)
    fmt_passed = $fmtPassed
    clippy_passed = $clippyPassed
    detail = $fmtDetail
}

# Gate 2: Dual-tier LOC scan (<= 600 default, <= 3 files in 601..=2000, 0 files > 2000)
$Over600 = @()
$Over2000 = @()
$RustOver600Count = 0
$SwiftOver600Count = 0
$ScannedRust = 0
$ScannedSwift = 0

$CratesDir = Join-Path $RepoRoot 'rust\crates'
if (Test-Path -LiteralPath $CratesDir -PathType Container) {
    $rsFiles = Get-ChildItem -LiteralPath $CratesDir -Recurse -Filter '*.rs' -File
    foreach ($f in $rsFiles) {
        $ScannedRust++
        $count = [System.IO.File]::ReadAllLines($f.FullName).Length
        $rel = $f.FullName.Substring($RepoRoot.Length).TrimStart('\', '/').Replace('\', '/')
        if ($count -gt 2000) {
            $RustOver600Count++
            $Over2000 += [ordered]@{ path = $rel; lines = $count }
        } elseif ($count -gt 600) {
            $RustOver600Count++
            $Over600 += [ordered]@{ path = $rel; lines = $count }
        }
    }
}

$SwiftDir = Join-Path $RepoRoot 'macos-app\Sources'
if (Test-Path -LiteralPath $SwiftDir -PathType Container) {
    $swFiles = Get-ChildItem -LiteralPath $SwiftDir -Recurse -Filter '*.swift' -File
    foreach ($f in $swFiles) {
        $ScannedSwift++
        $count = [System.IO.File]::ReadAllLines($f.FullName).Length
        $rel = $f.FullName.Substring($RepoRoot.Length).TrimStart('\', '/').Replace('\', '/')
        if ($count -gt 2000) {
            $SwiftOver600Count++
            $Over2000 += [ordered]@{ path = $rel; lines = $count }
        } elseif ($count -gt 600) {
            $SwiftOver600Count++
            $Over600 += [ordered]@{ path = $rel; lines = $count }
        }
    }
}

$TotalOver600 = $RustOver600Count + $SwiftOver600Count
$locPassed = ($TotalOver600 -le 3) -and ($Over2000.Count -eq 0)
$LocSummary = [ordered]@{
    scanned_rust = $ScannedRust
    scanned_swift = $ScannedSwift
    rust_over_600 = $RustOver600Count
    swift_over_600 = $SwiftOver600Count
    total_over_600 = $TotalOver600
    over_2000_count = $Over2000.Count
    over_600 = @($Over600)
    over_2000 = @($Over2000)
}
$Gates['loc'] = [ordered]@{
    passed = $locPassed
    total_over_600 = $TotalOver600
    over_2000_count = $Over2000.Count
    detail = if ($locPassed) { "total_over_600=$TotalOver600 (<=3), over_2000=0" } else { "LOC gate failed: total_over_600=$TotalOver600, over_2000=$($Over2000.Count)" }
}

# Gate 3: Blacklist 0 diff across <base>...HEAD and working tree / index / untracked.
# Fail-closed --name-status inspection; ALL assets/brand_icons/** changes are strictly blocked.
function Add-ObservedStatus {
    param(
        [hashtable]$Map,
        [System.Collections.Generic.HashSet[string]]$Changed,
        [string]$RawPath,
        [string]$StatusCode
    )
    $norm = $RawPath.Trim().Trim('"').Replace('\', '/')
    if ($norm.StartsWith('./')) { $norm = $norm.Substring(2) }
    if ([string]::IsNullOrWhiteSpace($norm)) { return }
    [void]$Changed.Add($norm)
    if (-not $Map.ContainsKey($norm)) {
        $Map[$norm] = New-Object 'System.Collections.Generic.List[string]'
    }
    $Map[$norm].Add($StatusCode)
}

$ChangedSet = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::Ordinal)
$StatusMap = @{}
foreach ($diffArgs in @(
    @('diff', '-M', '-C', '-C', '--name-status', "$BaseSha...HEAD"),
    @('diff', '-M', '-C', '-C', '--name-status'),
    @('diff', '-M', '-C', '-C', '--cached', '--name-status')
)) {
    $dRes = Invoke-Native -FilePath 'git' -Arguments $diffArgs -WorkingDir $RepoRoot
    foreach ($ln in $dRes.Lines) {
        if ([string]::IsNullOrWhiteSpace($ln)) { continue }
        $cols = $ln -split "`t"
        if ($cols.Count -lt 2) { continue }
        $st = $cols[0].Trim()
        if ($st.StartsWith('R') -and $cols.Count -ge 3) {
            Add-ObservedStatus -Map $StatusMap -Changed $ChangedSet -RawPath $cols[1] -StatusCode $st
            Add-ObservedStatus -Map $StatusMap -Changed $ChangedSet -RawPath $cols[2] -StatusCode $st
        } elseif ($st.StartsWith('C') -and $cols.Count -ge 3) {
            Add-ObservedStatus -Map $StatusMap -Changed $ChangedSet -RawPath $cols[2] -StatusCode $st
        } else {
            Add-ObservedStatus -Map $StatusMap -Changed $ChangedSet -RawPath $cols[1] -StatusCode $st
        }
    }
}
$stRes = Invoke-Native -FilePath 'git' -Arguments @('status', '--porcelain', '-uall') -WorkingDir $RepoRoot
foreach ($ln in $stRes.Lines) {
    if ($ln.Length -lt 4) { continue }
    $xy = $ln.Substring(0, 2)
    $rest = $ln.Substring(3).Trim()
    if ($xy -eq '??') {
        Add-ObservedStatus -Map $StatusMap -Changed $ChangedSet -RawPath $rest -StatusCode '??'
    } elseif ($rest.Contains(' -> ')) {
        foreach ($side in ($rest -split ' -> ')) {
            Add-ObservedStatus -Map $StatusMap -Changed $ChangedSet -RawPath $side -StatusCode $xy.Trim()
        }
    } else {
        Add-ObservedStatus -Map $StatusMap -Changed $ChangedSet -RawPath $rest -StatusCode $xy.Trim()
    }
}
$ChangedFiles = @($ChangedSet | Sort-Object)
$BlacklistHits = @()
$ExemptedBrandIcons = @()
$ChangedPngs = @()
foreach ($cf in $ChangedFiles) {
    if ($cf.EndsWith('.png', [System.StringComparison]::OrdinalIgnoreCase)) {
        $ChangedPngs += $cf
    }
    if (-not (Test-BlacklistMatch -RelPath $cf -Rules $BlacklistRules)) {
        continue
    }
    $BlacklistHits += $cf
}
$blacklistPassed = ($BlacklistHits.Count -eq 0)
$blDetail = if ($blacklistPassed) {
    "0 blacklist hits (wave_scope=$WaveScope)"
} else {
    "Blacklist touched: $($BlacklistHits -join ', ')"
}
$Gates['blacklist'] = [ordered]@{
    passed = $blacklistPassed
    wave_scope = $WaveScope
    changed_count = $ChangedFiles.Count
    hits = @($BlacklistHits)
    exempted_brand_icons = @($ExemptedBrandIcons)
    detail = $blDetail
}

# Gate 4: UI visible-text banned-term scan (dynamic patterns; zero banned literals in source)
$PatArrow = [string][char]0x2192
$PatFourthCat = ([string][char]0x7F13) + ([string][char]0x5B58) + ([string][char]0x5199)
$PatOc = '\b' + [char]0x4F + [char]0x43 + '\b'
$BannedRegex = [regex]("($([regex]::Escape($PatArrow))|$([regex]::Escape($PatFourthCat))|$PatOc)")

$AddedEntries = @()
foreach ($dArgs in @(
    @('diff', '-U0', "$BaseSha...HEAD"),
    @('diff', '-U0'),
    @('diff', '--cached', '-U0')
)) {
    $uRes = Invoke-Native -FilePath 'git' -Arguments $dArgs -WorkingDir $RepoRoot
    $AddedEntries += Parse-AddedLinesFromDiff -DiffLines $uRes.Lines
}
$untrackedRes = Invoke-Native -FilePath 'git' -Arguments @('ls-files', '--others', '--exclude-standard') -WorkingDir $RepoRoot
foreach ($uf in $untrackedRes.Lines) {
    $rel = $uf.Trim().Replace('\', '/')
    if ([string]::IsNullOrWhiteSpace($rel) -or -not (Test-BannedScanTarget -RelPath $rel)) { continue }
    $full = Join-Path $RepoRoot $rel
    if (Test-Path -LiteralPath $full -PathType Leaf) {
        foreach ($ln in [System.IO.File]::ReadAllLines($full)) {
            $AddedEntries += [pscustomobject]@{ File = $rel; Text = $ln }
        }
    }
}

$BannedHits = @()
foreach ($entry in $AddedEntries) {
    if (-not (Test-BannedScanTarget -RelPath $entry.File)) { continue }
    $trimmed = $entry.Text.TrimStart()
    if ($trimmed.StartsWith('//')) { continue }
    if ($BannedRegex.IsMatch($entry.Text)) {
        $preview = if ($entry.Text.Length -gt 80) { $entry.Text.Substring(0, 80) } else { $entry.Text }
        $BannedHits += "$($entry.File): $preview"
    }
}
$bannedPassed = ($BannedHits.Count -eq 0)
$Gates['banned_terms'] = [ordered]@{
    passed = $bannedPassed
    hits = @($BannedHits | Select-Object -First 20)
    detail = if ($bannedPassed) { '0 banned-term hits' } else { "Found $($BannedHits.Count) banned-term hit(s)" }
}

# Gate 5: tpm-oracle unit tests + full-mode oracle_diff.py --all (184/184 0 diff)
$oraclePassed = $false
$oracleCount = 0
$oracleFixtures = 0
$oracleDiffs = 0
$oracleDetail = ''
if (Test-Path -LiteralPath (Join-Path $RustDir 'crates\tpm-oracle\Cargo.toml') -PathType Leaf) {
    $orRes = Invoke-Native -FilePath 'cargo' -Arguments @('test', '-p', 'tpm-oracle', '--locked') -WorkingDir $RustDir
    $oracleUnitOk = ($orRes.ExitCode -eq 0)
    foreach ($ln in $orRes.Lines) {
        if ($ln -match 'test result: ok\.\s+(\d+)\s+passed') {
            $oracleCount += [int]$Matches[1]
        }
    }
    if (-not $oracleUnitOk) {
        $oracleDetail = ($orRes.Lines | Select-Object -Last 20) -join '; '
    } elseif ($Mode -eq 'full') {
        $obRes = Invoke-Native -FilePath 'cargo' -Arguments @('build', '--release', '-p', 'tpm-oracle', '--locked') -WorkingDir $RustDir
        if ($obRes.ExitCode -ne 0) {
            $oracleDetail = 'oracle release build failed: ' + (($obRes.Lines | Select-Object -Last 15) -join '; ')
        } else {
            $targetBase = if (-not [string]::IsNullOrWhiteSpace($env:CARGO_TARGET_DIR)) { $env:CARGO_TARGET_DIR } else { Join-Path $RustDir 'target' }
            $oracleBin = Join-Path $targetBase 'release\tpm-oracle.exe'
            $pyExe = Join-Path $RepoRoot '.venv\Scripts\python.exe'
            if (-not (Test-Path -LiteralPath $pyExe -PathType Leaf)) {
                $altPy = 'E:\token-plan-monitor\.venv\Scripts\python.exe'
                $pyExe = if (Test-Path -LiteralPath $altPy -PathType Leaf) { $altPy } else { 'python' }
            }
            $odScript = Join-Path $RepoRoot 'scripts\oracle_diff.py'
            $odRes = Invoke-Native -FilePath $pyExe -Arguments @($odScript, '--all', '--oracle-bin', $oracleBin) -WorkingDir $RepoRoot
            foreach ($ln in $odRes.Lines) {
                if ($ln -match 'TOTAL:\s+(\d+)\s+fixtures,\s+(\d+)\s+diff') {
                    $oracleFixtures = [int]$Matches[1]
                    $oracleDiffs = [int]$Matches[2]
                }
            }
            $oraclePassed = ($odRes.ExitCode -eq 0) -and ($oracleFixtures -ge 184) -and ($oracleDiffs -eq 0)
            if ($oraclePassed) {
                $oracleDetail = "unit=$oracleCount passed; oracle_diff=$oracleFixtures/$oracleFixtures $oracleDiffs diff"
            } else {
                $oracleDetail = "oracle_diff failed (exit=$($odRes.ExitCode), fixtures=$oracleFixtures, diff=$oracleDiffs): " + (($odRes.Lines | Select-Object -Last 10) -join '; ')
            }
        }
    } else {
        $oraclePassed = $true
        $oracleDetail = "unit=$oracleCount passed (oracle_diff runs in full mode)"
    }
} else {
    $oracleDetail = 'Missing rust/crates/tpm-oracle/Cargo.toml'
}
$Gates['oracle'] = [ordered]@{
    passed = $oraclePassed
    passed_count = if ($Mode -eq 'full') { $oracleFixtures } else { $oracleCount }
    unit_tests_passed = $oracleCount
    oracle_fixtures = $oracleFixtures
    oracle_diffs = $oracleDiffs
    detail = $oracleDetail
}

# Gate 6: release-win build + verify_release_gates.ps1 (full mode only)
$BinarySha256 = $null
if ($Mode -eq 'full') {
    $relPassed = $false
    $relDetail = ''
    $relSize = 0
    $MaxBytes = 6134169
    $buildRes = Invoke-Native -FilePath 'cargo' -Arguments @('build', '--profile', 'release-win', '-p', 'tpm-win', '--locked') -WorkingDir $RustDir
    if ($buildRes.ExitCode -ne 0) {
        $relDetail = ($buildRes.Lines | Select-Object -Last 20) -join '; '
    } else {
        $targetBase = if (-not [string]::IsNullOrWhiteSpace($env:CARGO_TARGET_DIR)) { $env:CARGO_TARGET_DIR } else { Join-Path $RustDir 'target' }
        $exePath = Join-Path $targetBase 'release-win\tpm-win.exe'
        if (-not (Test-Path -LiteralPath $exePath -PathType Leaf)) {
            $relDetail = "Missing release-win binary: $exePath"
        } else {
            $relSize = (Get-Item -LiteralPath $exePath).Length
            $BinarySha256 = Get-Sha256HexFromBytes -Bytes ([System.IO.File]::ReadAllBytes($exePath))
            $gateScript = Join-Path $RustDir 'scripts\verify_release_gates.ps1'
            $vgRes = Invoke-Native -FilePath 'powershell' -Arguments @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $gateScript, '-ExePath', $exePath, '-MaxBytes', "$MaxBytes") -WorkingDir $RepoRoot
            $sizeOk = ($relSize -le $MaxBytes)
            $relPassed = $sizeOk -and ($vgRes.ExitCode -eq 0)
            $relDetail = "bytes=$relSize (limit=$MaxBytes), verify_release_gates_exit=$($vgRes.ExitCode)"
        }
    }
    $Gates['release_win'] = [ordered]@{
        passed = $relPassed
        status = if ($relPassed) { 'passed' } else { 'failed' }
        bytes = $relSize
        detail = $relDetail
    }
} else {
    $Gates['release_win'] = [ordered]@{
        passed = $true
        status = 'skipped'
        bytes = 0
        detail = 'skipped in fast mode'
    }
}

$OverallPassed = $true
foreach ($k in $Gates.Keys) {
    if (-not $Gates[$k].passed) {
        $OverallPassed = $false
        break
    }
}

$ReceiptBody = [ordered]@{
    base_ref = $BaseRef
    base_sha = $BaseSha
    head_sha = $HeadSha
    mode = $Mode
    wave_scope = $WaveScope
    overall_passed = $OverallPassed
    gates = $Gates
    loc = $LocSummary
    changed_pngs = @($ChangedPngs)
    exempted_brand_icons = @($ExemptedBrandIcons)
    binary_sha256 = $BinarySha256
}

$CanonicalJson = $ReceiptBody | ConvertTo-Json -Depth 10 -Compress
$ReceiptSha256 = Get-Sha256HexFromBytes -Bytes ([System.Text.Encoding]::UTF8.GetBytes($CanonicalJson))
$ReceiptBody['receipt_sha256'] = $ReceiptSha256

$ReceiptDir = Split-Path -Parent $ReceiptPath
if (-not [string]::IsNullOrWhiteSpace($ReceiptDir) -and -not (Test-Path -LiteralPath $ReceiptDir)) {
    New-Item -ItemType Directory -Path $ReceiptDir -Force | Out-Null
}
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText($ReceiptPath, ($ReceiptBody | ConvertTo-Json -Depth 10), $Utf8NoBom)

Write-Host "PRECHECK overall_passed=$OverallPassed mode=$Mode wave_scope=$WaveScope exempted_brand_icons=$($ExemptedBrandIcons.Count) receipt=$ReceiptPath receipt_sha256=$ReceiptSha256"
if ($OverallPassed) {
    exit 0
}
exit 1
