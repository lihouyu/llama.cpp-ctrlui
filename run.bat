@echo off
chcp 65001 > nul
title llama.cpp Control UI

cd /d "%~dp0"

:: 检查虚拟环境（兼容 .venv 和 venv）
set "VENV_DIR="
if exist ".\.venv\Scripts\python.exe" set "VENV_DIR=.venv"
if not defined VENV_DIR if exist ".\venv\Scripts\python.exe" set "VENV_DIR=venv"
if not defined VENV_DIR (
    echo Creating virtual environment...
    python -m venv .venv
    set "VENV_DIR=.venv"
)

echo Checking dependencies...
".\%VENV_DIR%\Scripts\python.exe" -c "import PyQt6" 2>nul
if errorlevel 1 (
    echo Installing dependencies, please wait...
    ".\%VENV_DIR%\Scripts\pip.exe" install -q PyQt6 psutil requests
)

echo Starting llama.cpp Control UI...
".\%VENV_DIR%\Scripts\python.exe" main.py

pause
