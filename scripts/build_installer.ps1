param(
    [string]$Python = "python",
    [switch]$Full,
    [switch]$SkipExe
)

# Builds dist\ClipDock-Setup.exe: first the program, then the installer.
# Needs Inno Setup 6.7 or newer: winget install JRSoftware.InnoSetup
#   -Full     includes FFmpeg, for computers without internet
#   -SkipExe  packages dist\ClipDock as it is

$ErrorActionPreference = "Stop"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$appDir = Join-Path $root "dist\ClipDock"

$iscc = @(
    (Join-Path $env:LOCALAPPDATA "Programs\Inno Setup 6\ISCC.exe"),
    "C:\Program Files (x86)\Inno Setup 6\ISCC.exe",
    "C:\Program Files\Inno Setup 6\ISCC.exe"
) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup was not found. Install it with: winget install JRSoftware.InnoSetup" }

if (-not $SkipExe) {
    # A hashtable, because an array would pass the switch by position and lose it.
    $options = @{ Python = $Python }
    if (-not $Full) { $options["Slim"] = $true }
    & (Join-Path $PSScriptRoot "build_exe.ps1") @options
}
if (-not (Test-Path (Join-Path $appDir "ClipDock.exe"))) { throw "Nothing to package: build the program first." }

# Read from the folder, so a stale build cannot be packaged as something else.
$hasFfmpeg = Test-Path (Join-Path $appDir "vendor\ffmpeg")
if ($Full -ne $hasFfmpeg) { throw "dist\ClipDock does not match the requested variant. Run again without -SkipExe." }

& $iscc /Qp (Join-Path $PSScriptRoot "clipdock.iss")
if ($LASTEXITCODE -ne 0) { throw "Inno Setup could not build the installer (exit code $LASTEXITCODE)." }

$setupPath = Join-Path $root "dist\ClipDock-Setup.exe"
Write-Host "Installer: $setupPath ($([math]::Round((Get-Item $setupPath).Length / 1MB, 1)) MB)"
Write-Host "SHA-256:   $((Get-FileHash $setupPath -Algorithm SHA256).Hash)"
