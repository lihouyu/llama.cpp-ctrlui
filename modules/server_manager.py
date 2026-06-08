"""管理 llama-server 子进程的启动 / 停止 / 参数构建"""

import os
import subprocess
import psutil
from PyQt6.QtCore import QObject, pyqtSignal, QThread
from modules.i18n import tr, tr_format


def build_server_args(config: dict) -> list:
    """根据配置字典构建 llama-server 命令行参数列表"""
    exe = config.get("exe_path", "")
    args = [exe]

    if config.get("model"):
        args += ["-m", config["model"]]
    if config.get("mmproj"):
        args += ["--mmproj", config["mmproj"]]
        if config.get("mmproj_offload"):
            args += ["--mmproj-offload"]
        else:
            args += ["--no-mmproj-offload"]
    if config.get("host"):
        args += ["--host", config["host"]]
    if config.get("port"):
        args += ["--port", str(config["port"])]
    if config.get("ctx_size"):
        args += ["-c", str(config["ctx_size"])]
    ngl = config.get("ngl")
    if ngl is not None:
        if ngl == "all":
            args += ["-ngl", "all"]
        elif int(ngl) > 0:
            args += ["-ngl", str(ngl)]
    if config.get("flash_attn"):
        args += ["--flash-attn", "on"]
    else:
        args += ["--flash-attn", "off"]
    if config.get("mmap", True):
        args += ["--mmap"]
    else:
        args += ["--no-mmap"]
    if config.get("reasoning"):
        args += ["--reasoning", config["reasoning"]]
    if config.get("cache_k_type"):
        args += ["--cache-type-k", config["cache_k_type"]]
    if config.get("cache_v_type"):
        args += ["--cache-type-v", config["cache_v_type"]]

    # Spec 参数
    if config.get("spec_type"):
        args += ["--spec-type", config["spec_type"]]
    if config.get("spec_draft_model"):
        args += ["--spec-draft-model", config["spec_draft_model"]]
    spec_draft_ngl = config.get("spec_draft_ngl")
    if spec_draft_ngl is not None:
        if spec_draft_ngl == "all":
            args += ["--spec-draft-ngl", "all"]
        elif int(spec_draft_ngl) > 0:
            args += ["--spec-draft-ngl", str(spec_draft_ngl)]
    if config.get("spec_draft_n_max"):
        args += ["--spec-draft-n-max", str(config["spec_draft_n_max"])]
    if config.get("spec_draft_n_min"):
        args += ["--spec-draft-n-min", str(config["spec_draft_n_min"])]
    if config.get("spec_draft_cache_k"):
        args += ["--spec-draft-type-k", config["spec_draft_cache_k"]]
    if config.get("spec_draft_cache_v"):
        args += ["--spec-draft-type-v", config["spec_draft_cache_v"]]

    # 工具调用参数
    if config.get("chat_template_file"):
        args += ["--chat-template-file", config["chat_template_file"]]
    jinja = config.get("jinja")
    if jinja is True:
        args += ["--jinja"]
    elif jinja is False:
        args += ["--no-jinja"]

    extra = (config.get("extra_args") or "").strip()
    if extra:
        args += extra.split()

    return args


class ServerManager(QObject):
    """管理 llama-server 进程生命周期"""

    started = pyqtSignal(int)
    stopped = pyqtSignal()
    output  = pyqtSignal(str)
    error   = pyqtSignal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._process = None
        self._pid     = None

    def start(self, config: dict) -> bool:
        if self.is_running():
            self.error.emit(tr("llama-server 已在运行"))
            return False

        args = build_server_args(config)
        exe  = args[0]

        if not os.path.isfile(exe):
            self.error.emit(tr_format("可执行文件不存在：{}", exe))
            return False

        try:
            self._process = subprocess.Popen(
                args,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
            )
            self._pid = self._process.pid
            self.started.emit(self._pid)

            self._reader_thread = _OutputReader(self._process, self.output)
            self._reader_thread.start()
            return True

        except Exception as e:
            self.error.emit(tr_format("启动失败：{}", e))
            return False

    def stop(self) -> bool:
        if not self.is_running():
            return True
        proc = self._process
        pid  = self._pid
        try:
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/PID", str(pid), "/T"],
                    capture_output=True
                )
            else:
                proc.terminate()
                proc.wait(timeout=10)
            if proc.poll() is None:
                proc.kill()
            self._process = None
            self._pid     = None
            self.stopped.emit()
            return True
        except Exception as e:
            self.error.emit(tr_format("停止失败：{}", e))
            return False

    def is_running(self) -> bool:
        if self._process is None:
            return False
        return self._process.poll() is None

    @property
    def pid(self):
        return self._pid

    def get_process_info(self) -> "dict | None":
        if not self.is_running():
            return None
        try:
            p = psutil.Process(self._pid)
            return {
                "pid":         self._pid,
                "cpu_percent":  p.cpu_percent(interval=0.5),
                "memory_mb":    p.memory_info().rss / 1024 / 1024,
                "status":       str(p.status()),
            }
        except Exception:
            return None


class _OutputReader(QThread):
    def __init__(self, proc, qt_signal):
        super().__init__()
        self._proc      = proc
        self._qt_signal = qt_signal

    def run(self):
        try:
            for line in iter(self._proc.stdout.readline, ""):
                if not line:
                    break
                self._qt_signal.emit(line.rstrip("\n"))
        except Exception:
            pass
