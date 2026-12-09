# Builds dist\Immersa-Setup.exe on Windows. Needs: Python 3.10+, Inno Setup 6 (iscc). Run from the repo root:  powershell -File packaging\build.ps1
param([string]$Version = '')
$ErrorActionPreference = 'Stop'
Set-Location (Split-Path $PSScriptRoot -Parent)
if (-not $Version) { $Version = (Get-Content VERSION -Raw).Trim() }  # the version lives in the VERSION file only
Write-Host "Building Immersa $Version"
python -m venv .build-venv
.\.build-venv\Scripts\python.exe -m pip install -q --upgrade pip
.\.build-venv\Scripts\python.exe -m pip install -q -r requirements.txt -r packaging\requirements-gui.txt pyinstaller
.\.build-venv\Scripts\python.exe -m PyInstaller --noconfirm --clean packaging\immersa.spec
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed' }
& dist\Immersa\Immersa-cli.exe --selftest
if ($LASTEXITCODE -ne 0) { throw 'selftest of the built Immersa.exe failed' }
$iscc = (Get-Command iscc -ErrorAction SilentlyContinue).Source
if (-not $iscc) { $iscc = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" }
& $iscc "/DAppVersion=$Version" packaging\immersa.iss
if ($LASTEXITCODE -ne 0) { throw 'Inno Setup failed' }
Write-Host "Done: dist\Immersa-Setup.exe"
