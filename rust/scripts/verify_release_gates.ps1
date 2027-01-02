[CmdletBinding()]
param(
    [string]$ExePath = "",
    [int64]$MaxBytes = 6134169,
    [switch]$SkipLogSmoke
)

$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RustDir = Split-Path -Parent $ScriptDir
if ([string]::IsNullOrWhiteSpace($ExePath)) {
    $ExePath = Join-Path $RustDir "target\release-win\tpm-win.exe"
}
$ResolvedExe = [System.IO.Path]::GetFullPath($ExePath)

$Results = [ordered]@{
    exe_path = $ResolvedExe
    max_bytes = $MaxBytes
    hard_max_bytes = 6291456
    bytes = 0
    file_version = $null
    pe_subsystem = $null
    banned_dlls = @()
    hook_exit_code = $null
    hook_hex = ""
    hook_warm_ms = $null
    self_check_exit = $null
    self_check_ok = $false
    log_smoke = "skipped"
    failures = @()
    ok = $false
}

function Add-Failure([string]$Message) {
    $Results.failures += $Message
}

# 1. File exists & size budget (< 6.000 MiB default).
if (-not (Test-Path -LiteralPath $ResolvedExe -PathType Leaf)) {
    Add-Failure "Executable not found: $ResolvedExe"
    $Results | ConvertTo-Json -Depth 5
    exit 1
}

$FileBytes = (Get-Item -LiteralPath $ResolvedExe).Length
$Results.bytes = $FileBytes
if ($FileBytes -gt $MaxBytes) {
    Add-Failure "Binary size $FileBytes exceeds MaxBytes $MaxBytes"
}

$CargoTomlPath = Join-Path $RustDir "Cargo.toml"
$ExpectedFileVersion = $null
if (-not (Test-Path -LiteralPath $CargoTomlPath -PathType Leaf)) {
    Add-Failure "Missing workspace Cargo.toml: $CargoTomlPath"
} else {
    $InWorkspacePackage = $false
    $CargoVersion = $null
    foreach ($Line in (Get-Content -LiteralPath $CargoTomlPath -Encoding UTF8)) {
        $Trimmed = $Line.Trim()
        if ($Trimmed -match '^\[([^\]]+)\]\s*(?:#.*)?$') {
            $InWorkspacePackage = ($Matches[1].Trim() -eq 'workspace.package')
            continue
        }
        if ($InWorkspacePackage -and $Trimmed -match '^version\s*=\s*"([^"]+)"\s*(?:#.*)?$') {
            $CargoVersion = $Matches[1].Trim()
            break
        }
    }
    if ([string]::IsNullOrWhiteSpace($CargoVersion)) {
        Add-Failure "Failed to parse [workspace.package] version from $CargoTomlPath"
    } elseif ($CargoVersion -notmatch '^\d+\.\d+\.\d+$') {
        Add-Failure "Invalid semver [workspace.package] version '$CargoVersion' in $CargoTomlPath"
    } else {
        $ExpectedFileVersion = "$CargoVersion.0"
    }
}

$FileVersion = (Get-Item -LiteralPath $ResolvedExe).VersionInfo.FileVersion
$Results.file_version = $FileVersion
if ($null -ne $ExpectedFileVersion -and $FileVersion -ne $ExpectedFileVersion) {
    Add-Failure "Expected FileVersion '$ExpectedFileVersion', got '$FileVersion'"
}

# 2. PE Subsystem == 2 (WINDOWS_GUI).
$RawBytes = [System.IO.File]::ReadAllBytes($ResolvedExe)
if ($RawBytes.Length -lt 0x40 -or $RawBytes[0] -ne 0x4D -or $RawBytes[1] -ne 0x5A) {
    Add-Failure "Invalid DOS MZ header"
} else {
    $PeOffset = [System.BitConverter]::ToInt32($RawBytes, 0x3C)
    if ($PeOffset + 24 + 70 -gt $RawBytes.Length) {
        Add-Failure "Truncated PE header"
    } else {
        $PeSig = [System.BitConverter]::ToUInt32($RawBytes, $PeOffset)
        if ($PeSig -ne 0x00004550) {
            Add-Failure "Invalid PE signature"
        } else {
            $OptOffset = $PeOffset + 24
            $Subsystem = [System.BitConverter]::ToUInt16($RawBytes, $OptOffset + 68)
            $Results.pe_subsystem = $Subsystem
            if ($Subsystem -ne 2) {
                Add-Failure "Expected PE Subsystem 2 (WINDOWS_GUI), got $Subsystem"
            }
        }
    }
}

# 3. dumpbin /DEPENDENTS check.
function Find-Dumpbin {
    $Cmd = Get-Command dumpbin.exe -ErrorAction SilentlyContinue
    if ($Cmd) { return $Cmd.Source }
    $Roots = @(
        "${env:ProgramFiles}\Microsoft Visual Studio",
        "${env:ProgramFiles(x86)}\Microsoft Visual Studio"
    )
    foreach ($Root in $Roots) {
        if ($Root -and (Test-Path -LiteralPath $Root)) {
            $Found = Get-ChildItem -Path $Root -Recurse -Filter "dumpbin.exe" -ErrorAction SilentlyContinue |
                Where-Object { $_.FullName -match "Hostx64\\x64\\dumpbin\.exe$" } |
                Select-Object -First 1
            if ($Found) { return $Found.FullName }
        }
    }
    return $null
}

$Dumpbin = Find-Dumpbin
if (-not $Dumpbin) {
    Add-Failure "dumpbin.exe not found on PATH or Visual Studio installations"
} else {
    $DepOutput = & $Dumpbin /NOLOGO /DEPENDENTS $ResolvedExe
    $DepText = ($DepOutput -join "`n")
    $Deps = @()
    $InSection = $false
    foreach ($Line in $DepOutput) {
        if ($Line -match "Image has the following dependencies:") {
            $InSection = $true
            continue
        }
        if ($InSection) {
            $Trim = $Line.Trim()
            if ([string]::IsNullOrWhiteSpace($Trim)) {
                if ($Deps.Count -gt 0) { break }
                continue
            }
            if ($Trim -match "^Summary$") { break }
            if ($Trim -match "\.dll$") { $Deps += $Trim }
        }
    }
    $BannedPatterns = @(
        "^(d3d|dxgi|d2d|opengl|vulkan|wgpu|nvapi|ati).*\.dll$",
        "^vcruntime.*\.dll$",
        "^msvcp.*\.dll$",
        "^shcore\.dll$",
        "^comdlg32\.dll$",
        "^(libssl|libcrypto|ssleay|libeay|aws-lc|libgcc|libstdc\+\+|libwinpthread).*\.dll$",
        "^wtsapi32\.dll$",
        "^uxtheme\.dll$"
    )
    $BadHits = @()
    foreach ($Dll in $Deps) {
        foreach ($Pat in $BannedPatterns) {
            if ($Dll -imatch $Pat) {
                $BadHits += $Dll
                break
            }
        }
    }
    $Results.banned_dlls = $BadHits
    if ($BadHits.Count -gt 0) {
        Add-Failure "Banned static DLL dependencies found: $($BadHits -join ', ')"
    }
    if ($Deps.Count -eq 0 -and -not ($DepText -match "has the following dependencies")) {
        Add-Failure "Failed to parse dumpbin /DEPENDENTS output"
    }
}

# 4. Piped agent-hook --agent antigravity -> exact 7B 7D 0A ({}\n), exit 0, < 15 ms warm.
function Invoke-HookProbe([string]$Exe) {
    $Psi = New-Object System.Diagnostics.ProcessStartInfo
    $Psi.FileName = $Exe
    $Psi.Arguments = "agent-hook --agent antigravity"
    $Psi.RedirectStandardInput = $true
    $Psi.RedirectStandardOutput = $true
    $Psi.RedirectStandardError = $true
    $Psi.UseShellExecute = $false
    $Psi.CreateNoWindow = $true
    $Sw = [System.Diagnostics.Stopwatch]::StartNew()
    $Proc = [System.Diagnostics.Process]::Start($Psi)
    $Payload = [System.Text.Encoding]::UTF8.GetBytes("{}`n")
    $Proc.StandardInput.BaseStream.Write($Payload, 0, $Payload.Length)
    $Proc.StandardInput.Close()
    $Ms = New-Object System.IO.MemoryStream
    $Proc.StandardOutput.BaseStream.CopyTo($Ms)
    $Proc.WaitForExit(5000) | Out-Null
    $Sw.Stop()
    return @{
        ExitCode = $Proc.ExitCode
        Bytes = $Ms.ToArray()
        ElapsedMs = $Sw.Elapsed.TotalMilliseconds
    }
}

# One cold warmup run followed by best-of-5 warm probe (accounts for PowerShell ProcessStart overhead).
$null = Invoke-HookProbe $ResolvedExe
$BestMs = [double]::MaxValue
$LastProbe = $null
for ($i = 0; $i -lt 5; $i++) {
    $P = Invoke-HookProbe $ResolvedExe
    $PHex = ($P.Bytes | ForEach-Object { $_.ToString("X2") }) -join " "
    $LastProbe = $P
    if ($P.ElapsedMs -lt $BestMs) { $BestMs = $P.ElapsedMs }
    if ($P.ExitCode -ne 0) {
        Add-Failure "agent-hook probe #$($i + 1) exited with $($P.ExitCode)"
    }
    if ($PHex -ne "7B 7D 0A") {
        Add-Failure "agent-hook probe #$($i + 1) stdout expected '7B 7D 0A', got '$PHex'"
    }
}
$Hex = ($LastProbe.Bytes | ForEach-Object { $_.ToString("X2") }) -join " "
$Results.hook_exit_code = $LastProbe.ExitCode
$Results.hook_hex = $Hex
$Results.hook_warm_ms = [Math]::Round($BestMs, 2)
if ($BestMs -ge 15.0) {
    Add-Failure "agent-hook warm latency $([Math]::Round($BestMs, 2)) ms >= 15 ms"
}

# 5. Isolated %TEMP% --self-check --skip-vault.
$IsoRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("tpm-gate4-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $IsoRoot -Force | Out-Null
try {
    $OldDataDir = $env:TOKEN_PLAN_MONITOR_DATA_DIR
    $env:TOKEN_PLAN_MONITOR_DATA_DIR = $IsoRoot
    $ScPsi = New-Object System.Diagnostics.ProcessStartInfo
    $ScPsi.FileName = $ResolvedExe
    $ScPsi.Arguments = "--self-check --skip-vault"
    $ScPsi.RedirectStandardOutput = $true
    $ScPsi.RedirectStandardError = $true
    $ScPsi.UseShellExecute = $false
    $ScPsi.CreateNoWindow = $true
    $ScProc = [System.Diagnostics.Process]::Start($ScPsi)
    $ScStdout = $ScProc.StandardOutput.ReadToEnd()
    $ScStderr = $ScProc.StandardError.ReadToEnd()
    $ScProc.WaitForExit(15000) | Out-Null
    $ScExit = $ScProc.ExitCode
    $Results.self_check_exit = $ScExit
    $ScText = "$ScStdout`n$ScStderr"
    $ScOk = ($ScExit -eq 0) -and ($ScText -match '"ok"\s*:\s*true|SELF-CHECK OK')
    $Results.self_check_ok = $ScOk
    if (-not $ScOk) {
        Add-Failure "self-check failed (exit=$ScExit): $ScText"
    }

    # 6. Optional isolated resident startup smoke verifying logs/app.log created & no logs/fatal.log.
    if (-not $SkipLogSmoke) {
        $SmokeDir = Join-Path $IsoRoot "smoke"
        New-Item -ItemType Directory -Path $SmokeDir -Force | Out-Null
        $SmokeExe = Join-Path $SmokeDir "tpm-win.exe"
        Copy-Item -LiteralPath $ResolvedExe -Destination $SmokeExe -Force
        $OldNoActivate = $env:TPM_TEST_NO_ACTIVATE
        $env:TOKEN_PLAN_MONITOR_DATA_DIR = $SmokeDir
        $env:TPM_TEST_NO_ACTIVATE = "1"
        $SmokeProc = Start-Process -FilePath $SmokeExe -ArgumentList "--no-tray","--no-activate" -PassThru -WindowStyle Hidden
        try {
            $LogDir = Join-Path $SmokeDir "logs"
            $AppLog = Join-Path $LogDir "app.log"
            $FatalLog = Join-Path $LogDir "fatal.log"
            $Deadline = (Get-Date).AddSeconds(6)
            while ((Get-Date) -lt $Deadline -and -not (Test-Path -LiteralPath $AppLog)) {
                Start-Sleep -Milliseconds 150
            }
            if (Test-Path -LiteralPath $FatalLog) {
                $Results.log_smoke = "fatal"
                Add-Failure "Isolated log smoke produced logs/fatal.log"
            } elseif (-not (Test-Path -LiteralPath $AppLog)) {
                $Results.log_smoke = "missing_app_log"
                Add-Failure "Isolated log smoke did not create logs/app.log"
            } else {
                Start-Sleep -Milliseconds 400
                $LogText = Get-Content -LiteralPath $AppLog -Raw -ErrorAction SilentlyContinue
                $ConsoleWin = Get-Process -Id $SmokeProc.Id -ErrorAction SilentlyContinue
                if ($ConsoleWin) {
                    if (-not ("TpmWin32Probe" -as [type])) {
                        Add-Type -TypeDefinition @"
using System;
using System.Text;
using System.Runtime.InteropServices;
public static class TpmWin32Probe {
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left, Top, Right, Bottom; }
    [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }
    public delegate bool EnumProc(IntPtr hWnd, IntPtr lParam);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr lParam);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint lpdwProcessId);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    public static extern int GetClassName(IntPtr hWnd, StringBuilder lpClassName, int nMaxCount);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
    [DllImport("user32.dll")] public static extern long GetWindowLongPtrW(IntPtr hWnd, int nIndex);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hWnd, out RECT lpRect);
    [DllImport("user32.dll")] public static extern bool ClientToScreen(IntPtr hWnd, ref POINT lpPoint);
    public static string CheckProcessWindows(uint targetPid) {
        string err = "";
        int checkedNonLayered = 0;
        EnumWindows((h, _) => {
            uint pid;
            GetWindowThreadProcessId(h, out pid);
            if (pid != targetPid) return true;
            var sb = new StringBuilder(128);
            GetClassName(h, sb, 128);
            string cls = sb.ToString();
            if (cls == "ConsoleWindowClass") {
                err = "Unexpected ConsoleWindowClass window on isolated smoke process";
                return false;
            }
            if (!IsWindowVisible(h)) return true;
            long ex = GetWindowLongPtrW(h, -20);
            if ((ex & 0x00080000L) != 0) return true; // skip WS_EX_LAYERED shadow-padded windows
            if (cls == "TokenPlanMonitorMainWindow" || cls == "TokenPlanMonitorNativeWindow") {
                RECT wr;
                POINT pt = new POINT();
                if (GetWindowRect(h, out wr) && ClientToScreen(h, ref pt)) {
                    checkedNonLayered++;
                    if (pt.Y != wr.Top) {
                        err = "Gate #7 NC.top != 0 on smoke HWND: client_y=" + pt.Y + " win_top=" + wr.Top + " cls=" + cls;
                        return false;
                    }
                }
            }
            return true;
        }, IntPtr.Zero);
        if (err == "" && checkedNonLayered == 0) {
            return "Gate #7 found zero visible non-layered TPM windows on smoke PID";
        }
        return err;
    }
}
"@
                    }
                    $ProbeErr = [TpmWin32Probe]::CheckProcessWindows([uint32]$SmokeProc.Id)
                    if ($ProbeErr) {
                        Add-Failure $ProbeErr
                    }
                }
                if ($LogText -notmatch "tray disabled") {
                    Add-Failure "Smoke log missing --no-tray confirmation"
                }
                if ($LogText -notmatch "card startup vis=") {
                    Add-Failure "Smoke log missing card startup diagnostic"
                }
                $Results.log_smoke = "passed"
            }
        } finally {
            $env:TPM_TEST_NO_ACTIVATE = $OldNoActivate
            if ($SmokeProc -and -not $SmokeProc.HasExited) {
                try {
                    $QPsi = New-Object System.Diagnostics.ProcessStartInfo
                    $QPsi.FileName = $SmokeExe
                    $QPsi.Arguments = "--quit-running"
                    $QPsi.UseShellExecute = $false
                    $QPsi.CreateNoWindow = $true
                    $QPsi.EnvironmentVariables["TOKEN_PLAN_MONITOR_DATA_DIR"] = $SmokeDir
                    $QP = [System.Diagnostics.Process]::Start($QPsi)
                    $QP.WaitForExit(3000) | Out-Null
                } catch {}
                if (-not $SmokeProc.WaitForExit(5000)) {
                    Stop-Process -Id $SmokeProc.Id -Force -ErrorAction SilentlyContinue
                    Add-Failure "Isolated smoke process did not exit cleanly after --quit-running"
                }
            }
        }
    }
} finally {
    $env:TOKEN_PLAN_MONITOR_DATA_DIR = $OldDataDir
    Remove-Item -LiteralPath $IsoRoot -Recurse -Force -ErrorAction SilentlyContinue
}

$Results.ok = ($Results.failures.Count -eq 0)
$Results | ConvertTo-Json -Depth 5
if (-not $Results.ok) { exit 1 }
exit 0
