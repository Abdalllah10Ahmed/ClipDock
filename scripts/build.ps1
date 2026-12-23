param(
    [string]$Python = "python"
)

# Makes dist\ClipDock-source, a folder that runs with Python instead of an .exe.

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
& (Join-Path $root "scripts\setup.ps1") -Python $Python

$target = Join-Path $root "dist\ClipDock-source"
if (Test-Path $target) { Remove-Item $target -Recurse -Force }
New-Item -ItemType Directory -Path $target | Out-Null
foreach ($part in @("app.py", "requirements.txt", "README.md", "LICENSE", "youtube_downloader", "assets", "browser", "scripts", "tools", "vendor")) {
    Copy-Item (Join-Path $root $part) $target -Recurse
}
Copy-Item (Join-Path $root "dev\THIRD_PARTY_NOTICES.md") $target
Get-ChildItem $target -Directory -Filter "__pycache__" -Recurse | Remove-Item -Recurse -Force

Set-Content -Path (Join-Path $target "start.cmd") -Encoding ASCII -Value @"
@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\run.ps1"
"@
Write-Host "Built $target. It needs Python 3.10 to 3.14: run scripts\setup.ps1 there once, then start.cmd."
