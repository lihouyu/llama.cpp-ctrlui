"""获取 llama.cpp GitHub Releases 列表（包含全部 assets）"""

import json
import urllib.request
import urllib.error
from PyQt6.QtCore import QObject, pyqtSignal, QRunnable
from modules.i18n import tr, tr_format

GITHUB_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=30"


class VersionFetchWorker(QRunnable):
    """后台获取 release 列表的 worker"""

    class Signals(QObject):
        finished = pyqtSignal(list)
        error    = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.signals = self.Signals()

    def run(self):
        try:
            req = urllib.request.Request(GITHUB_API)
            req.add_header("Accept", "application/vnd.github+json")
            req.add_header("X-GitHub-Api-Version", "2022-11-28")
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = resp.read().decode("utf-8")

            releases = json.loads(body)
            if not isinstance(releases, list):
                self.signals.error.emit(tr("API 返回格式异常"))
                return

            result = []
            for r in releases:
                assets = r.get("assets", [])
                result.append({
                    "tag":        r.get("tag_name", ""),
                    "name":       r.get("name", r.get("tag_name", "")),
                    "body":       (r.get("body") or "")[:2000],
                    "html_url":   r.get("html_url", ""),
                    "assets":     [
                        {
                            "name": a.get("name"),
                            "url":  a.get("browser_download_url"),
                            "size": a.get("size", 0),
                        }
                        for a in assets
                    ],
                    "prerelease": r.get("prerelease", False),
                })
            self.signals.finished.emit(result)

        except urllib.error.URLError as e:
            self.signals.error.emit(tr_format("网络请求失败: {}", e.reason))
        except json.JSONDecodeError:
            self.signals.error.emit(tr("JSON 解析失败，API 响应异常"))
        except Exception as e:
            self.signals.error.emit(tr_format("获取失败: {}", e))


def get_local_versions(install_dir: str) -> list:
    """获取已安装的版本目录列表"""
    import os
    if not os.path.isdir(install_dir):
        return []
    return sorted([
        d for d in os.listdir(install_dir)
        if os.path.isdir(os.path.join(install_dir, d))
    ])
