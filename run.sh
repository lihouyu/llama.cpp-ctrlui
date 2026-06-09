#!/bin/bash
# llama.cpp Control UI - 一键启动脚本
# Windows 用户请使用 run.bat

set -e
cd "$(dirname "$0")"

# 检查虚拟环境（兼容 .venv 和 venv）
if [ -d ".venv" ]; then
    VENV_DIR=".venv"
elif [ -d "venv" ]; then
    VENV_DIR="venv"
else
    VENV_DIR=".venv"
    echo "创建虚拟环境..."
    python3 -m venv "$VENV_DIR"
fi

# 激活虚拟环境并安装依赖
source "$VENV_DIR/Scripts/activate" 2>/dev/null || source "$VENV_DIR/bin/activate"

echo "安装依赖..."
pip install -q PyQt6 psutil requests

echo ""
echo "====================================="
echo "  llama.cpp Control UI"
echo "====================================="
echo ""

python main.py
