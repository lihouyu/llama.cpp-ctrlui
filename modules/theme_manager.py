# -*- coding: utf-8 -*-
"""主题管理：加载和切换 QSS 样式表"""

import os

# 项目根目录
_BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
THEMES_DIR = os.path.join(_BASE_DIR, "themes")

THEMES = {
    "default": "默认（浅色）",
    "warm":    "暖色调",
    "cyber":   "Cyber 深色",
}


def get_theme_names():
    """返回 {theme_id: display_name}（已翻译）"""
    from modules.i18n import tr
    return {k: tr(v) for k, v in THEMES.items()}


def load_qss(theme_id: str) -> str:
    """加载指定主题的 QSS 内容，主题不存在则返回空字符串"""
    qss_path = os.path.join(THEMES_DIR, f"{theme_id}.qss")
    if not os.path.isfile(qss_path):
        return load_qss("default")
    with open(qss_path, encoding="utf-8") as f:
        return f.read()


def apply_theme(app, theme_id: str):
    """将 QSS 样式表应用到 QApplication"""
    qss = load_qss(theme_id)
    app.setStyleSheet(qss)