#!/bin/bash
# llama.cpp Control UI - Setup Script
set -e
cd "$(dirname "$0")"

echo "====================================="
echo "  Setup - llama.cpp Control UI"
echo "====================================="
echo ""

# 没有 uv 就安装 uv
if command -v uv &>/dev/null; then
    echo "[1/3] uv already installed."
else
    echo "[1/3] Installing uv..."
    curl -LsSf https://astral.sh/uv/install.sh | sh
    # 刷新 PATH
    export PATH="$HOME/.cargo/bin:$PATH"
    echo "[OK] uv installed."
fi
echo ""

# 创建虚拟环境
echo "[2/3] Creating virtual environment..."
if [ -d ".venv" ]; then
    echo "[OK] .venv already exists, skip."
elif [ -d "venv" ]; then
    echo "[OK] venv already exists, skip."
else
    uv venv .venv
    echo "[OK] .venv created."
fi

# 安装依赖
echo ""
echo "[3/3] Installing dependencies..."
uv pip install -r requirements.txt

echo ""
echo "[DONE] Setup complete!"
echo ""
echo "Run ./run.sh to start."
