"""配置管理：读取 / 保存 JSON 配置文件"""

import json
import os
from pathlib import Path


DEFAULT_CONFIG = {
    "llama_install_dir":   "",
    "model_dir":            "",
    "last_version":         "",
    "last_model":           "",
    "language":             "zh_CN",
    "theme":                "default",
    "server": {
        "host":       "127.0.0.1",
        "port":       8080,
        "ctx_size":   2048,
        "ngl":        9999,
        "threads":    0,
        "threads_b":  0,
        "n_predict":  512,
        "temp":       0.7,
        "top_p":      0.9,
        "top_k":      40,
        "repeat_penalty": 1.1,
        "extra_args": "",
        "tool_calling": {
            "enable":              False,
            "chat_template_file":  "",
            "jinja":              True,
        },
    },
    "service": {
        "enabled":   False,
        "name":      "llama-cpp-server",
    },
}


class ConfigManager:
    """读写 ~/.llama_ctrlui/config.json"""

    def __init__(self):
        self.config_dir  = Path.home() / ".llama_ctrlui"
        self.config_file = self.config_dir / "config.json"
        self.config      = dict(DEFAULT_CONFIG)

    def load(self) -> dict:
        if not self.config_file.exists():
            self.save()
            return self.config
        try:
            with open(self.config_file, encoding="utf-8") as f:
                data = json.load(f)
            self.config = self._merge(DEFAULT_CONFIG, data)
        except Exception:
            pass
        return self.config

    def save(self, config=None):
        if config is not None:
            self.config = config
        self.config_dir.mkdir(parents=True, exist_ok=True)
        with open(self.config_file, "w", encoding="utf-8") as f:
            json.dump(self.config, f, ensure_ascii=False, indent=2)

    def get(self, key, default=None):
        obj = self.config
        for part in key.split("."):
            if isinstance(obj, dict) and part in obj:
                obj = obj[part]
            else:
                return default
        return obj

    def set(self, key, value):
        parts = key.split(".")
        obj = self.config
        for p in parts[:-1]:
            obj = obj.setdefault(p, {})
        obj[parts[-1]] = value

    @staticmethod
    def _merge(default, user):
        result = dict(default)
        for k, v in user.items():
            if k in result and isinstance(result[k], dict) and isinstance(v, dict):
                result[k] = ConfigManager._merge(result[k], v)
            else:
                result[k] = v
        return result
