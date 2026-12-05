@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\primer_arranque.ps1"
echo.
echo Terminado. Puedes cerrar esta ventana.
pause
