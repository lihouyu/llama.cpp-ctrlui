"""将 llama-server 安装为 Windows 服务（基于 NSSM）"""

import os
import shutil
import subprocess
import urllib.request
import urllib.error
import zipfile
from PyQt6.QtCore import QObject, pyqtSignal
from modules.i18n import tr, tr_format


NSSM_VERSION = "2.24"
NSSM_URL = f"https://nssm.cc/release/nssm-{NSSM_VERSION}.zip"


def _nssm_exe() -> "str | None":
    """返回 NSSM 可执行文件路径；若未找到则返回 None"""
    nssm = shutil.which("nssm.exe") or shutil.which("nssm")
    if nssm:
        return nssm
    local = os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "..", "tools", "nssm.exe"
    )
    local = os.path.abspath(local)
    if os.path.isfile(local):
        return local
    return None


def download_nssm(tools_dir: str) -> str:
    """下载 NSSM 并解压，返回 nssm.exe 完整路径。"""
    os.makedirs(tools_dir, exist_ok=True)
    zip_path = os.path.join(tools_dir, "nssm.zip")

    print("[NSSM] 正在下载 NSSM ...")
    urllib.request.urlretrieve(NSSM_URL, zip_path)

    with zipfile.ZipFile(zip_path, "r") as zf:
        candidates = [f for f in zf.namelist() if f.endswith("nssm.exe")]
        if not candidates:
            raise RuntimeError("NSSM zip 中未找到 nssm.exe")
        exe_in_zip = candidates[0]
        for c in candidates:
            if "win64" in c:
                exe_in_zip = c
                break
        zf.extract(exe_in_zip, tools_dir)

    tools_dir_abs = os.path.abspath(tools_dir)
    os.makedirs(tools_dir_abs, exist_ok=True)

    src = os.path.join(tools_dir, exe_in_zip)
    dest = os.path.join(tools_dir_abs, "nssm.exe")
    shutil.move(src, dest)

    try:
        os.remove(zip_path)
        top_dir = os.path.join(
            tools_dir,
            os.path.dirname(exe_in_zip).split("/")[0]
        )
        if os.path.isdir(top_dir):
            shutil.rmtree(top_dir, ignore_errors=True)
    except Exception:
        pass

    return dest


class ServiceManager(QObject):
    """使用 NSSM 将 llama-server 安装 / 卸载为 Windows 服务。"""

    installed = pyqtSignal(str)
    removed  = pyqtSignal(str)
    started  = pyqtSignal(str)
    stopped  = pyqtSignal(str)
    error    = pyqtSignal(str)
    log      = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._nssm_path = None

    def _ensure_nssm(self, require_download=False) -> "str | None":
        """
        返回 nssm.exe 路径。
        - require_download=False: 仅检测，不下载（用于 status 查询）
        - require_download=True:  如果未找到则下载（用于 install/start/stop）
        返回 None 表示 NSSM 不可用。
        """
        if self._nssm_path:
            return self._nssm_path

        nssm = _nssm_exe()
        if nssm:
            self._nssm_path = nssm
            return nssm

        if not require_download:
            return None

        tools_dir = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "..", "tools"
        )
        try:
            self.log.emit(tr("[NSSM] 未找到 NSSM，正在自动下载..."))
            dest = download_nssm(tools_dir)
            self._nssm_path = dest
            self.log.emit(f"[NSSM] 下载完成: {dest}")
            return dest
        except urllib.error.HTTPError as e:
            msg = tr_format("NSSM 下载失败（HTTP {}）。\n请手动下载 NSSM 放到 tools/nssm.exe，或稍后重试。\n下载页: https://nssm.cc/download", e.code)
            self.error.emit(msg)
            return None
        except Exception as e:
            self.error.emit(tr_format("NSSM 准备失败: {}", e))
            return None

    def _run_nssm(self, args: list, require_download=True) -> subprocess.CompletedProcess:
        """运行 nssm 命令。require_download 控制是否自动下载缺失的 NSSM。"""
        nssm = self._ensure_nssm(require_download=require_download)
        if not nssm:
            raise RuntimeError("NSSM 不可用")
        return subprocess.run([nssm] + args, capture_output=True, text=True)

    # ── 公开 API ────────────────────────────────

    def install(self, service_name, llama_exe, llama_args, work_dir) -> bool:
        if not os.path.isfile(llama_exe):
            self.error.emit(tr_format("llama-server.exe 不存在：{}", llama_exe))
            return False

        try:
            cmd = [service_name, llama_exe] + llama_args
            ret = self._run_nssm(["install"] + cmd, require_download=True)

            if ret.returncode != 0:
                self.error.emit(tr_format("服务安装失败：{}", ret.stderr or ret.stdout))
                return False

            self._run_nssm(["set", service_name, "AppDirectory", work_dir])
            self._run_nssm([
                "set", service_name, "DisplayName",
                f"llama.cpp Server ({service_name})"
            ])
            self._run_nssm([
                "set", service_name, "Description",
                "llama.cpp local LLM inference server"
            ])

            self.log.emit(f"[NSSM] 服务安装成功：{service_name}")
            self.installed.emit(service_name)
            return True

        except RuntimeError as e:
            self.error.emit(str(e))
            return False

    def uninstall(self, service_name: str) -> bool:
        try:
            ret = self._run_nssm(["remove", service_name, "confirm"])
            if ret.returncode != 0:
                self.error.emit(tr_format("服务卸载失败：{}", ret.stderr or ret.stdout))
                return False
            self.log.emit(f"[NSSM] 服务卸载成功：{service_name}")
            self.removed.emit(service_name)
            return True
        except RuntimeError as e:
            self.error.emit(str(e))
            return False

    def start(self, service_name: str) -> bool:
        try:
            ret = self._run_nssm(["start", service_name])
            if ret.returncode != 0:
                self.error.emit(tr_format("服务启动失败：{}", ret.stderr or ret.stdout))
                return False
            self.log.emit(f"[NSSM] 服务启动成功：{service_name}")
            self.started.emit(service_name)
            return True
        except RuntimeError as e:
            self.error.emit(str(e))
            return False

    def stop(self, service_name: str) -> bool:
        try:
            ret = self._run_nssm(["stop", service_name])
            if ret.returncode != 0:
                self.error.emit(tr_format("服务停止失败：{}", ret.stderr or ret.stdout))
                return False
            self.log.emit(f"[NSSM] 服务停止成功：{service_name}")
            self.stopped.emit(service_name)
            return True
        except RuntimeError as e:
            self.error.emit(str(e))
            return False

    def status(self, service_name: str) -> str:
        """
        查询服务状态。不会自动下载 NSSM。
        返回: SERVICE_RUNNING | SERVICE_STOPPED | NOT_INSTALLED | NSSM_NOT_FOUND
        """
        try:
            ret = self._run_nssm(["status", service_name], require_download=False)
        except RuntimeError:
            return "NSSM_NOT_FOUND"

        out = (ret.stdout or "").strip().upper()
        if "RUNNING" in out:
            return "SERVICE_RUNNING"
        elif "STOPPED" in out or "PAUSED" in out:
            return "SERVICE_STOPPED"
        elif ret.returncode != 0 and ("not" in out.lower() or "not found" in out.lower()):
            return "NOT_INSTALLED"
        return out or "UNKNOWN"
