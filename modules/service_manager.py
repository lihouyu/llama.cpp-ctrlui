"""将 llama-server 安装为 Windows 服务（基于 NSSM）"""

import os
import re
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.request
import urllib.error
import zipfile
from PyQt6.QtCore import QObject, pyqtSignal
from modules.i18n import tr, tr_format


NSSM_VERSION = "2.24"
NSSM_URL_FALLBACK = f"http://nssm.cc/release/nssm-{NSSM_VERSION}.zip"


def _resolve_nssm_url() -> str:
    """从 nssm.cc 下载页面自动获取最新版本下载链接，失败则返回默认地址。"""
    fallback = NSSM_URL_FALLBACK
    html = None

    for scheme in ("https", "http"):
        try:
            req = urllib.request.Request(
                f"{scheme}://nssm.cc/download",
                headers={"User-Agent": "Mozilla/5.0"}
            )
            ctx = None
            if scheme == "https":
                ctx = ssl.create_default_context()
                ctx.check_hostname = False
                ctx.verify_mode = ssl.CERT_NONE
            with urllib.request.urlopen(req, timeout=15, context=ctx) as resp:
                html = resp.read().decode("utf-8", errors="replace")
            break
        except Exception:
            continue

    if html:
        links = re.findall(r'https?://[^"\s>]*nssm[^"\s>]*\.zip', html)
        if links:
            # 按版本号排序选最新：major.minor.patch
            def _ver(link):
                m = re.search(r'nssm-(\d+)\.(\d+)(?:-(\d+))?', link)
                if m:
                    return (int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))
                return (0, 0, 0)

            return max(links, key=_ver)

    return fallback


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


def download_nssm(tools_dir: str, on_progress=None) -> str:
    """下载 NSSM 并解压，返回 nssm.exe 完整路径。
    on_progress(downloaded_bytes, total_bytes, pct_str) 用于报告进度。"""
    os.makedirs(tools_dir, exist_ok=True)
    zip_path = os.path.join(tools_dir, "nssm.zip")

    url = _resolve_nssm_url()
    print(f"[NSSM] 正在下载 NSSM ({url}) ...")

    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})

    with urllib.request.urlopen(req, timeout=60, context=ctx) as resp:
        total = int(resp.headers.get("Content-Length", 0))
        downloaded = 0
        with open(zip_path, "wb") as f:
            while True:
                chunk = resp.read(64 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                downloaded += len(chunk)
                if on_progress:
                    if total > 0:
                        pct = min(downloaded / total * 100, 100)
                        on_progress(downloaded, total, f"{pct:.0f}%")
                    else:
                        on_progress(downloaded, total, f"{downloaded / 1024:.0f}KB")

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

            # 进度回调：通过 log 信号 + 刷新事件循环保持 UI 响应
            last_report = [0]
            def _progress(downloaded, total, pct_msg):
                self.log.emit(tr_format("[NSSM] 下载中: {}", pct_msg))
                # 每 10% 刷新一次 UI，避免频繁 processEvents
                if total > 0 and downloaded - last_report[0] >= total // 10:
                    last_report[0] = downloaded
                    from PyQt6.QtWidgets import QApplication
                    QApplication.processEvents()

            dest = download_nssm(tools_dir, on_progress=_progress)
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
        result = subprocess.run([nssm] + args, capture_output=True)
        result.stdout = self._decode_nssm_output(result.stdout)
        result.stderr = self._decode_nssm_output(result.stderr)
        return result

    @staticmethod
    def _decode_nssm_output(data: bytes) -> str:
        """解码 NSSM 输出。NSSM 在 Windows 上可能输出 UTF-16LE 或系统编码。"""
        if not data:
            return ""
        # 检测 UTF-16LE：每两个字节的第二个字节为 0x00（针对纯 ASCII 输出）
        if len(data) >= 2 and data[1] == 0 and len(data) % 2 == 0:
            try:
                return data.decode("utf-16-le")
            except UnicodeDecodeError:
                pass
        # 尝试 UTF-8，再尝试系统编码，最后降级
        for enc in ("utf-8", "gbk"):
            try:
                return data.decode(enc)
            except UnicodeDecodeError:
                continue
        return data.decode("utf-8", errors="replace")

    @staticmethod
    def _run_elevated(args: list) -> subprocess.CompletedProcess:
        """以管理员权限运行命令（触发 UAC 弹窗），捕获 stdout/stderr。"""
        if sys.platform != "win32":
            return subprocess.run(args, capture_output=True)

        import ctypes
        from ctypes import wintypes

        tmp_dir = tempfile.gettempdir()
        pid = os.getpid()
        out_file = os.path.join(tmp_dir, f"nssm_out_{pid}.txt")

        try:
            os.unlink(out_file)
        except OSError:
            pass

        cmd_line = subprocess.list2cmdline(args)

        # 将命令写入临时批处理文件，避免 ShellExecuteExW 的参数字符串转义问题
        bat_path = os.path.join(tmp_dir, f"nssm_elevate_{pid}.bat")
        with open(bat_path, "w", encoding="ascii") as f:
            f.write(f'@echo off\r\n')
            f.write(f'{cmd_line} >"{out_file}" 2>&1\r\n')

        # ShellExecuteExW 直接调用 -- 触发 UAC 提权弹窗
        SEE_MASK_NOCLOSEPROCESS = 0x00000040

        class SHELLEXECUTEINFOW(ctypes.Structure):
            _fields_ = [
                ("cbSize",        wintypes.DWORD),
                ("fMask",         wintypes.DWORD),
                ("hwnd",          wintypes.HWND),
                ("lpVerb",        wintypes.LPCWSTR),
                ("lpFile",        wintypes.LPCWSTR),
                ("lpParameters",  wintypes.LPCWSTR),
                ("lpDirectory",   wintypes.LPCWSTR),
                ("nShow",         ctypes.c_int),
                ("hInstApp",      wintypes.HINSTANCE),
                ("lpIDList",      ctypes.c_void_p),
                ("lpClass",       wintypes.LPCWSTR),
                ("hkeyClass",     wintypes.HKEY),
                ("dwHotKey",      wintypes.DWORD),
                ("hIconOrMonitor", wintypes.HANDLE),
                ("hProcess",      wintypes.HANDLE),
            ]

        sei = SHELLEXECUTEINFOW()
        sei.cbSize = ctypes.sizeof(sei)
        sei.fMask = SEE_MASK_NOCLOSEPROCESS
        sei.lpVerb = "runas"
        sei.lpFile = bat_path
        sei.nShow = 0  # SW_HIDE

        if not ctypes.windll.shell32.ShellExecuteExW(ctypes.byref(sei)):
            rc = ctypes.GetLastError()
            if rc == 1223:  # ERROR_CANCELLED: 用户点击了 UAC 的"否"
                return subprocess.CompletedProcess(args, 1223, "", tr("用户取消了提权"))
            return subprocess.CompletedProcess(args, 1, "", f"ShellExecuteEx 失败 (错误码: {rc})")

        hProcess = sei.hProcess
        # 等待提权进程结束（最长 120 秒）
        ctypes.windll.kernel32.WaitForSingleObject(hProcess, 120000)

        exit_code = wintypes.DWORD(0)
        ctypes.windll.kernel32.GetExitCodeProcess(hProcess, ctypes.byref(exit_code))
        ctypes.windll.kernel32.CloseHandle(hProcess)

        # 读取输出文件
        stdout = ""
        if os.path.isfile(out_file):
            with open(out_file, "rb") as fh:
                stdout = ServiceManager._decode_nssm_output(fh.read())

        try:
            os.unlink(out_file)
        except OSError:
            pass
        try:
            os.unlink(bat_path)
        except OSError:
            pass

        return subprocess.CompletedProcess(args, exit_code.value, stdout, "")

    @staticmethod
    def _is_access_denied(text: str) -> bool:
        """检测错误信息是否为 OpenService 权限不足。"""
        return any(kw in text for kw in ("OpenService", "OpenSCManager")) and \
               any(kw in text for kw in ("拒绝访问", "Access is denied", "Access denied"))

    # ── 公开 API ────────────────────────────────

    def install(self, service_name, llama_exe, llama_args, work_dir) -> bool:
        if not os.path.isfile(llama_exe):
            self.error.emit(tr_format("llama-server.exe 不存在：{}", llama_exe))
            return False

        try:
            cmd = [service_name, llama_exe] + llama_args
            ret = self._run_nssm(["install"] + cmd, require_download=True)

            if ret.returncode != 0:
                err_msg = ret.stderr or ret.stdout
                if self._is_access_denied(err_msg):
                    self.log.emit(tr("[NSSM] 需要管理员权限，正在请求提权..."))
                    ret = self._run_elevated([self._nssm_path, "install"] + cmd)
                    if ret.returncode != 0:
                        self.error.emit(tr_format("服务安装失败：{}", ret.stderr or ret.stdout))
                        return False
                else:
                    self.error.emit(tr_format("服务安装失败：{}", err_msg))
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
                err_msg = ret.stderr or ret.stdout
                if self._is_access_denied(err_msg):
                    self.log.emit(tr("[NSSM] 需要管理员权限，正在请求提权..."))
                    ret = self._run_elevated([self._nssm_path, "remove", service_name, "confirm"])
                    if ret.returncode != 0:
                        self.error.emit(tr_format("服务卸载失败：{}", ret.stderr or ret.stdout))
                        return False
                else:
                    self.error.emit(tr_format("服务卸载失败：{}", err_msg))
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
                err_msg = ret.stderr or ret.stdout
                if self._is_access_denied(err_msg):
                    self.log.emit(tr("[NSSM] 需要管理员权限，正在请求提权..."))
                    ret = self._run_elevated([self._nssm_path, "start", service_name])
                    if ret.returncode != 0:
                        self.error.emit(tr_format("服务启动失败：{}", ret.stderr or ret.stdout))
                        return False
                else:
                    self.error.emit(tr_format("服务启动失败：{}", err_msg))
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
                err_msg = ret.stderr or ret.stdout
                if self._is_access_denied(err_msg):
                    self.log.emit(tr("[NSSM] 需要管理员权限，正在请求提权..."))
                    ret = self._run_elevated([self._nssm_path, "stop", service_name])
                    if ret.returncode != 0:
                        self.error.emit(tr_format("服务停止失败：{}", ret.stderr or ret.stdout))
                        return False
                else:
                    self.error.emit(tr_format("服务停止失败：{}", err_msg))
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
        elif ret.returncode != 0:
            return "NOT_INSTALLED"
        return out or "UNKNOWN"

    def is_available(self) -> bool:
        """NSSM 是否可用（仅检查，不下载）。"""
        return self._ensure_nssm(require_download=False) is not None

    def version(self) -> str:
        """获取 NSSM 版本号，不可用时返回空字符串。"""
        import re
        try:
            # nssm 没有专用的 version 子命令，用任意无效命令触发 help 输出
            ret = self._run_nssm(["--version"], require_download=False)
        except RuntimeError:
            return ""
        # help 输出包含 "Version 2.24 64-bit, ..." 格式的版本信息
        out = (ret.stdout or "") + (ret.stderr or "")
        m = re.search(r"Version\s+(\S+)", out)
        return m.group(1) if m else ""
