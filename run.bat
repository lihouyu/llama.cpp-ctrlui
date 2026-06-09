@echo off
chcp 65001 > nul
title llama.cpp Control UI

cd /d "%~dp0"

echo Checking dependencies...
.\.venv\Scripts\python.exe -c "import PyQt6" 2>nul
if errorlevel 1 (
    echo Installing dependencies, please wait...
    .\.venv\Scripts\pip.exe install -q PyQt6 psutil requests
)

echo Starting llama.cpp Control UI...
.\.venv\Scripts\python.exe main.py

pause
