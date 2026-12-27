@echo off
title MD Batch Improve
cd /d "%~dp0engine"

rem Portable copy (python\ and poppler\ made by make_portable.bat) first, otherwise the venv of this PC.
if exist "%CD%\poppler\pdftoppm.exe" set "PATH=%CD%\poppler;%PATH%"
set "PYDIR=%CD%\venv\Scripts"
if exist "%CD%\python\python.exe" set "PYDIR=%CD%\python"
set "PATH=%PYDIR%;%PATH%"
set "PYTHONUTF8=1"

if not exist "%PYDIR%\python.exe" (
    echo  [ERROR] Python not found. Please run engine\install.bat first.
    pause
    exit /b 1
)
"%PYDIR%\python.exe" -c "import tkinter, pymupdf" >nul 2>&1
if errorlevel 1 (
    echo  [ERROR] Python on this PC cannot start this tool. Please run engine\install.bat first.
    "%PYDIR%\python.exe" -c "import tkinter, pymupdf"
    pause
    exit /b 1
)
start "" "%PYDIR%\pythonw.exe" -X utf8 tools\md_batch_ui.py
