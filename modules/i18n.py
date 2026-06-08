# -*- coding: utf-8 -*-
"""国际化 (i18n) 模块：提供 tr() 翻译函数和语言切换功能"""

import os
import sys

# 确保可以导入 translations 包
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from modules.translations.zh_CN import TRANSLATIONS as ZH_CN
from modules.translations.en import TRANSLATIONS as EN
from modules.translations.ja import TRANSLATIONS as JA
from modules.translations.fr import TRANSLATIONS as FR

# 所有可用语言: {代码: 显示名称}
LANGUAGES = {
    "zh_CN": "简体中文",
    "en":    "English",
    "ja":    "日本語",
    "fr":    "Français",
}

# 翻译字典映射
_TRANSLATIONS = {
    "zh_CN": ZH_CN,
    "en":    EN,
    "ja":    JA,
    "fr":    FR,
}

# 当前语言
_current_lang = "zh_CN"


def set_language(lang: str):
    """设置当前语言"""
    global _current_lang
    if lang in LANGUAGES:
        _current_lang = lang


def get_language() -> str:
    """获取当前语言代码"""
    return _current_lang


def tr(key: str) -> str:
    """
    翻译函数：根据当前语言返回对应的翻译文本。
    如果当前语言中没有找到对应翻译，则回退到中文。
    如果中文也没有，则返回 key 本身。
    """
    if _current_lang != "zh_CN" and _current_lang in _TRANSLATIONS:
        translated = _TRANSLATIONS[_current_lang].get(key)
        if translated is not None:
            return translated
    # 回退到中文（中文的 key 就是 value）
    return ZH_CN.get(key, key)


def tr_format(key: str, *args, **kwargs) -> str:
    """翻译并格式化字符串，支持 .format() 语法"""
    return tr(key).format(*args, **kwargs)
