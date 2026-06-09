# -*- coding: utf-8 -*-
"""
llama.cpp Control UI
一个简单的 llama.cpp 控制界面

功能：
1. 获取最新的 llama.cpp release 列表，用户可以选择版本下载
2. 支持从 ModelScope.cn 下载模型
3. 支持 llama.cpp 基本的模型加载设置
4. 提供安装到 Windows 服务的选项（基于 NSSM）

依赖：
- PyQt6
- psutil
- requests（可选，用于下载进度）
- modelscope CLI（可选，用于下载模型）

安装：
    pip install PyQt6 psutil requests

运行：
    python main.py

或者使用启动脚本：
    run.bat
"""

import sys
import os

# 确保可以导入 modules 包
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import Qt


def main():
    # Windows 高分屏适配（Qt6 默认启用，无需额外设置）
    # 仅设置取整策略，避免界面模糊
    os.environ["QT_SCALE_FACTOR_ROUNDING_POLICY"] = "PassThrough"

    app = QApplication(sys.argv)
    app.setApplicationName("llama.cpp Control UI")
    app.setApplicationDisplayName("llama.cpp Control UI")

    # 设置样式
    app.setStyle("Fusion")

    # 初始化配置和 i18n
    from modules.config_manager import ConfigManager
    from modules.i18n import set_language
    cfg = ConfigManager()
    cfg.load()
    lang = cfg.get("language", "zh_CN")
    set_language(lang)

    # 应用主题
    from modules.theme_manager import apply_theme
    theme = cfg.get("theme", "default")
    apply_theme(app, theme)

    from modules.main_window import MainWindow

    win = MainWindow()
    win.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
