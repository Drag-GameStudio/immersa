@echo off
set "APP=%~dp0"
set "APP=%APP:~0,-1%"
echo Immersa uninstaller - removes Immersa and only what the Immersa installer added to this PC.
copy /y "%~dp0uninstall.ps1" "%TEMP%\immersa-uninstall.ps1" >nul
cd /d "%TEMP%"
powershell -NoProfile -ExecutionPolicy Bypass -File "%TEMP%\immersa-uninstall.ps1" -AppDir "%APP%"
