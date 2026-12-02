@echo off
chcp 65001 >nul
cd /d "%~dp0"
title VR Stack Builder
set PY=
for %%V in (3.13 3.12 3.11 3.10) do if not defined PY (py -%%V -c "import sys" >nul 2>nul && set "PY=py -%%V")
if not defined PY (python -c "import sys; assert sys.version_info>=(3,10)" >nul 2>nul && set "PY=python")
if not defined PY (
  echo [!] Нужен Python 3.10 или новее: https://www.python.org/downloads/
  pause
  exit /b 1
)
if not exist .venv\Scripts\python.exe (
  echo Создаю окружение Python...
  %PY% -m venv .venv
)
echo Проверяю зависимости...
.venv\Scripts\python -m pip install -q --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
  echo [!] Не удалось установить зависимости
  pause
  exit /b 1
)
where claude >nul 2>nul || echo [!] Claude Code не найден в PATH: npm install -g @anthropic-ai/claude-code
if not exist .env if exist .env.example copy .env.example .env >nul
.venv\Scripts\python launcher.py
pause
