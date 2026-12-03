@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Immersa
set PY=
for %%V in (3.13 3.12 3.11 3.10) do if not defined PY (py -%%V -c "import sys" >nul 2>nul && set "PY=py -%%V")
if not defined PY (python -c "import sys; assert sys.version_info>=(3,10)" >nul 2>nul && set "PY=python")
if not defined PY (
  echo [!] Python 3.10 or newer is required: https://www.python.org/downloads/
  pause
  exit /b 1
)
if not exist .venv\Scripts\python.exe (
  echo Creating the Python environment...
  %PY% -m venv .venv
)
echo Checking dependencies...
.venv\Scripts\python -m pip install -q --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
  echo [!] Could not install dependencies
  pause
  exit /b 1
)
netsh advfirewall firewall show rule name=VRStackBuilder >nul 2>nul
if errorlevel 1 (
  echo Opening the Windows firewall for the headset ^(ports 8080 and 8443^) - click "Yes" in the Windows prompt...
  powershell -NoProfile -Command "try { Start-Process netsh -Verb RunAs -Wait -WindowStyle Hidden -ArgumentList 'advfirewall firewall add rule name=VRStackBuilder dir=in action=allow protocol=TCP localport=8080,8443 profile=any' } catch { exit 1 }"
  netsh advfirewall firewall show rule name=VRStackBuilder >nul 2>nul || echo [!] Access not opened - the headset may not connect. Run start.bat again and click "Yes".
)
where claude >nul 2>nul || echo [!] Claude Code not found in PATH: npm install -g @anthropic-ai/claude-code
if not exist .env if exist .env.example copy .env.example .env >nul
.venv\Scripts\python launcher.py
pause
