@echo off
chcp 65001 >nul
cd /d "%~dp0"
title VR Stack Builder
where node >nul 2>nul || (echo [!] Node.js не найден. Установи с https://nodejs.org и запусти снова. & pause & exit /b 1)
echo Node:
node --version
if not exist node_modules (
  echo Устанавливаю зависимости...
  call npm install --no-fund --no-audit
)
where claude >nul 2>nul || (
  echo Устанавливаю Claude Code...
  call npm install -g @anthropic-ai/claude-code
)
if not exist .env copy .env.example .env >nul
node server.js
pause
