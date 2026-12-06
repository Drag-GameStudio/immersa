@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0check-scripts.ps1" > "%~dp0check-scripts.txt" 2>&1
