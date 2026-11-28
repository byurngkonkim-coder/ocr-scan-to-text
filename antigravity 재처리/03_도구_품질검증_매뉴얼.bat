@echo off
chcp 65001 >nul
setlocal
set PYTHONUTF8=1
cd /d "%~dp0"
title 03 Manual and Quality Guide
if exist "..\engine\venv\Scripts\python.exe" (
    "..\engine\venv\Scripts\python.exe" -X utf8 "engine\ui\app_gui.py" --mode all --open-manual %*
) else (
    python -X utf8 "engine\ui\app_gui.py" --mode all --open-manual %*
)
if errorlevel 1 pause
