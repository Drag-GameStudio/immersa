@echo off
title Immersa setup
echo Downloading the Immersa setup...
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://drag-gamestudio.github.io/immersa/setup.ps1 | iex"
if errorlevel 1 pause
