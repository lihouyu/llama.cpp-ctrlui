@echo off
chcp 65001 > nul
title Setup - llama.cpp Control UI

cd /d "%~dp0"

echo =====================================
echo   Setup - llama.cpp Control UI
echo =====================================
echo.

:: 没有 uv 就安装 uv
where uv >nul 2>nul
if errorlevel 1 (
    echo [1/3] Installing uv...
    powershell -c "irm https://astral.sh/uv/install.ps1 | iex"
    echo [OK] uv installed.
    echo.
    :: 刷新 PATH（uv 安装后 %USERPROFILE%\.cargo\bin 加到 PATH）
    set "PATH=%USERPROFILE%\.cargo\bin;%PATH%"
) else (
    echo [1/3] uv already installed.
    echo.
)

:: 创建虚拟环境
echo [2/3] Creating virtual environment...
if exist ".\.venv" (
    echo [OK] .venv already exists, skip.
) else if exist ".\venv" (
    echo [OK] venv already exists, skip.
) else (
    uv venv .venv
    echo [OK] .venv created.
)

:: 安装依赖
echo.
echo [3/3] Installing dependencies...
uv pip install -r requirements.txt

echo.
echo [DONE] Setup complete!
echo.
echo Run "%~dp0run.bat" to start.
pause
