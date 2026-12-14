[CmdletBinding()]
param(
    [string]$TargetExe,
    [string]$VenvPath
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$name = "Token Plan Monitor"
$icon = Join-Path $root "assets\app.ico"
if ($TargetExe) {
    $targetPath = $TargetExe
    $targetArgs = ""
}
else {
    $venvRoot = if ($VenvPath) { $VenvPath } else { Join-Path $root ".venv" }
    $targetPath = Join-Path $venvRoot "Scripts\pythonw.exe"
    $targetArgs = "-m token_plan_monitor"
    $workingDir = $root
}
$destinations = @(
    [Environment]::GetFolderPath("Desktop"),
    [Environment]::GetFolderPath("Programs")
)

foreach ($path in @($targetPath, $icon)) {
    if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
        throw "Required file not found: $path"
    }
}
$targetPath = (Resolve-Path -LiteralPath $targetPath).Path
$icon = (Resolve-Path -LiteralPath $icon).Path
if ($TargetExe) {
    $workingDir = Split-Path -Parent $targetPath
}
foreach ($directory in $destinations) {
    if (-not $directory -or -not (Test-Path -LiteralPath $directory -PathType Container)) {
        throw "Shortcut destination not found: $directory"
    }
}

$shell = $null
try {
    $shell = New-Object -ComObject WScript.Shell
    foreach ($directory in $destinations) {
        $path = Join-Path $directory ($name + ".lnk")
        $shortcut = $shell.CreateShortcut($path)
        $shortcut.TargetPath = $targetPath
        $shortcut.Arguments = $targetArgs
        $shortcut.WorkingDirectory = $workingDir
        $shortcut.IconLocation = "$icon,0"
        $shortcut.WindowStyle = 1
        $shortcut.Description = "Token Plan Monitor — AI Coding Plan 额度与 Agent 用量监控"
        $shortcut.Save()
        [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($shortcut)
        Write-Output $path
    }
}
finally {
    if ($null -ne $shell) {
        [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($shell)
    }
}
