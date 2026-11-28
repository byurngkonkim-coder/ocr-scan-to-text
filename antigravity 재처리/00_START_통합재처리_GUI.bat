@echo off
chcp 65001 >nul
setlocal
set PYTHONUTF8=1
cd /d "%~dp0"
title Antigravity Reprocess Control Tower GUI
if exist "..\engine\venv\Scripts\python.exe" (
    "..\engine\venv\Scripts\python.exe" -X utf8 "engine\ui\app_gui.py" --mode all %*
) else (
    python -X utf8 "engine\ui\app_gui.py" --mode all %*
)
if errorlevel 1 pause
