"""将 llama-server 安装为 Linux systemd 服务（支持 system 和 user 级别）"""

import os
import shutil
import subprocess
from PyQt6.QtCore import QObject, pyqtSignal
from modules.i18n import tr, tr_format

SYSTEMD_UNIT_TEMPLATE = """[Unit]
Description=llama.cpp Server ({name})
After=network.target

[Service]
Type=simple
ExecStart={exe} {args}
WorkingDirectory={work_dir}
Restart=on-failure
RestartSec=5

[Install]
WantedBy={wanted_by}
"""


class LinuxServiceManager(QObject):
    """使用 systemd 将 llama-server 安装为系统服务。"""

    installed = pyqtSignal(str)
    removed = pyqtSignal(str)
    started = pyqtSignal(str)
    stopped = pyqtSignal(str)
    error = pyqtSignal(str)
    log = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)

    @staticmethod
    def is_available() -> bool:
        """检测 systemd 是否可用"""
        try:
            result = subprocess.run(
                ["systemctl", "--version"],
                capture_output=True, timeout=5
            )
            return result.returncode == 0
        except Exception:
            return False

    @staticmethod
    def _unit_path(service_name: str, user_level: bool) -> str:
        """返回 systemd unit 文件的路径"""
        if user_level:
            base = os.path.expanduser("~/.config/systemd/user")
        else:
            base = "/etc/systemd/system"
        return os.path.join(base, f"{service_name}.service")

    @staticmethod
    def _systemctl(user_level: bool) -> list:
        """返回 systemctl 命令前缀（写入操作，使用 pkexec 弹出 GUI 密码框）"""
        if user_level:
            return ["systemctl", "--user"]
        # pkexec: GUI 密码对话框，避免 sudo 在终端阻塞
        if shutil.which("pkexec"):
            return ["pkexec", "systemctl"]
        return ["sudo", "systemctl"]

    @staticmethod
    def _systemctl_ro(user_level: bool) -> list:
        """返回 systemctl 命令前缀（只读操作，无需 sudo）"""
        if user_level:
            return ["systemctl", "--user"]
        return ["systemctl"]

    # ── 公开 API ────────────────────────────────

    def install(self, service_name: str, llama_exe: str,
                llama_args: list, work_dir: str,
                user_level: bool = True) -> bool:
        """安装 systemd service 单元文件"""
        if not os.path.isfile(llama_exe):
            self.error.emit(tr_format("llama-server 不存在：{}", llama_exe))
            return False

        unit_path = self._unit_path(service_name, user_level)
        unit_content = SYSTEMD_UNIT_TEMPLATE.format(
            name=service_name,
            exe=llama_exe,
            args=" ".join(llama_args),
            work_dir=work_dir,
            wanted_by="default.target" if user_level else "multi-user.target",
        )

        try:
            if user_level:
                os.makedirs(os.path.dirname(unit_path), exist_ok=True)
                with open(unit_path, "w") as f:
                    f.write(unit_content)
            else:
                # 系统级：pkexec sh -c 合并 tee + daemon-reload，一次密码
                result = subprocess.run(
                    ["pkexec", "sh", "-c",
                     f"cat > {unit_path} && systemctl daemon-reload"],
                    input=unit_content,
                    capture_output=True, text=True, timeout=30
                )
                if result.returncode != 0:
                    err = result.stderr.strip() or tr("权限不足，已取消")
                    self.error.emit(tr_format("服务安装失败：{}", err))
                    return False

            # 重载 systemd 配置（用户级单独调用；系统级已在 pkexec 中完成）
            if user_level:
                cmd = self._systemctl(user_level)
                result = subprocess.run(
                    cmd + ["daemon-reload"],
                    capture_output=True, timeout=30
                )
                if result.returncode != 0:
                    err = self._decode(result.stderr)
                    self.error.emit(tr_format("daemon-reload 失败：{}", err))
                    return False

            level_text = tr("用户级") if user_level else tr("系统级")
            self.log.emit(tr_format("[systemd] 服务已安装: {} ({})", service_name, level_text))
            self.installed.emit(service_name)
            return True

        except Exception as e:
            self.error.emit(tr_format("服务安装失败：{}", e))
            return False

    def uninstall(self, service_name: str, user_level: bool = True) -> bool:
        """卸载 systemd service"""
        unit_path = self._unit_path(service_name, user_level)

        try:
            if user_level:
                # 用户级：stop + rm + daemon-reload 分步执行
                self.stop(service_name, user_level)
                if os.path.isfile(unit_path):
                    os.remove(unit_path)
                cmd = self._systemctl(user_level)
                subprocess.run(
                    cmd + ["daemon-reload"],
                    capture_output=True, timeout=30
                )
            else:
                # 系统级：合并 stop + rm + daemon-reload，一次 pkexec
                result = subprocess.run(
                    ["pkexec", "sh", "-c",
                     f"systemctl stop {service_name}; "
                     f"rm -f {unit_path}; "
                     f"systemctl daemon-reload"],
                    capture_output=True, timeout=30
                )
                if result.returncode != 0:
                    err = self._decode(result.stderr).strip() or tr("权限不足，已取消")
                    self.error.emit(tr_format("服务卸载失败：{}", err))
                    return False

            self.log.emit(tr_format("[systemd] 服务已卸载: {}", service_name))
            self.removed.emit(service_name)
            return True

        except Exception as e:
            self.error.emit(tr_format("服务卸载失败：{}", e))
            return False

    def start(self, service_name: str, user_level: bool = True) -> bool:
        """启动 systemd service"""
        try:
            cmd = self._systemctl(user_level)
            result = subprocess.run(
                cmd + ["start", service_name],
                capture_output=True, timeout=60
            )
            if result.returncode != 0:
                err = self._decode(result.stderr)
                self.error.emit(tr_format("服务启动失败：{}", err))
                return False

            self.log.emit(tr_format("[systemd] 服务已启动: {}", service_name))
            self.started.emit(service_name)
            return True

        except Exception as e:
            self.error.emit(tr_format("服务启动失败：{}", e))
            return False

    def stop(self, service_name: str, user_level: bool = True) -> bool:
        """停止 systemd service"""
        try:
            cmd = self._systemctl(user_level)
            result = subprocess.run(
                cmd + ["stop", service_name],
                capture_output=True, timeout=30
            )
            if result.returncode != 0:
                err = self._decode(result.stderr)
                # 服务未运行不算错误
                if "not loaded" not in err and "not active" not in err:
                    self.error.emit(tr_format("服务停止失败：{}", err))
                    return False

            self.log.emit(tr_format("[systemd] 服务已停止: {}", service_name))
            self.stopped.emit(service_name)
            return True

        except Exception as e:
            self.error.emit(tr_format("服务停止失败：{}", e))
            return False

    def status(self, service_name: str, user_level: bool = True) -> str:
        """
        查询服务状态。
        返回: SERVICE_RUNNING | SERVICE_STOPPED | NOT_INSTALLED | SYSTEMD_NOT_FOUND
        """
        try:
            cmd = self._systemctl_ro(user_level)
            result = subprocess.run(
                cmd + ["is-active", service_name],
                capture_output=True, timeout=10
            )
            out = self._decode(result.stdout).strip()

            if out == "active":
                return "SERVICE_RUNNING"
            elif out in ("inactive", "failed"):
                # is-active 对未安装的服务也返回 "inactive"，
                # 需要用 LoadState 区分"已安装但停止"和"未安装"
                lr = subprocess.run(
                    cmd + ["show", "--property=LoadState", "--value", service_name],
                    capture_output=True, timeout=10
                )
                load_state = self._decode(lr.stdout).strip()
                if load_state == "loaded":
                    return "SERVICE_STOPPED"
                return "NOT_INSTALLED"
            elif result.returncode != 0:
                return "NOT_INSTALLED"
            return out or "UNKNOWN"

        except FileNotFoundError:
            return "SYSTEMD_NOT_FOUND"
        except Exception:
            return "UNKNOWN"

    def is_enabled(self, service_name: str, user_level: bool = True) -> bool:
        """检查服务是否已启用（开机自启）"""
        try:
            cmd = self._systemctl_ro(user_level)
            result = subprocess.run(
                cmd + ["is-enabled", service_name],
                capture_output=True, timeout=10
            )
            return "enabled" in self._decode(result.stdout)
        except Exception:
            return False

    def enable(self, service_name: str, user_level: bool = True) -> bool:
        """启用服务开机自启"""
        try:
            cmd = self._systemctl(user_level)
            result = subprocess.run(
                cmd + ["enable", service_name],
                capture_output=True, timeout=30
            )
            if result.returncode != 0:
                self.error.emit(tr_format("启用失败：{}", self._decode(result.stderr)))
                return False
            return True
        except Exception as e:
            self.error.emit(tr_format("启用失败：{}", e))
            return False

    def disable(self, service_name: str, user_level: bool = True) -> bool:
        """禁用服务开机自启"""
        try:
            cmd = self._systemctl(user_level)
            result = subprocess.run(
                cmd + ["disable", service_name],
                capture_output=True, timeout=30
            )
            return result.returncode == 0
        except Exception:
            return False

    @staticmethod
    def _decode(data: bytes) -> str:
        """解码 subprocess 输出"""
        if not data:
            return ""
        for enc in ("utf-8", "gbk", "latin-1"):
            try:
                return data.decode(enc)
            except UnicodeDecodeError:
                continue
        return data.decode("utf-8", errors="replace")
