@echo off
cd /d "%~dp0.."
powershell -NoProfile -ExecutionPolicy Bypass -File packaging\verify-local.ps1
