@echo off
cd /d "%~dp0"
net session >nul 2>nul
if errorlevel 1 (
  echo Immersa installer needs admin rights - click "Yes" in the Windows prompt.
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
