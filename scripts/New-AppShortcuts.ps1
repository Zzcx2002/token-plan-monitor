[CmdletBinding()]
param(
    [string]$TargetExe
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$name = "Token Plan Monitor"
$targetPath = if ($TargetExe) { $TargetExe } else { Join-Path $root "dist\TokenPlanMonitor\TokenPlanMonitor.exe" }
if (-not (Test-Path -LiteralPath $targetPath -PathType Leaf)) {
    throw "Required file not found: $targetPath"
}

$targetPath = (Resolve-Path -LiteralPath $targetPath).Path
$workingDir = Split-Path -Parent $targetPath
$iconLocation = "$targetPath,0"
$targetArgs = ""
$destinations = @(
    [Environment]::GetFolderPath("Desktop"),
    [Environment]::GetFolderPath("Programs")
)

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
        $shortcut.IconLocation = $iconLocation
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
