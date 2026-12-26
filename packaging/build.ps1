$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot
$work = "$root\build"
$python = "$work\venv\Scripts\python.exe"
$app = "$root\dist\transauto"

if (Get-Process transauto -ErrorAction SilentlyContinue | Where-Object Path -eq "$app\transauto.exe") {
    throw 'Quit Transauto before building'
}

# Libraries bundle whatever optional packages they find, so the build gets its own environment
if (-not (Test-Path $python)) {
    & "$root\.venv\Scripts\python.exe" -m venv "$work\venv"
    if ($LASTEXITCODE) { throw 'Creating the build environment failed' }
}
& $python -m pip install --quiet -r "$PSScriptRoot\requirements.txt"
if ($LASTEXITCODE) { throw 'Installing the build requirements failed' }

$options = @(
    '--noconfirm', '--clean', '--windowed', '--log-level', 'WARN'
    '--name', 'transauto'
    '--icon', "$root\transauto\icon.ico"
    '--add-data', "$root\transauto\icon.ico;transauto"
    '--paths', $root
    '--specpath', $work, '--workpath', "$work\work", '--distpath', "$work\dist"
    '--collect-data', 'paddlex', '--collect-data', 'paddleocr', '--collect-data', 'meikiocr'
    '--collect-all', 'sudachipy', '--collect-data', 'sudachidict_core'
    '--collect-binaries', 'ctranslate2'
    '--exclude-module', 'tkinter'
)
# PaddleOCR refuses to start unless it finds the records of everything it depends on
$packages = & $python -c "import importlib.metadata as m; print(*sorted({d.name for d in m.distributions()}), sep='\n')"
foreach ($package in $packages) { $options += '--copy-metadata', $package }
& $python -m PyInstaller @options "$PSScriptRoot\launcher.py"
if ($LASTEXITCODE) { throw 'PyInstaller failed' }

# The data folder next to the executable holds the models and settings, so only the program is replaced
New-Item -ItemType Directory -Force $app | Out-Null
foreach ($item in '_internal', 'transauto.exe') {
    if (Test-Path "$app\$item") { Remove-Item -Recurse -Force "$app\$item" }
    Move-Item "$work\dist\transauto\$item" $app
}
Write-Output "$app\transauto.exe"
