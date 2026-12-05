@echo off
title Immersa setup
echo Downloading the Immersa setup...
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://raw.githubusercontent.com/Drag-GameStudio/immersa/main/docs/setup.ps1 | iex"
if errorlevel 1 pause
