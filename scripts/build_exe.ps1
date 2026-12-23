param(
    [string]$Python = "python",
    [switch]$Slim
)

# Builds dist\ClipDock\ClipDock.exe with PyInstaller.
#   -Slim leaves out FFmpeg (166 MB); ClipDock then offers to download it.
# PyInstaller is needed only here, so it is not in requirements.txt.

$ErrorActionPreference = "Stop"
$appName = "ClipDock"
$root = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
& (Join-Path $root "scripts\setup.ps1") -Python $Python

$venvPython = Join-Path $root ".venv\Scripts\python.exe"
& $venvPython -m pip install --disable-pip-version-check "pyinstaller>=6.16,<7"
if ($LASTEXITCODE -ne 0) { throw "Could not install PyInstaller." }

$iconPath = Join-Path $root "assets\app.ico"
& $venvPython (Join-Path $root "tools\make_icon.py") --output $iconPath
if ($LASTEXITCODE -ne 0) { throw "Could not generate the application icon." }

$distRoot = Join-Path $root "dist"
$appDir = Join-Path $distRoot $appName
$specDir = Join-Path $root "build"
$workDir = Join-Path $specDir "pyinstaller"
foreach ($target in @($appDir, $workDir)) {
    if (Test-Path $target) { Remove-Item $target -Recurse -Force }
}
New-Item -ItemType Directory -Path $workDir -Force | Out-Null

$versionFile = Join-Path $specDir "version_info.txt"
& $venvPython (Join-Path $root "tools\make_version_file.py") --output $versionFile --product $appName
if ($LASTEXITCODE -ne 0) { throw "Could not generate the version resource." }

# A newer yt-dlp, fetched later, may use parts of Python that today's does not.
$skipped = "'tkinter','turtle','turtledemo','idlelib','test','antigravity','this','ensurepip','venv','pydoc_data'"
$standard = & $venvPython -c "import sys; print('\n'.join(sorted(n for n in sys.stdlib_module_names if n[0] != '_' and n not in {$skipped})))"

$arguments = @(
    "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--onedir",
    "--name", $appName, "--distpath", $distRoot, "--workpath", $workDir, "--specpath", $specDir,
    "--version-file", $versionFile, "--icon", $iconPath, "--paths", $root,
    "--collect-all", "yt_dlp", "--collect-all", "yt_dlp_ejs", "--collect-all", "curl_cffi",
    "--copy-metadata", "yt-dlp",
    # Mutagen is GPL, and yt-dlp only needs it for formats ClipDock never writes.
    "--exclude-module", "mutagen", "--exclude-module", "tkinter"
)
foreach ($module in $standard) { $arguments += @("--hidden-import", $module) }
$arguments += (Join-Path $root "app.py")

Push-Location $root
try {
    # PyInstaller writes notes to stderr; only its exit code counts.
    $ErrorActionPreference = "Continue"
    & $venvPython @arguments
    $buildExitCode = $LASTEXITCODE
} finally {
    $ErrorActionPreference = "Stop"
    Pop-Location
}
if ($buildExitCode -ne 0) { throw "PyInstaller could not build the executable." }

# Parts of Qt for 3D, web-like pages, PDFs and other languages, which come along
# with the rest but are never loaded.
$qt = Join-Path $appDir "_internal\PySide6"
foreach ($unused in @(
    "opengl32sw.dll", "translations", "Qt6Quick*.dll", "Qt6Qml*.dll", "Qt6Pdf*.dll", "Qt6OpenGL*.dll", "Qt6VirtualKeyboard*.dll",
    "plugins\platforminputcontexts", "plugins\imageformats\qpdf.dll"
)) {
    Remove-Item (Join-Path $qt $unused) -Recurse -Force -ErrorAction SilentlyContinue
}

# These stay ordinary files beside the program, where it looks for them.
Copy-Item (Join-Path $root "assets") (Join-Path $appDir "assets") -Recurse
Copy-Item (Join-Path $root "browser") (Join-Path $appDir "browser") -Recurse
Copy-Item (Join-Path $root "LICENSE") $appDir
Copy-Item (Join-Path $root "dev\THIRD_PARTY_NOTICES.md") $appDir
New-Item -ItemType Directory -Path (Join-Path $appDir "vendor") -Force | Out-Null
Copy-Item (Join-Path $root "vendor\quickjs") (Join-Path $appDir "vendor\quickjs") -Recurse
if (-not $Slim) {
    Copy-Item (Join-Path $root "vendor\ffmpeg") (Join-Path $appDir "vendor\ffmpeg") -Recurse
}

# Start the packaged program once, without a screen, before calling it built.
$exePath = Join-Path $appDir "$appName.exe"
$checkArguments = @("--check")
if ($Slim) { $checkArguments += "--allow-missing-ffmpeg" }
$check = Start-Process -FilePath $exePath -ArgumentList $checkArguments -Wait -PassThru
if ($check.ExitCode -ne 0) { throw "The program was built but its self-check failed (exit code $($check.ExitCode))." }

$folderMb = [math]::Round((Get-ChildItem $appDir -Recurse -File | Measure-Object Length -Sum).Sum / 1MB, 1)
Write-Host "Built $exePath ($folderMb MB in total). The self-check passed."
