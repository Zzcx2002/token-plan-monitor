[CmdletBinding()]
param(
    [string]$OutDir = "",
    [switch]$SkipBuild,
    [switch]$SkipVault
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$rustDir = Split-Path -Parent $scriptDir
$repoRoot = Split-Path -Parent $rustDir

if (-not $OutDir) {
    $OutDir = Join-Path $rustDir "target\staged"
}

$env:RUSTUP_HOME = "E:\.rustup"
$env:CARGO_HOME = "E:\.cargo"
$env:PATH = "E:\.cargo\bin;$env:PATH"

$releaseExe = Join-Path $rustDir "target\release-win\tpm-win.exe"
$maxBytes = 6134169

if (-not $SkipBuild) {
    Push-Location $rustDir
    try {
        & cargo build --profile release-win -p tpm-win
        if ($LASTEXITCODE -ne 0) {
            throw "cargo build --profile release-win -p tpm-win failed (exit $LASTEXITCODE)"
        }
    }
    finally {
        Pop-Location
    }
}

if (-not (Test-Path -LiteralPath $releaseExe -PathType Leaf)) {
    throw "Release binary not found: $releaseExe"
}

$fileInfo = Get-Item -LiteralPath $releaseExe
if ($fileInfo.Length -gt $maxBytes) {
    throw "Release binary exceeds 5.85 MiB soft cap ($maxBytes bytes; hard cap 6291456): $($fileInfo.Length) bytes"
}

# Locate dumpbin.exe
$dumpbin = $null
$cmd = Get-Command dumpbin.exe -ErrorAction SilentlyContinue
if ($cmd) {
    $dumpbin = $cmd.Source
}
else {
    $candidates = @(
        Get-ChildItem -Path "C:\Program Files (x86)\Microsoft Visual Studio" -Filter "dumpbin.exe" -Recurse -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match "\\Hostx64\\x64\\dumpbin\.exe$" }
        Get-ChildItem -Path "C:\Program Files\Microsoft Visual Studio" -Filter "dumpbin.exe" -Recurse -ErrorAction SilentlyContinue |
            Where-Object { $_.FullName -match "\\Hostx64\\x64\\dumpbin\.exe$" }
    )
    if ($candidates.Count -gt 0) {
        $dumpbin = ($candidates | Sort-Object FullName -Descending | Select-Object -First 1).FullName
    }
}
if (-not $dumpbin) {
    throw "dumpbin.exe not found; cannot audit static PE imports"
}

$dumpOut = (& $dumpbin /DEPENDENTS $releaseExe 2>&1) -join "`n"
if ($LASTEXITCODE -ne 0) {
    throw "dumpbin /DEPENDENTS failed: $dumpOut"
}

$forbiddenPatterns = @(
    "VCRUNTIME140\.dll",
    "VCRUNTIME140_1\.dll",
    "MSVCP140\.dll",
    "api-ms-win-crt-",
    "dwrite\.dll",
    "d2d1\.dll",
    "d3d11\.dll",
    "d3d12\.dll",
    "dxgi\.dll",
    "opengl32\.dll",
    "vulkan-1\.dll",
    "dwmapi\.dll",
    "shell32\.dll",
    "comctl32\.dll",
    "uxtheme\.dll",
    "gdiplus\.dll",
    "libssl",
    "libcrypto",
    "libgcc",
    "libstdc\+\+",
    "libwinpthread",
    "aws_lc",
    "aws-lc"
)

$imports = @()
$inSummary = $false
foreach ($line in ($dumpOut -split "`r?`n")) {
    $t = $line.Trim()
    if ($t -match "^Image has the following dependencies:") {
        $inSummary = $true
        continue
    }
    if ($inSummary) {
        if ($t -eq "" -and $imports.Count -gt 0) {
            break
        }
        if ($t -match "\.dll$") {
            $imports += $t
        }
    }
}

foreach ($dll in $imports) {
    foreach ($pat in $forbiddenPatterns) {
        if ($dll -imatch $pat) {
            throw "Forbidden static PE import detected: $dll (matched $pat)"
        }
    }
}

# Stage TokenPlanMonitor.exe and verify --self-check and agent-hook.
New-Item -ItemType Directory -Path $OutDir -Force | Out-Null
$stagedExe = Join-Path $OutDir "TokenPlanMonitor.exe"
Copy-Item -LiteralPath $releaseExe -Destination $stagedExe -Force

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

$prevDataDir = $env:TOKEN_PLAN_MONITOR_DATA_DIR
$probeDataDir = Join-Path $env:TEMP ("tpm-build-probe-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $probeDataDir -Force | Out-Null
try {
    $env:TOKEN_PLAN_MONITOR_DATA_DIR = $probeDataDir

    $selfCheckArgs = @("--self-check")
    if ($SkipVault) {
        $selfCheckArgs += "--skip-vault"
    }
    $scSw = [Diagnostics.Stopwatch]::StartNew()
    $scRes = Invoke-GuiCli -ExePath $stagedExe -ArgList $selfCheckArgs
    $scSw.Stop()
    $scExit = $scRes.ExitCode
    $scOut = $scRes.StdOut
    if ($scExit -ne 0) {
        throw "staged --self-check failed (exit $scExit): $scOut $($scRes.StdErr)"
    }
    $scJson = $scOut.Trim() | ConvertFrom-Json
    if (-not $scJson.ok) {
        throw "staged --self-check returned ok=false: $scOut"
    }

    # Verify agent-hook contract: {}\n, exit 0, < 15 ms (warm run after OS loader cache).
    $null = Invoke-GuiCli -ExePath $stagedExe -ArgList @("agent-hook", "--agent", "antigravity") -StdinText "{}"
    $hookSw = [Diagnostics.Stopwatch]::StartNew()
    $hookRes = Invoke-GuiCli -ExePath $stagedExe -ArgList @("agent-hook", "--agent", "antigravity") -StdinText "{}"
    $hookSw.Stop()
    $hookExit = $hookRes.ExitCode
    $hookOut = $hookRes.StdOut
    if ($hookExit -ne 0) {
        throw "staged agent-hook failed (exit $hookExit): $hookOut $($hookRes.StdErr)"
    }
    if ($hookOut.Trim() -ne "{}") {
        throw "staged agent-hook unexpected stdout: '$hookOut'"
    }
    $hookMs = [math]::Round($hookSw.Elapsed.TotalMilliseconds, 2)
    if ($hookMs -ge 15.0) {
        Write-Warning "agent-hook elapsed ${hookMs} ms (target < 15 ms)"
    }
}
finally {
    if ($null -eq $prevDataDir) {
        Remove-Item Env:TOKEN_PLAN_MONITOR_DATA_DIR -ErrorAction SilentlyContinue
    }
    else {
        $env:TOKEN_PLAN_MONITOR_DATA_DIR = $prevDataDir
    }
    Remove-Item -LiteralPath $probeDataDir -Recurse -Force -ErrorAction SilentlyContinue
}

$hash = (Get-FileHash -LiteralPath $stagedExe -Algorithm SHA256).Hash.ToLowerInvariant()
$gitSha = (& git -C $repoRoot rev-parse HEAD 2>$null)
if (-not $gitSha) {
    $gitSha = "unknown"
}
else {
    $gitSha = $gitSha.Trim()
}

$manifest = [ordered]@{
    artifact          = "TokenPlanMonitor.exe"
    staged_path       = (Resolve-Path -LiteralPath $stagedExe).Path
    source_path       = (Resolve-Path -LiteralPath $releaseExe).Path
    sha256            = $hash
    bytes             = [int64]$fileInfo.Length
    size_mb           = [math]::Round($fileInfo.Length / 1MB, 3)
    git_sha           = $gitSha
    built_at_utc      = [DateTime]::UtcNow.ToString("o")
    static_imports    = $imports
    self_check_ms     = [math]::Round($scSw.Elapsed.TotalMilliseconds, 2)
    agent_hook_ms     = $hookMs
    agent_hook_exit   = $hookExit
    abi_version       = [int]$scJson.abi_version
    version           = [string]$scJson.version
}

$manifestPath = Join-Path $OutDir "release_manifest.json"
$manifest | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $manifestPath -Encoding UTF8

# Also return compact JSON summary on stdout.
$manifest | ConvertTo-Json -Depth 5
