<#
.SYNOPSIS
    Builds Okay-Garmin and its own setup.

.DESCRIPTION
    1. The app as a folder (Okay-Garmin.exe + _internal), which starts faster
       than a single-file build.
    2. uninstall.exe, dropped into that folder.
    3. The folder packed into payload.zip.
    4. Okay-Garmin-Setup-<version>.exe with the payload inside, plus latest.json
       carrying its SHA-256 for the in-app updater.

    Everything runs through uv, so no global Python installation is needed.

.EXAMPLE
    .\build.ps1
#>

[CmdletBinding()]
param(
    [switch]$KeepWork
)

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

function Write-Step($text) {
    Write-Host ''
    Write-Host "==> $text" -ForegroundColor Cyan
}

# Windows PowerShell turns native stderr into terminating errors, and uv and
# PyInstaller log progress there. Judge them by exit code instead.
function Invoke-Native {
    param(
        [Parameter(Mandatory)][string]$What,
        [Parameter(Mandatory, ValueFromRemainingArguments)][string[]]$Arguments
    )
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $exe = $Arguments[0]
        $rest = @()
        if ($Arguments.Length -gt 1) { $rest = $Arguments[1..($Arguments.Length - 1)] }
        & $exe @rest
        if ($LASTEXITCODE -ne 0) { throw "$What failed (exit $LASTEXITCODE)" }
    }
    finally {
        $ErrorActionPreference = $previous
    }
}

$versionFile = 'src\okay_garmin\version.py'
$match = Select-String -Path $versionFile -Pattern '__version__\s*=\s*"([^"]+)"'
if (-not $match) { throw "Could not read the version from $versionFile" }
$version = $match.Matches[0].Groups[1].Value
Write-Host "Okay-Garmin $version" -ForegroundColor Green

Write-Step 'Cleaning previous builds'
foreach ($dir in 'build', 'dist') {
    if (Test-Path $dir) { Remove-Item $dir -Recurse -Force }
}

Write-Step 'Syncing dependencies'
Invoke-Native 'uv sync' uv sync --extra build

$appDir = 'dist\Okay-Garmin'

Write-Step 'Building the app'
Invoke-Native 'PyInstaller (app)' uv run pyinstaller --noconfirm --onedir --noconsole `
    --name 'Okay-Garmin' `
    --icon 'assets\icon.ico' `
    --add-data 'web;web' `
    --add-data 'assets\icon.ico;assets' `
    --exclude-module 'okay_garmin.installer' `
    --paths 'src' `
    --collect-data 'vosk' `
    --collect-binaries 'vosk' `
    --collect-data 'faster_whisper' `
    --hidden-import 'okay_garmin' `
    'entrypoints\app.py'

# Next to the exe rather than inside _internal, so users can swap them.
New-Item -ItemType Directory -Force -Path "$appDir\sounds" | Out-Null
Copy-Item 'sounds\*' "$appDir\sounds" -Force -Recurse

# The setup needs only its page, the shared stylesheet and the mosaic script.
$setupData = @(
    '--add-data', 'web\setup.html;web',
    '--add-data', 'web\css\base.css;web\css',
    '--add-data', 'web\js\mosaic.js;web\js',
    '--add-data', 'assets\icon.ico;assets'
)
$setupExcludes = 'faster_whisper', 'ctranslate2', 'numpy', 'vosk', 'sounddevice', 'onnxruntime',
    'tokenizers', 'huggingface_hub', 'PIL', 'pystray', 'pynput', 'requests', 'winotify' |
    ForEach-Object { '--exclude-module', $_ }

Write-Step 'Building uninstall.exe'
Invoke-Native 'PyInstaller (uninstall)' uv run pyinstaller --noconfirm --onefile --noconsole `
    --name 'uninstall' `
    --icon 'assets\icon.ico' `
    --distpath $appDir `
    --paths 'src' `
    @setupData @setupExcludes `
    'entrypoints\setup.py'

Write-Step 'Packing the payload'
Invoke-Native 'make_payload' uv run python scripts\make_payload.py $appDir 'build\payload.zip'

Write-Step 'Building the setup'
$setupName = "Okay-Garmin-Setup-$version"
Invoke-Native 'PyInstaller (setup)' uv run pyinstaller --noconfirm --onefile --noconsole `
    --name $setupName `
    --icon 'assets\icon.ico' `
    --distpath 'dist\installer' `
    --paths 'src' `
    --add-data 'build\payload.zip;.' `
    @setupData @setupExcludes `
    'entrypoints\setup.py'

$setup = "dist\installer\$setupName.exe"
$hash = (Get-FileHash $setup -Algorithm SHA256).Hash.ToLower()
# The updater refuses any setup whose hash is not in here.
$manifest = [ordered]@{
    version = $version
    setup   = "$setupName.exe"
    sha256  = $hash
    size    = (Get-Item $setup).Length
}
$manifest | ConvertTo-Json | Out-File 'dist\installer\latest.json' -Encoding utf8
Write-Host "SHA-256: $hash" -ForegroundColor DarkGray

if (-not $KeepWork) {
    if (Test-Path 'build') { Remove-Item 'build' -Recurse -Force }
    Remove-Item '*.spec' -Force -ErrorAction SilentlyContinue
}

Write-Step 'Done'
Get-ChildItem 'dist\installer', $appDir -File |
    Select-Object @{n = 'File'; e = { $_.FullName.Replace("$PWD\", '') } },
                  @{n = 'MB'; e = { [math]::Round($_.Length / 1MB, 1) } } |
    Format-Table -AutoSize
