# -*- coding: utf-8 -*-
"""llama.cpp Control UI - 主窗口"""

import os
import sys
import struct
import shutil
import time
import zipfile
import tarfile
import urllib.request
from pathlib import Path

from PyQt6.QtWidgets import (
    QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QTabWidget, QLabel, QLineEdit, QPushButton,
    QComboBox, QSpinBox, QDoubleSpinBox, QSlider, QCheckBox,
    QPlainTextEdit, QTextBrowser, QFileDialog, QMessageBox,
    QListWidget, QListWidgetItem, QFormLayout, QStatusBar,
    QTableWidget, QTableWidgetItem, QAbstractItemView,
    QHeaderView,
)
from PyQt6.QtCore import Qt, QThread, pyqtSignal, QTimer, QThreadPool, QRunnable, QObject
from PyQt6.QtGui import QTextCursor, QIcon

from modules.version_fetcher import VersionFetchWorker, get_local_versions
from modules.model_downloader import DownloadWorker, search_modelscope, list_gguf_files
from modules.server_manager import ServerManager, build_server_args
from modules.service_manager import ServiceManager
from modules.linux_service_manager import LinuxServiceManager
from modules.config_manager import ConfigManager
from modules.i18n import tr, tr_format
from modules.theme_manager import get_theme_names, apply_theme


# ─────────────────────────────────────────────
# 下载线程：llama.cpp Release zip
# ─────────────────────────────────────────────

class ReleaseDownloader(QThread):
    progress = pyqtSignal(int, int)
    finished = pyqtSignal(str)
    error    = pyqtSignal(str)
    cancelled = pyqtSignal()

    def __init__(self, url, target):
        super().__init__()
        self.url = url
        self.target = target
        self._cancelled = False

    def cancel(self):
        self._cancelled = True

    def run(self):
        try:
            import requests
            os.makedirs(os.path.dirname(self.target), exist_ok=True)
            response = requests.get(self.url, stream=True, timeout=300)
            total = int(response.headers.get('content-length', 0))
            downloaded = 0
            with open(self.target, 'wb') as f:
                for chunk in response.iter_content(chunk_size=8192):
                    if self._cancelled:
                        break
                    if chunk:
                        f.write(chunk)
                        downloaded += len(chunk)
                        self.progress.emit(downloaded, total)
            if self._cancelled:
                if os.path.exists(self.target):
                    os.remove(self.target)
                self.cancelled.emit()
            elif total > 0 and downloaded < total:
                # 下载不完整（连接中断或服务器提前关闭）
                if os.path.exists(self.target):
                    os.remove(self.target)
                self.error.emit(
                    f"下载不完整：已接收 {downloaded / (1024*1024):.1f} MB，"
                    f"应为 {total / (1024*1024):.1f} MB"
                )
            else:
                self.finished.emit(self.target)
        except Exception as e:
            if not self._cancelled:
                self.error.emit(str(e))


# ─────────────────────────────────────────────
# 模型搜索Worker（支持分页和排序）
# ─────────────────────────────────────────────

class ModelSearchWorker(QRunnable):
    class Signals(QObject):
        finished = pyqtSignal(dict)
        error = pyqtSignal(str)
    
    def __init__(self, keyword, page_number, sort_by="id", order="desc", page_size=10):
        super().__init__()
        self.keyword = keyword
        self.page_number = page_number
        self.sort_by = sort_by
        self.order = order
        self.page_size = page_size
        self.signals = self.Signals()
        
    def run(self):
        try:
            result = search_modelscope(self.keyword, self.page_number, self.page_size, self.sort_by, self.order)
            self.signals.finished.emit(result)
        except Exception as e:
            self.signals.error.emit(str(e))


# ─────────────────────────────────────────────
# GGUF文件获取Worker
# ─────────────────────────────────────────────

class GGUFFetchWorker(QRunnable):
    class Signals(QObject):
        finished = pyqtSignal(list)
    
    def __init__(self, model_id):
        super().__init__()
        self.model_id = model_id
        self.signals = self.Signals()
        
    def run(self):
        files = list_gguf_files(self.model_id)
        self.signals.finished.emit(files)


# ─────────────────────────────────────────────
# GGUF 元数据解析
# ─────────────────────────────────────────────

def _read_gguf_metadata(filepath: str) -> dict:
    """从 GGUF 文件中读取元数据，返回 {context_length, layer_count}"""
    result = {}
    try:
        with open(filepath, "rb") as f:
            magic = f.read(4)
            if magic != b"GGUF":
                return result
            version = struct.unpack("<I", f.read(4))[0]
            if version < 2 or version > 3:
                return result
            tensor_count = struct.unpack("<Q", f.read(8))[0]
            kv_count = struct.unpack("<Q", f.read(8))[0]
            arch = None
            for _ in range(kv_count):
                key_len = struct.unpack("<Q", f.read(8))[0]
                key = f.read(key_len).decode("utf-8", errors="replace")
                vtype = struct.unpack("<I", f.read(4))[0]
                if key == "general.architecture" and vtype == 8:  # STRING
                    vl = struct.unpack("<Q", f.read(8))[0]
                    arch = f.read(vl).decode("utf-8", errors="replace")
                    continue
                if arch and key == f"{arch}.context_length":
                    if vtype == 4:  # UINT32
                        result["context_length"] = struct.unpack("<I", f.read(4))[0]
                        continue
                    elif vtype == 10:  # UINT64
                        result["context_length"] = struct.unpack("<Q", f.read(8))[0]
                        continue
                if arch and key == f"{arch}.block_count":
                    if vtype == 4:
                        result["layer_count"] = struct.unpack("<I", f.read(4))[0]
                        continue
                    elif vtype == 10:
                        result["layer_count"] = struct.unpack("<Q", f.read(8))[0]
                        continue
                # skip value
                if vtype == 0: f.read(1)
                elif vtype == 1: f.read(1)
                elif vtype == 2: f.read(2)
                elif vtype == 3: f.read(2)
                elif vtype == 4: f.read(4)
                elif vtype == 5: f.read(4)
                elif vtype == 6: f.read(4)
                elif vtype == 7: f.read(1)
                elif vtype == 8:
                    vl = struct.unpack("<Q", f.read(8))[0]
                    f.read(vl)
                elif vtype == 9:  # ARRAY
                    atype = struct.unpack("<I", f.read(4))[0]
                    alen = struct.unpack("<Q", f.read(8))[0]
                    type_sizes = {0:1,1:1,2:2,3:2,4:4,5:4,6:4,7:1,10:8,11:8,12:8}
                    if atype == 8:  # STRING array
                        for _ in range(alen):
                            sl = struct.unpack("<Q", f.read(8))[0]
                            f.read(sl)
                    elif atype in type_sizes:
                        f.read(type_sizes[atype] * alen)
                    else:
                        return result
                elif vtype == 10: f.read(8)
                elif vtype == 11: f.read(8)
                elif vtype == 12: f.read(8)
                else:
                    return result
    except Exception:
        pass
    return result


# ─────────────────────────────────────────────
# 主窗口
# ─────────────────────────────────────────────

class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.cfg = ConfigManager()
        self.cfg.load()
        self.server_mgr  = ServerManager(self)
        self.service_mgr = ServiceManager(self)
        self.linux_svc_mgr = LinuxServiceManager(self)
        self.thread_pool = QThreadPool()

        self._setup_ui()
        self._connect_signals()
        self._load_config_to_ui()
        self._refresh_all()
        self._update_cmd_preview()
        self._sync_server_btn_state()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._sync_server_btn_state)
        self._timer.timeout.connect(self._refresh_service_status)
        self._timer.timeout.connect(self._refresh_linux_service_status)
        self._timer.start(3000)

    # ═══════════ UI 构建 ═══════════

    def _setup_ui(self):
        self.setWindowTitle("llama.cpp Control UI")
        icon_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "app.ico")
        if os.path.isfile(icon_path):
            self.setWindowIcon(QIcon(icon_path))
        self.resize(980, 720)
        self.setMinimumSize(800, 600)
        tabs = QTabWidget()

        # ── Tab 1: 版本管理 ────────────────────
        tv = QWidget()
        vl = QVBoxLayout(tv)
        h1 = QHBoxLayout()
        h1.addWidget(QLabel(tr("安装目录:")))
        self.install_dir = QLineEdit()
        h1.addWidget(self.install_dir, 1)
        b = QPushButton(tr("浏览..."))
        b.clicked.connect(lambda checked=False: self._browse("install_dir"))
        h1.addWidget(b)
        vl.addLayout(h1)

        self.btn_fetch = QPushButton(tr("刷新版本列表（GitHub Releases）"))
        self.btn_fetch.clicked.connect(self._fetch_versions)
        vl.addWidget(self.btn_fetch)

        # 版本列表和Assets列表左右排列
        h_ver_asset = QHBoxLayout()
        
        # 版本列表部分
        v_ver = QVBoxLayout()
        v_ver.addWidget(QLabel(tr("可用版本:")))
        self.ver_list = QListWidget()
        v_ver.addWidget(self.ver_list, 1)
        h_ver_asset.addLayout(v_ver, 1)
        
        # Assets列表部分
        v_asset = QVBoxLayout()
        v_asset.addWidget(QLabel(tr("该版本的 Assets（选择要下载的文件）:")))
        self.asset_list = QListWidget()
        v_asset.addWidget(self.asset_list, 1)
        h_ver_asset.addLayout(v_asset, 1)

        vl.addLayout(h_ver_asset, 3)

        # Release Notes
        self.release_notes = QTextBrowser()
        self.release_notes.setOpenExternalLinks(True)
        self.release_notes.setMaximumHeight(150)
        self.release_notes.setPlaceholderText(tr("选择版本后显示 Release Notes..."))
        vl.addWidget(QLabel(tr("Release Notes:")))
        vl.addWidget(self.release_notes)

        vl.addWidget(QLabel(tr("已安装:")))
        self.local_ver = QComboBox()
        vl.addWidget(self.local_ver)

        h2 = QHBoxLayout()
        b1 = QPushButton(tr("下载选中资产"))
        b1.clicked.connect(self._download_ver)
        b2 = QPushButton(tr("删除选中版本"))
        b2.clicked.connect(self._delete_ver)
        self.btn_cancel_ver_dl = QPushButton(tr("取消下载"))
        self.btn_cancel_ver_dl.clicked.connect(self._cancel_ver_download)
        self.btn_cancel_ver_dl.setEnabled(False)
        h2.addWidget(b1)
        h2.addWidget(b2)
        h2.addWidget(self.btn_cancel_ver_dl)
        vl.addLayout(h2)

        tabs.addTab(tv, tr("llama.cpp 版本"))

        # ── Tab 2: 模型管理 ────────────────────
        tm = QWidget()
        ml = QVBoxLayout(tm)
        h3 = QHBoxLayout()
        h3.addWidget(QLabel(tr("模型目录:")))
        self.model_dir = QLineEdit()
        h3.addWidget(self.model_dir, 1)
        b3 = QPushButton(tr("浏览..."))
        b3.clicked.connect(lambda checked=False: self._browse("model_dir"))
        h3.addWidget(b3)
        ml.addLayout(h3)

        h4 = QHBoxLayout()
        h4.addWidget(QLabel(tr("ModelScope 搜索:")))
        self.search_kw = QLineEdit()
        self.search_kw.setPlaceholderText(tr("关键词, 如 Qwen3 GGUF"))
        h4.addWidget(self.search_kw, 1)
        h4.addWidget(QLabel(tr("排序:")))
        self.sort_combo = QComboBox()
        self.sort_combo.addItems([tr("模型ID"), tr("下载量")])
        self.sort_combo.setCurrentText(tr("下载量"))
        h4.addWidget(self.sort_combo)
        h4.addWidget(QLabel(tr("顺序:")))
        self.order_combo = QComboBox()
        self.order_combo.addItems([tr("升序"), tr("降序")])
        self.order_combo.setCurrentText(tr("降序"))
        h4.addWidget(self.order_combo)
        b4 = QPushButton(tr("搜索"))
        b4.clicked.connect(self._search_models)
        h4.addWidget(b4)
        ml.addLayout(h4)

        # 模型列表和GGUF文件列表左右排列
        h_model_gguf = QHBoxLayout()
        
        # 模型列表部分 - 使用表格
        v_model = QVBoxLayout()
        v_model.addWidget(QLabel(tr("搜索结果 (GGUF模型):")))
        self.model_table = QTableWidget()
        self.model_table.setColumnCount(2)
        self.model_table.setHorizontalHeaderLabels([tr("模型ID"), tr("下载量")])
        self.model_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.model_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.model_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.model_table.verticalScrollBar().valueChanged.connect(self._on_model_scroll)
        # 设置列宽度：模型ID占4/5，下载量占1/5
        self.model_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.model_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.model_table.setColumnWidth(1, 80)
        v_model.addWidget(self.model_table, 1)
        
        # 状态提示
        self.model_search_status = QLabel("")
        v_model.addWidget(self.model_search_status)
        
        h_model_gguf.addLayout(v_model, 1)
        
        # GGUF文件列表部分 - 使用表格
        v_gguf = QVBoxLayout()
        v_gguf.addWidget(QLabel(tr("GGUF 文件 (选择要下载的):")))
        self.gguf_table = QTableWidget()
        self.gguf_table.setColumnCount(2)
        self.gguf_table.setHorizontalHeaderLabels([tr("文件名"), tr("大小")])
        self.gguf_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.gguf_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.gguf_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        # 设置列宽度：文件名占4/5，大小占1/5
        self.gguf_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.gguf_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        self.gguf_table.setColumnWidth(1, 80)
        v_gguf.addWidget(self.gguf_table, 1)
        self.gguf_status = QLabel("")
        v_gguf.addWidget(self.gguf_status)
        h_model_gguf.addLayout(v_gguf, 1)
        
        # 空闲时随机显示文艺内容
        self._idle_quotes = [
            "千里之行，始于足下 —— 老子",
            "路漫漫其修远兮，吾将上下而求索 —— 屈原",
            "不畏浮云遮望眼，自缘身在最高层 —— 王安石",
            "山重水复疑无路，柳暗花明又一村 —— 陆游",
            "长风破浪会有时，直挂云帆济沧海 —— 李白",
            "博观而约取，厚积而薄发 —— 苏轼",
            "纸上得来终觉浅，绝知此事要躬行 —— 陆游",
            "业精于勤荒于嬉，行成于思毁于随 —— 韩愈",
            "宝剑锋从磨砺出，梅花香自苦寒来",
            "海纳百川，有容乃大 —— 林则徐",
            "学而不思则罔，思而不学则殆 —— 孔子",
            "知之者不如好之者，好之者不如乐之者 —— 孔子",
            "吾生也有涯，而知也无涯 —— 庄子",
            "独学而无友，则孤陋而寡闻 —— 礼记",
            "温故而知新，可以为师矣 —— 孔子",
        ]
        self._idle_timer = QTimer(self)
        self._idle_timer.timeout.connect(self._show_idle_quote)
        self._idle_timer.start(8000)  # 每8秒切换
        self._show_idle_quote()
        
        # 分页状态
        self.model_search_keyword = ""
        self.model_current_page = 1
        self.model_is_loading = False
        self.model_has_more = True
        
        ml.addLayout(h_model_gguf, 2)

        self.btn_dl_model = QPushButton(tr("下载选中的GGUF文件"))
        self.btn_dl_model.clicked.connect(self._dl_model)
        ml.addWidget(self.btn_dl_model)

        # 模型下载取消按钮
        self.btn_cancel_dl = QPushButton(tr("取消下载"))
        self.btn_cancel_dl.clicked.connect(self._cancel_model_download)
        self.btn_cancel_dl.setEnabled(False)
        ml.addWidget(self.btn_cancel_dl)

        ml.addWidget(QLabel(tr("本地 GGUF:")))
        h_local = QHBoxLayout()
        self.local_model = QComboBox()
        self.local_model.currentIndexChanged.connect(self._on_local_model_changed)
        h_local.addWidget(self.local_model, 1)
        b5 = QPushButton(tr("刷新"))
        b5.clicked.connect(self._refresh_local_models)
        h_local.addWidget(b5)
        self.btn_del_model = QPushButton(tr("删除"))
        self.btn_del_model.clicked.connect(self._delete_local_model)
        self.btn_del_model.setEnabled(False)
        h_local.addWidget(self.btn_del_model)
        ml.addLayout(h_local)
        tabs.addTab(tm, tr("模型管理"))

        # ── Tab 3: 服务器设置 ──────────────────
        ts = QWidget()
        ts_layout = QVBoxLayout(ts)
        srv_tabs = QTabWidget()
        # ── 子页1: 基本参数 ──
        bp = QWidget()
        sl = QFormLayout(bp)
        # 版本选择
        self.exe_ver = QComboBox()
        self.exe_ver.currentIndexChanged.connect(self._on_exe_ver_changed)
        sl.addRow(tr("llama.cpp 版本:"), self.exe_ver)
        # 模型文件
        self.srv_model = QComboBox()
        self.srv_model.currentIndexChanged.connect(self._on_srv_model_changed)
        sl.addRow(tr("模型文件:"), self.srv_model)
        # mmproj
        self.srv_mmproj = QComboBox()
        self.srv_mmproj.addItem(tr("(无)"))
        self.srv_mmproj.currentIndexChanged.connect(self._on_mmproj_changed)
        self.mmproj_offload = QCheckBox("offload")
        self.mmproj_offload.setChecked(True)
        self.mmproj_offload.setEnabled(False)
        mmproj_row = QHBoxLayout()
        mmproj_row.addWidget(self.srv_mmproj, 1)
        mmproj_row.addWidget(self.mmproj_offload)
        sl.addRow(tr("mmproj:"), mmproj_row)

        self.host = QComboBox()
        self.host.addItem(tr("仅本地 (127.0.0.1)"), "127.0.0.1")
        self.host.addItem(tr("任意网络 (0.0.0.0)"), "0.0.0.0")
        sl.addRow(tr("绑定地址 (--host):"), self.host)
        self.port = QSpinBox()
        self.port.setRange(1024, 65535)
        self.port.setValue(8080)
        sl.addRow(tr("端口 (--port):"), self.port)
        self.ctx = QSlider(Qt.Orientation.Horizontal)
        self.ctx.setRange(2, 128)  # 实际值 = slider * 1024，最小 2048
        self.ctx.setValue(2)  # 2048
        self.ctx.setSingleStep(1)
        self.ctx.setPageStep(1)
        self.ctx.setTickPosition(QSlider.TickPosition.TicksAbove)
        self.ctx.setTickInterval(2)  # 每 2K 一条刻度线
        self.ctx_label = QLabel("2048 / 131072")
        self.ctx_label.setMinimumWidth(120)
        self.ctx.valueChanged.connect(lambda v: self.ctx_label.setText(f"{v * 1024} / {self.ctx.maximum() * 1024}"))
        ctx_row = QHBoxLayout()
        ctx_row.addWidget(self.ctx, 1)
        ctx_row.addWidget(self.ctx_label)
        sl.addRow(tr("上下文长度 (-c):"), ctx_row)
        self.ngl_all = QCheckBox("All")
        self.ngl_all.setChecked(True)
        self.ngl = QSlider(Qt.Orientation.Horizontal)
        self.ngl.setRange(0, 128)
        self.ngl.setValue(128)
        self.ngl.setEnabled(False)
        self.ngl_label = QLabel("All")
        self.ngl_label.setMinimumWidth(40)
        self.ngl.valueChanged.connect(lambda v: self.ngl_label.setText(str(v)))
        self.ngl_all.toggled.connect(self._on_ngl_all_toggled)
        ngl_row = QHBoxLayout()
        ngl_row.addWidget(self.ngl_all)
        ngl_row.addWidget(self.ngl, 1)
        ngl_row.addWidget(self.ngl_label)
        sl.addRow(tr("GPU 层数 (-ngl):"), ngl_row)
        # Flash Attention
        self.flash_attn = QCheckBox(tr("启用"))
        self.flash_attn.setChecked(True)
        self.flash_attn.toggled.connect(self._on_flash_attn_toggled)
        sl.addRow(tr("Flash Attention (--flash-attn):"), self.flash_attn)
        # K 缓存量化
        self.cache_k_enable = QCheckBox(tr("K 缓存量化"))
        self.cache_k_type = QComboBox()
        self.cache_k_type.setEnabled(False)
        self.cache_k_enable.toggled.connect(lambda c: self.cache_k_type.setEnabled(c))
        cache_k_row = QHBoxLayout()
        cache_k_row.addWidget(self.cache_k_enable)
        cache_k_row.addWidget(self.cache_k_type, 1)
        sl.addRow(tr("K 缓存 (--cache-type-k):"), cache_k_row)
        # V 缓存量化
        self.cache_v_enable = QCheckBox(tr("V 缓存量化"))
        self.cache_v_type = QComboBox()
        self.cache_v_type.setEnabled(False)
        self.cache_v_enable.toggled.connect(lambda c: self.cache_v_type.setEnabled(c))
        cache_v_row = QHBoxLayout()
        cache_v_row.addWidget(self.cache_v_enable)
        cache_v_row.addWidget(self.cache_v_type, 1)
        sl.addRow(tr("V 缓存 (--cache-type-v):"), cache_v_row)
        # mmap
        self.mmap = QCheckBox(tr("启用"))
        self.mmap.setChecked(True)
        sl.addRow(tr("Mem. Map (--mmap):"), self.mmap)
        # Reasoning
        self.reasoning = QComboBox()
        self.reasoning.addItem("auto", "auto")
        self.reasoning.addItem("on", "on")
        self.reasoning.addItem("off", "off")
        sl.addRow(tr("Reasoning (--reasoning):"), self.reasoning)
        srv_tabs.addTab(bp, tr("基本参数"))
        # ── 子页2: Spec 参数 ──
        sp = QWidget()
        sp_l = QFormLayout(sp)
        # Spec 总开关
        self.spec_enable = QCheckBox(tr("启用 Speculative Decoding"))
        self.spec_enable.setChecked(False)
        sp_l.addRow(self.spec_enable)
        # Spec 类型
        self.spec_type = QComboBox()
        self.spec_type.addItem("")
        self.spec_type.addItem("draft-simple")
        self.spec_type.addItem("draft-eagle3")
        self.spec_type.addItem("draft-mtp")
        self.spec_type.addItem("ngram-simple")
        self.spec_type.addItem("ngram-map-k")
        self.spec_type.addItem("ngram-map-k4v")
        self.spec_type.addItem("ngram-mod")
        self.spec_type.addItem("ngram-cache")
        sp_l.addRow(tr("Spec 类型 (--spec-type):"), self.spec_type)
        # Draft 模型（与基本设置模型列表一致的下拉框）
        self.spec_draft_model = QComboBox()
        self.spec_draft_model.currentIndexChanged.connect(self._on_spec_draft_model_changed)
        sp_l.addRow(tr("Draft 模型 (--spec-draft-model):"), self.spec_draft_model)
        # Draft GPU 层数（滑块 + All，与基本设置一致）
        self.spec_draft_ngl_all = QCheckBox("All")
        self.spec_draft_ngl_all.setChecked(True)
        self.spec_draft_ngl = QSlider(Qt.Orientation.Horizontal)
        self.spec_draft_ngl.setRange(0, 128)
        self.spec_draft_ngl.setValue(128)
        self.spec_draft_ngl.setEnabled(False)
        self.spec_draft_ngl_label = QLabel("All")
        self.spec_draft_ngl_label.setMinimumWidth(40)
        self.spec_draft_ngl.valueChanged.connect(lambda v: self.spec_draft_ngl_label.setText(str(v)))
        self.spec_draft_ngl_all.toggled.connect(self._on_spec_draft_ngl_all_toggled)
        spec_ngl_row = QHBoxLayout()
        spec_ngl_row.addWidget(self.spec_draft_ngl_all)
        spec_ngl_row.addWidget(self.spec_draft_ngl, 1)
        spec_ngl_row.addWidget(self.spec_draft_ngl_label)
        sp_l.addRow(tr("Draft GPU 层数 (--spec-draft-ngl):"), spec_ngl_row)
        # Draft 最大 token 数
        self.spec_draft_n_max = QSpinBox()
        self.spec_draft_n_max.setRange(1, 256)
        self.spec_draft_n_max.setValue(3)
        sp_l.addRow(tr("Draft 最大数 (--spec-draft-n-max):"), self.spec_draft_n_max)
        # Draft 最小 token 数
        self.spec_draft_n_min = QSpinBox()
        self.spec_draft_n_min.setRange(0, 256)
        self.spec_draft_n_min.setValue(0)
        sp_l.addRow(tr("Draft 最小数 (--spec-draft-n-min):"), self.spec_draft_n_min)
        # Draft K 缓存量化
        self.spec_draft_cache_k_enable = QCheckBox(tr("K 缓存量化"))
        self.spec_draft_cache_k_type = QComboBox()
        self.spec_draft_cache_k_type.setEnabled(False)
        self.spec_draft_cache_k_enable.toggled.connect(lambda c: self.spec_draft_cache_k_type.setEnabled(c))
        spec_cache_k_row = QHBoxLayout()
        spec_cache_k_row.addWidget(self.spec_draft_cache_k_enable)
        spec_cache_k_row.addWidget(self.spec_draft_cache_k_type, 1)
        sp_l.addRow(tr("Draft K 缓存 (--spec-draft-type-k):"), spec_cache_k_row)
        # Draft V 缓存量化
        self.spec_draft_cache_v_enable = QCheckBox(tr("V 缓存量化"))
        self.spec_draft_cache_v_type = QComboBox()
        self.spec_draft_cache_v_type.setEnabled(False)
        self.spec_draft_cache_v_enable.toggled.connect(lambda c: self.spec_draft_cache_v_type.setEnabled(c))
        spec_cache_v_row = QHBoxLayout()
        spec_cache_v_row.addWidget(self.spec_draft_cache_v_enable)
        spec_cache_v_row.addWidget(self.spec_draft_cache_v_type, 1)
        sp_l.addRow(tr("Draft V 缓存 (--spec-draft-type-v):"), spec_cache_v_row)
        srv_tabs.addTab(sp, tr("Spec 参数"))
        # ── 子页3: 工具调用 ──
        tp = QWidget()
        tp_l = QFormLayout(tp)
        # 工具调用总开关
        self.tool_enable = QCheckBox(tr("启用工具调用"))
        self.tool_enable.setChecked(False)
        tp_l.addRow(self.tool_enable)
        # Chat 模板文件
        tool_chat_row = QHBoxLayout()
        self.tool_chat_template_file = QLineEdit()
        self.tool_chat_template_file.setPlaceholderText(tr("选择 jinja 模板文件..."))
        tool_chat_row.addWidget(self.tool_chat_template_file, 1)
        b_tool_chat = QPushButton(tr("浏览..."))
        b_tool_chat.clicked.connect(lambda checked=False: self._browse_tool_chat_template())
        tool_chat_row.addWidget(b_tool_chat)
        tp_l.addRow(tr("Chat 模板文件 (--chat-template-file):"), tool_chat_row)
        # Jinja
        self.tool_jinja = QCheckBox(tr("启用"))
        self.tool_jinja.setChecked(True)
        tp_l.addRow(tr("Jinja 模板 (--jinja):"), self.tool_jinja)
        srv_tabs.addTab(tp, tr("工具调用"))
        # 工具调用总开关控制所有子控件
        self.tool_enable.toggled.connect(self._on_tool_enable_toggled)
        # 初始禁用所有工具调用子控件
        for w in [self.tool_chat_template_file, self.tool_jinja]:
            w.setEnabled(False)
        # Spec 总开关控制所有子控件启用/禁用
        self.spec_enable.toggled.connect(self._on_spec_enable_toggled)
        # 初始禁用所有 Spec 子控件
        for w in [self.spec_type, self.spec_draft_model,
                  self.spec_draft_ngl_all, self.spec_draft_ngl,
                  self.spec_draft_n_max, self.spec_draft_n_min,
                  self.spec_draft_cache_k_enable, self.spec_draft_cache_k_type,
                  self.spec_draft_cache_v_enable, self.spec_draft_cache_v_type]:
            w.setEnabled(False)
        # 额外参数和命令预览（不属于子页面）
        self.extra = QLineEdit()
        self.extra.setPlaceholderText(tr("其他参数"))
        ts_layout.addWidget(srv_tabs)
        ef = QFormLayout()
        ef.addRow(tr("额外参数:"), self.extra)
        # 命令预览
        self.cmd_preview = QPlainTextEdit()
        self.cmd_preview.setReadOnly(True)
        self.cmd_preview.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        ef.addRow(tr("运行命令:"), self.cmd_preview)
        ts_layout.addLayout(ef)
        tabs.addTab(ts, tr("服务器设置"))

        # ── Tab 4: 运行控制 ────────────────────
        tc = QWidget()
        cl = QVBoxLayout(tc)
        h5 = QHBoxLayout()
        self.btn_start = QPushButton(tr("启动服务器"))
        self.btn_start.clicked.connect(self._start_server)
        self.btn_stop = QPushButton(tr("停止服务器"))
        self.btn_stop.clicked.connect(self._stop_server)
        self.btn_stop.setEnabled(False)
        h5.addWidget(self.btn_start)
        h5.addWidget(self.btn_stop)
        cl.addLayout(h5)

        self.srv_status = QLabel(tr("状态: 未运行"))
        cl.addWidget(self.srv_status)
        cl.addWidget(QLabel(tr("输出日志:")))
        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumBlockCount(5000)
        cl.addWidget(self.log_view, 1)
        tabs.addTab(tc, tr("运行控制"))

        # ── Tab 5: Windows 服务 ────────────────
        tsv = QWidget()
        sv_form = QFormLayout(tsv)

        self.svc_name = QLineEdit("llama-cpp-server")
        sv_form.addRow(tr("服务名称:"), self.svc_name)

        self.svc_nssm_label = QLabel(tr("未知"))
        sv_form.addRow(tr("NSSM:"), self.svc_nssm_label)

        self.svc_install_label = QLabel(tr("未知"))
        sv_form.addRow(tr("服务安装:"), self.svc_install_label)

        self.svc_running_label = QLabel(tr("未知"))
        sv_form.addRow(tr("运行状态:"), self.svc_running_label)

        h7 = QHBoxLayout()
        self.svc_btn_install = QPushButton(tr("安装服务"))
        self.svc_btn_install.clicked.connect(self._svc_install)
        self.svc_btn_uninstall = QPushButton(tr("卸载服务"))
        self.svc_btn_uninstall.clicked.connect(self._svc_uninstall)
        self.svc_btn_start = QPushButton(tr("启动服务"))
        self.svc_btn_start.clicked.connect(self._svc_start)
        self.svc_btn_stop = QPushButton(tr("停止服务"))
        self.svc_btn_stop.clicked.connect(self._svc_stop)
        h7.addWidget(self.svc_btn_install)
        h7.addWidget(self.svc_btn_uninstall)
        h7.addWidget(self.svc_btn_start)
        h7.addWidget(self.svc_btn_stop)
        sv_form.addRow(h7)
        idx = tabs.addTab(tsv, tr("Windows 服务"))
        if os.name != "nt":
            tabs.setTabVisible(idx, False)

        # ── Tab 5b: Linux systemd 服务 ──────────
        tsvl = QWidget()
        svl_form = QFormLayout(tsvl)

        self.lsvc_name = QLineEdit("llama-cpp-server")
        svl_form.addRow(tr("服务名称:"), self.lsvc_name)

        self.lsvc_install_label = QLabel(tr("未知"))
        svl_form.addRow(tr("服务安装:"), self.lsvc_install_label)

        # 用户级 / 系统级
        self.lsvc_level_user = QCheckBox(tr("用户级 (systemctl --user)"))
        self.lsvc_level_user.setChecked(True)
        self.lsvc_level_user.toggled.connect(self._update_cmd_preview)
        svl_form.addRow(self.lsvc_level_user)

        self.lsvc_status_label = QLabel(tr("未知"))
        svl_form.addRow(tr("运行状态:"), self.lsvc_status_label)

        h7l = QHBoxLayout()
        self.lsvc_btn_install = QPushButton(tr("安装服务"))
        self.lsvc_btn_install.clicked.connect(self._svc_linux_install)
        self.lsvc_btn_uninstall = QPushButton(tr("卸载服务"))
        self.lsvc_btn_uninstall.clicked.connect(self._svc_linux_uninstall)
        self.lsvc_btn_start = QPushButton(tr("启动服务"))
        self.lsvc_btn_start.clicked.connect(self._svc_linux_start)
        self.lsvc_btn_stop = QPushButton(tr("停止服务"))
        self.lsvc_btn_stop.clicked.connect(self._svc_linux_stop)
        h7l.addWidget(self.lsvc_btn_install)
        h7l.addWidget(self.lsvc_btn_uninstall)
        h7l.addWidget(self.lsvc_btn_start)
        h7l.addWidget(self.lsvc_btn_stop)
        svl_form.addRow(h7l)
        idx_l = tabs.addTab(tsvl, tr("Linux 服务"))
        if os.name == "nt":
            tabs.setTabVisible(idx_l, False)

        # ── Tab 6: 首选项 ────────────────────
        tpref = QWidget()
        pref_layout = QVBoxLayout(tpref)
        pref_layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        # 语言选择
        lang_label = QLabel(tr("语言"))
        lang_label.setStyleSheet("font-size: 14px; font-weight: bold;")
        pref_layout.addWidget(lang_label)

        lang_row = QHBoxLayout()
        lang_row.addWidget(QLabel(tr("语言:") + " "))
        from modules.i18n import LANGUAGES, get_language
        self.lang_combo = QComboBox()
        self.lang_combo.setMinimumWidth(150)
        for code, name in LANGUAGES.items():
            self.lang_combo.addItem(name, code)
        idx = self.lang_combo.findData(get_language())
        if idx >= 0:
            self.lang_combo.setCurrentIndex(idx)
        self.lang_combo.currentIndexChanged.connect(self._on_language_changed)
        lang_row.addWidget(self.lang_combo, 1)
        pref_layout.addLayout(lang_row)

        lang_hint = QLabel(tr("语言将在重启后生效。"))
        lang_hint.setStyleSheet("color: #888; font-size: 12px;")
        pref_layout.addWidget(lang_hint)

        pref_layout.addSpacing(20)

        # 主题选择
        theme_label = QLabel(tr("界面主题"))
        theme_label.setStyleSheet("font-size: 14px; font-weight: bold;")
        pref_layout.addWidget(theme_label)

        theme_row = QHBoxLayout()
        theme_row.addWidget(QLabel(tr("主题:") + " "))
        self.theme_combo = QComboBox()
        self.theme_combo.setMinimumWidth(150)
        for theme_id, theme_name in get_theme_names().items():
            self.theme_combo.addItem(theme_name, theme_id)
        current_theme = self.cfg.get("theme", "default")
        idx = self.theme_combo.findData(current_theme)
        if idx >= 0:
            self.theme_combo.setCurrentIndex(idx)
        self.theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        theme_row.addWidget(self.theme_combo, 1)
        pref_layout.addLayout(theme_row)

        theme_hint = QLabel(tr("主题切换立即生效。"))
        theme_hint.setStyleSheet("color: #888; font-size: 12px;")
        pref_layout.addWidget(theme_hint)

        pref_layout.addSpacing(20)

        # 作者信息
        author_label = QLabel(tr("作者信息"))
        author_label.setStyleSheet("font-size: 14px; font-weight: bold;")
        pref_layout.addWidget(author_label)

        author_name = QLabel(tr("作者:") + "  HouYu Li <karadog@gmail.com>")
        author_name.setStyleSheet("font-size: 13px;")
        pref_layout.addWidget(author_name)

        pref_layout.addSpacing(20)

        # 授权信息
        license_label = QLabel(tr("授权信息"))
        license_label.setStyleSheet("font-size: 14px; font-weight: bold;")
        pref_layout.addWidget(license_label)

        license_text = QLabel(tr("MIT License"))
        license_text.setStyleSheet("font-size: 13px;")
        pref_layout.addWidget(license_text)

        license_desc = QLabel(tr("本软件基于 MIT 许可证开源，可自由使用、修改和分发。"))
        license_desc.setStyleSheet("color: #666; font-size: 12px;")
        license_desc.setWordWrap(True)
        pref_layout.addWidget(license_desc)

        pref_layout.addSpacing(20)

        # 版权信息
        copyright_label = QLabel(tr("版权信息"))
        copyright_label.setStyleSheet("font-size: 14px; font-weight: bold;")
        pref_layout.addWidget(copyright_label)

        copyright_text = QLabel(tr("Copyright © 2026 llama.cpp Control UI"))
        copyright_text.setStyleSheet("font-size: 13px;")
        pref_layout.addWidget(copyright_text)

        rights_text = QLabel(tr("保留所有权利。"))
        rights_text.setStyleSheet("font-size: 13px;")
        pref_layout.addWidget(rights_text)

        pref_layout.addSpacing(20)

        app_desc = QLabel(tr("一个简单的 llama.cpp 服务器管理工具"))
        app_desc.setStyleSheet("color: #666; font-size: 12px;")
        pref_layout.addWidget(app_desc)

        pref_layout.addStretch(1)
        tabs.addTab(tpref, tr("首选项"))

        self.setCentralWidget(tabs)
        self.statusBar().showMessage(tr("就绪"))

    def _show_idle_quote(self):
        """空闲时在状态标签显示随机文艺内容"""
        import random
        # 只在空闲时显示（没有搜索结果、没有加载中）
        if (self.model_table.rowCount() == 0 and 
            not getattr(self, 'model_is_loading', False) and
            not getattr(self, 'model_search_keyword', '')):
            quote = random.choice(self._idle_quotes)
            self.model_search_status.setText(quote)
        if self.gguf_table.rowCount() == 0:
            quote = random.choice(self._idle_quotes)
            self.gguf_status.setText(quote)

    def _on_language_changed(self, index):
        from modules.i18n import set_language
        lang_code = self.lang_combo.currentData()
        if lang_code:
            set_language(lang_code)
            self.cfg.set("language", lang_code)
            self.cfg.save()
            QMessageBox.information(self, tr("提示"), tr("语言将在重启后生效。"))

    def _on_theme_changed(self, index):
        theme_id = self.theme_combo.currentData()
        if theme_id:
            self.cfg.set("theme", theme_id)
            self.cfg.save()
            from PyQt6.QtWidgets import QApplication
            app = QApplication.instance()
            if app:
                apply_theme(app, theme_id)

    # ═══════════ 信号连接 ═══════════

    def _connect_signals(self):
        self.server_mgr.started.connect(self._on_server_started)
        self.server_mgr.stopped.connect(self._on_server_stopped)
        self.server_mgr.output.connect(self._log)
        self.server_mgr.error.connect(self._log_error)
        self.service_mgr.error.connect(self._log_error)
        self.service_mgr.log.connect(self._log)
        self.service_mgr.log.connect(lambda m: self.statusBar().showMessage(m, 10000) if "下载中" in m else None)
        self.linux_svc_mgr.error.connect(self._log_error)
        self.linux_svc_mgr.log.connect(self._log)
        self.linux_svc_mgr.log.connect(lambda m: self.statusBar().showMessage(m, 10000) if "下载中" in m else None)
        self.ver_list.itemSelectionChanged.connect(self._on_version_selected)
        self.model_table.itemSelectionChanged.connect(self._on_model_selected)
        # 安装目录变更时刷新版本列表
        self.install_dir.editingFinished.connect(self._refresh_local_versions)
        # 服务器设置变更时更新命令预览
        for w in [self.exe_ver, self.srv_model, self.srv_mmproj,
                  self.mmproj_offload, self.ngl_all,
                  self.flash_attn, self.mmap,
                  self.cache_k_enable, self.cache_k_type,
                  self.cache_v_enable, self.cache_v_type,
                  self.port, self.host, self.ctx, self.ngl,
                  self.reasoning,
                  self.spec_enable, self.spec_type, self.spec_draft_model,
                  self.spec_draft_ngl_all, self.spec_draft_ngl,
                  self.spec_draft_n_max, self.spec_draft_n_min,
                  self.spec_draft_cache_k_enable, self.spec_draft_cache_k_type,
                  self.spec_draft_cache_v_enable, self.spec_draft_cache_v_type,
                  self.tool_enable,
                  self.tool_chat_template_file,
                  self.tool_jinja,
                  self.extra]:
            if isinstance(w, (QSpinBox, QDoubleSpinBox, QSlider)):
                w.valueChanged.connect(self._update_cmd_preview)
            elif isinstance(w, QComboBox):
                w.currentIndexChanged.connect(self._update_cmd_preview)
            elif isinstance(w, QLineEdit):
                w.textChanged.connect(self._update_cmd_preview)
            elif isinstance(w, QCheckBox):
                w.stateChanged.connect(self._update_cmd_preview)
            elif isinstance(w, QPlainTextEdit):
                w.textChanged.connect(self._update_cmd_preview)

    # ═══════════ 配置同步 ═══════════

    def _load_config_to_ui(self):
        c = self.cfg.config
        self.install_dir.setText(c.get("llama_install_dir", ""))
        self.model_dir.setText(c.get("model_dir", ""))
        s = c.get("server", {})
        host_val = s.get("host", "127.0.0.1")
        idx = self.host.findData(host_val)
        if idx >= 0:
            self.host.setCurrentIndex(idx)
        self.port.setValue(s.get("port", 8080))
        self.ctx.setValue(max(1, s.get("ctx_size", 2048) // 1024))
        self.ngl_all.setChecked(s.get("ngl_all", True))
        self.ngl.setValue(s.get("ngl", 128))
        self.extra.setText(s.get("extra_args", ""))
        self.mmproj_offload.setChecked(s.get("mmproj_offload", True))
        self.flash_attn.setChecked(s.get("flash_attn", True))
        self.mmap.setChecked(s.get("mmap", True))
        # Reasoning
        reasoning_val = s.get("reasoning", "auto")
        idx = self.reasoning.findData(reasoning_val)
        if idx >= 0:
            self.reasoning.setCurrentIndex(idx)
        self.cache_k_enable.setChecked(s.get("cache_k_enable", False))
        cache_k = s.get("cache_k_type", "q8_0")
        idx = self.cache_k_type.findText(cache_k)
        if idx >= 0:
            self.cache_k_type.setCurrentIndex(idx)
        self.cache_v_enable.setChecked(s.get("cache_v_enable", False))
        cache_v = s.get("cache_v_type", "q8_0")
        idx = self.cache_v_type.findText(cache_v)
        if idx >= 0:
            self.cache_v_type.setCurrentIndex(idx)
        # Spec 参数
        spec = s.get("spec", {})
        self.spec_enable.setChecked(spec.get("enable", False))
        spec_type = spec.get("type", "")
        idx = self.spec_type.findText(spec_type)
        if idx >= 0:
            self.spec_type.setCurrentIndex(idx)
        else:
            self.spec_type.setEditText(spec_type)
        # Draft 模型
        draft_model = spec.get("draft_model", "")
        if draft_model:
            d = self.model_dir.text()
            if d:
                rel = os.path.relpath(draft_model, d).replace("\\", "/") if os.path.isabs(draft_model) else draft_model
                idx = self.spec_draft_model.findText(rel)
                if idx >= 0:
                    self.spec_draft_model.setCurrentIndex(idx)
        self.spec_draft_ngl_all.setChecked(spec.get("draft_ngl_all", True))
        self.spec_draft_ngl.setValue(spec.get("draft_ngl", 128))
        self.spec_draft_n_max.setValue(spec.get("draft_n_max", 3))
        self.spec_draft_n_min.setValue(spec.get("draft_n_min", 0))
        self.spec_draft_cache_k_enable.setChecked(spec.get("draft_cache_k_enable", False))
        draft_cache_k = spec.get("draft_cache_k_type", "q8_0")
        idx = self.spec_draft_cache_k_type.findText(draft_cache_k)
        if idx >= 0:
            self.spec_draft_cache_k_type.setCurrentIndex(idx)
        self.spec_draft_cache_v_enable.setChecked(spec.get("draft_cache_v_enable", False))
        draft_cache_v = spec.get("draft_cache_v_type", "q8_0")
        idx = self.spec_draft_cache_v_type.findText(draft_cache_v)
        if idx >= 0:
            self.spec_draft_cache_v_type.setCurrentIndex(idx)
        # 工具调用参数
        tool = s.get("tool_calling", {})
        self.tool_enable.setChecked(tool.get("enable", False))
        self.tool_chat_template_file.setText(tool.get("chat_template_file", ""))
        self.tool_jinja.setChecked(tool.get("jinja", True))
        # 统一使用正斜杠
        last_model = c.get("last_model", "")
        if last_model:
            last_model = last_model.replace("\\", "/")
        # 设置服务器模型下拉框
        if last_model:
            d = self.model_dir.text()
            if d:
                rel = os.path.relpath(last_model, d).replace("\\", "/") if os.path.isabs(last_model) else last_model
                idx = self.srv_model.findText(rel)
                if idx >= 0:
                    self.srv_model.setCurrentIndex(idx)
        svc = c.get("service", {})
        self.svc_name.setText(svc.get("name", "llama-cpp-server"))
        # 加载 KV 缓存量化支持的值
        if self.exe_ver.currentData():
            self._on_exe_ver_changed(self.exe_ver.currentIndex())

    def _save_config_from_ui(self):
        self.cfg.set("llama_install_dir", self.install_dir.text())
        self.cfg.set("model_dir", self.model_dir.text())
        # 保存模型完整路径
        model_text = self.srv_model.currentText()
        if model_text and model_text != tr("(未选择)"):
            d = self.model_dir.text()
            last_model = os.path.join(d, model_text.replace("/", os.sep)).replace("\\", "/") if d else model_text
        else:
            last_model = ""
        self.cfg.set("last_model", last_model)
        self.cfg.set("server.host", self.host.currentData())
        self.cfg.set("server.port", self.port.value())
        self.cfg.set("server.ctx_size", self.ctx.value() * 1024)
        self.cfg.set("server.ngl_all", self.ngl_all.isChecked())
        self.cfg.set("server.ngl", self.ngl.value())
        self.cfg.set("server.extra_args", self.extra.text())
        self.cfg.set("server.mmproj_offload", self.mmproj_offload.isChecked())
        self.cfg.set("server.flash_attn", self.flash_attn.isChecked())
        self.cfg.set("server.mmap", self.mmap.isChecked())
        self.cfg.set("server.reasoning", self.reasoning.currentData())
        self.cfg.set("server.cache_k_enable", self.cache_k_enable.isChecked())
        self.cfg.set("server.cache_k_type", self.cache_k_type.currentText())
        self.cfg.set("server.cache_v_enable", self.cache_v_enable.isChecked())
        self.cfg.set("server.cache_v_type", self.cache_v_type.currentText())
        # Spec 参数
        self.cfg.set("server.spec.enable", self.spec_enable.isChecked())
        self.cfg.set("server.spec.type", self.spec_type.currentText())
        # Draft 模型保存完整路径
        draft_model_text = self.spec_draft_model.currentText()
        if draft_model_text and draft_model_text != tr("(未选择)"):
            d = self.model_dir.text()
            draft_model = os.path.join(d, draft_model_text.replace("/", os.sep)).replace("\\", "/") if d else draft_model_text
        else:
            draft_model = ""
        self.cfg.set("server.spec.draft_model", draft_model)
        self.cfg.set("server.spec.draft_ngl_all", self.spec_draft_ngl_all.isChecked())
        self.cfg.set("server.spec.draft_ngl", self.spec_draft_ngl.value())
        self.cfg.set("server.spec.draft_n_max", self.spec_draft_n_max.value())
        self.cfg.set("server.spec.draft_n_min", self.spec_draft_n_min.value())
        self.cfg.set("server.spec.draft_cache_k_enable", self.spec_draft_cache_k_enable.isChecked())
        self.cfg.set("server.spec.draft_cache_k_type", self.spec_draft_cache_k_type.currentText())
        self.cfg.set("server.spec.draft_cache_v_enable", self.spec_draft_cache_v_enable.isChecked())
        self.cfg.set("server.spec.draft_cache_v_type", self.spec_draft_cache_v_type.currentText())
        # 工具调用参数
        self.cfg.set("server.tool_calling.enable", self.tool_enable.isChecked())
        self.cfg.set("server.tool_calling.chat_template_file", self.tool_chat_template_file.text().strip())
        self.cfg.set("server.tool_calling.jinja", self.tool_jinja.isChecked())
        self.cfg.set("service.name", self.svc_name.text())
        self.cfg.save()

    # ═══════════ 刷新 ═══════════

    def _refresh_all(self):
        self._refresh_local_versions()
        self._refresh_local_models()

    def _refresh_local_versions(self):
        d = self.install_dir.text()
        vers = get_local_versions(d) if d else []
        cur = self.local_ver.currentText()
        self.local_ver.clear()
        self.local_ver.addItem(tr("(未选择)"))
        for v in vers:
            self.local_ver.addItem(v)
        if cur and self.local_ver.findText(cur) >= 0:
            self.local_ver.setCurrentText(cur)
        self._update_exe_combo()

    def _refresh_local_models(self):
        d = self.model_dir.text()
        cur = self.local_model.currentText()
        cur_srv = self.srv_model.currentText()
        cur_draft = self.spec_draft_model.currentText()
        self.local_model.clear()
        self.local_model.addItem(tr("(未选择)"))
        self.srv_model.clear()
        self.srv_model.addItem(tr("(未选择)"))
        self.spec_draft_model.clear()
        self.spec_draft_model.addItem(tr("(未选择)"))
        if d and os.path.isdir(d):
            # 递归查找所有子目录中的 .gguf 文件
            gguf_files = []
            for root, dirs, files in os.walk(d):
                # 跳过临时目录
                dirs[:] = [dn for dn in dirs if not dn.startswith('.')]
                for f in files:
                    if f.lower().endswith(".gguf"):
                        full_path = os.path.join(root, f)
                        # 统一使用正斜杠，并移除模型目录前缀
                        relative_path = os.path.relpath(full_path, d).replace("\\", "/")
                        # 跳过临时目录中的文件（如 .cache, .modelscope, .huggingface, .git 等）
                        if any(part.startswith('.') for part in relative_path.split('/')):
                            continue
                        gguf_files.append(relative_path)

            # 按文件名排序
            for relative_path in sorted(gguf_files):
                self.local_model.addItem(relative_path)
                # 服务器设置页和 Draft 模型过滤掉 mmproj 文件
                if "mmproj" not in relative_path.lower():
                    self.srv_model.addItem(relative_path)
                    self.spec_draft_model.addItem(relative_path)
        if cur:
            idx = self.local_model.findText(cur)
            if idx >= 0:
                self.local_model.setCurrentIndex(idx)
        if cur_srv:
            idx = self.srv_model.findText(cur_srv)
            if idx >= 0:
                self.srv_model.setCurrentIndex(idx)
        if cur_draft:
            idx = self.spec_draft_model.findText(cur_draft)
            if idx >= 0:
                self.spec_draft_model.setCurrentIndex(idx)

    def _on_srv_model_changed(self, index):
        """当服务器模型选择变化时，检查同目录下是否有 mmproj 文件，并更新上下文长度和GPU层数"""
        self.srv_mmproj.clear()
        self.srv_mmproj.addItem(tr("(无)"))
        self.mmproj_offload.setEnabled(False)
        text = self.srv_model.currentText()
        if not text or text == tr("(未选择)"):
            self.ctx.setMaximum(128)
            self.ctx_label.setText(f"{self.ctx.value() * 1024} / {self.ctx.maximum() * 1024}")
            self.ngl.setMaximum(128)
            return
        d = self.model_dir.text()
        if not d:
            self.ctx.setMaximum(128)
            self.ctx_label.setText(f"{self.ctx.value() * 1024} / {self.ctx.maximum() * 1024}")
            self.ngl.setMaximum(128)
            return
        # 获取模型文件所在目录
        model_dir = os.path.dirname(os.path.join(d, text.replace("/", os.sep)))
        model_path = os.path.join(d, text.replace("/", os.sep))
        # 读取模型元数据
        meta = _read_gguf_metadata(model_path)
        # 上下文长度
        max_ctx = meta.get("context_length")
        if max_ctx and max_ctx >= 1024:
            max_slider = max_ctx // 1024
            self.ctx.setMaximum(max_slider)
            if self.ctx.value() > max_slider:
                self.ctx.setValue(max_slider)
            self.ctx_label.setText(f"{self.ctx.value() * 1024} / {max_ctx}")
        else:
            self.ctx.setMaximum(128)
            self.ctx_label.setText(f"{self.ctx.value() * 1024} / {self.ctx.maximum() * 1024}")
        # GPU 层数
        layer_count = meta.get("layer_count")
        if layer_count and layer_count > 0:
            self.ngl.setMaximum(layer_count)
            if self.ngl.value() > layer_count:
                self.ngl.setValue(layer_count)
            if not self.ngl_all.isChecked():
                self.ngl_label.setText(str(self.ngl.value()))
        else:
            self.ngl.setMaximum(128)
        # mmproj 文件
        if os.path.isdir(model_dir):
            mmproj_files = []
            for f in os.listdir(model_dir):
                if f.lower().endswith(".gguf") and "mmproj" in f.lower():
                    mmproj_files.append(f)
            for f in sorted(mmproj_files):
                full = os.path.join(model_dir, f).replace("\\", "/")
                # 存储相对于模型目录的路径
                rel = os.path.relpath(os.path.join(model_dir, f), d).replace("\\", "/")
                self.srv_mmproj.addItem(f, rel)
            # 有 mmproj 文件时启用 offload
            if mmproj_files:
                self.mmproj_offload.setEnabled(True)

    def _on_mmproj_changed(self, index):
        """mmproj 选择变化时控制 offload 启用状态"""
        has_mmproj = self.srv_mmproj.currentData() is not None
        self.mmproj_offload.setEnabled(has_mmproj)
        if not has_mmproj:
            self.mmproj_offload.setChecked(False)

    def _on_spec_draft_model_changed(self, index):
        """Draft 模型选择变化时控制 Draft GPU 层数启用状态"""
        has_draft = self.spec_draft_model.currentText() not in ("", tr("(未选择)"))
        self.spec_draft_ngl_all.setEnabled(has_draft and self.spec_enable.isChecked())
        self.spec_draft_ngl.setEnabled(has_draft and self.spec_enable.isChecked() and not self.spec_draft_ngl_all.isChecked())
        self._update_cmd_preview()

    def _on_ngl_all_toggled(self, checked):
        self.ngl.setEnabled(not checked)
        if checked:
            self.ngl_label.setText("All")
        else:
            self.ngl_label.setText(str(self.ngl.value()))
        self._update_cmd_preview()

    def _on_spec_enable_toggled(self, checked):
        for w in [self.spec_type, self.spec_draft_model,
                  self.spec_draft_ngl_all, self.spec_draft_ngl,
                  self.spec_draft_n_max, self.spec_draft_n_min,
                  self.spec_draft_cache_k_enable, self.spec_draft_cache_k_type,
                  self.spec_draft_cache_v_enable, self.spec_draft_cache_v_type]:
            w.setEnabled(checked)
        # K/V 缓存类型下拉框需要同时受 enable 和 cache_k/v_enable 控制
        if checked:
            self.spec_draft_cache_k_type.setEnabled(self.spec_draft_cache_k_enable.isChecked())
            self.spec_draft_cache_v_type.setEnabled(self.spec_draft_cache_v_enable.isChecked())
        self._update_cmd_preview()

    def _on_tool_enable_toggled(self, checked):
        for w in [self.tool_chat_template_file, self.tool_jinja]:
            w.setEnabled(checked)
        self._update_cmd_preview()

    def _on_spec_draft_ngl_all_toggled(self, checked):
        self.spec_draft_ngl.setEnabled(not checked)
        if checked:
            self.spec_draft_ngl_label.setText("All")
        else:
            self.spec_draft_ngl_label.setText(str(self.spec_draft_ngl.value()))
        self._update_cmd_preview()

    def _on_flash_attn_toggled(self, checked):
        if not checked:
            self.cache_k_enable.setChecked(False)
            self.cache_v_enable.setChecked(False)
        self.cache_k_enable.setEnabled(checked)
        self.cache_v_enable.setEnabled(checked)
        self._update_cmd_preview()

    def _on_local_model_changed(self, index):
        text = self.local_model.currentText()
        self.btn_del_model.setEnabled(bool(text and text != tr("(未选择)")))

    def _delete_local_model(self):
        text = self.local_model.currentText()
        if not text or text == tr("(未选择)"):
            return
        d = self.model_dir.text()
        if not d:
            return
        full_path = os.path.join(d, text.replace("/", os.sep))
        if not os.path.isfile(full_path):
            QMessageBox.warning(self, tr("删除失败"), tr_format("文件不存在:\n{}", full_path))
            return
        reply = QMessageBox.question(
            self, tr("确认删除"),
            f"{tr('确定要删除以下文件吗？')}\n\n{text}\n\n{tr('此操作不可恢复。')}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            try:
                os.remove(full_path)
                # 清理空目录
                parent = os.path.dirname(full_path)
                while parent and parent != d:
                    if not os.listdir(parent):
                        os.rmdir(parent)
                        parent = os.path.dirname(parent)
                    else:
                        break
                self._refresh_local_models()
            except Exception as e:
                QMessageBox.critical(self, "删除失败", str(e))

    def _update_exe_combo(self):
        d = self.install_dir.text()
        cur_data = self.exe_ver.currentData()
        self.exe_ver.clear()
        if d and os.path.isdir(d):
            # 平台相关的可执行文件名
            if os.name == "nt":
                exe_names = ("llama-server.exe",)
            else:
                exe_names = ("llama-server", "llama-server.exe")
            for ver_dir_name in sorted(os.listdir(d)):
                vdir = os.path.join(d, ver_dir_name)
                if os.path.isdir(vdir):
                    for f in os.listdir(vdir):
                        if f.lower() in exe_names or f in exe_names:
                            full_path = os.path.join(vdir, f).replace("\\", "/")
                            self.exe_ver.addItem(ver_dir_name, full_path)
        if cur_data:
            for i in range(self.exe_ver.count()):
                if self.exe_ver.itemData(i) == cur_data:
                    self.exe_ver.setCurrentIndex(i)
                    break

    def _on_exe_ver_changed(self, index):
        """当 llama-server 版本变化时，获取支持的 KV 缓存类型"""
        exe = self.exe_ver.currentData()
        if not exe or not os.path.isfile(exe):
            return
        try:
            import subprocess
            import re
            result = subprocess.run([exe, "--help"], capture_output=True, text=True, errors="replace", timeout=10)
            help_text = result.stdout + result.stderr
            cache_types = set()
            lines = help_text.splitlines()
            for i, line in enumerate(lines):
                if "--cache-type-k" in line and "draft" not in line:
                    # 查找后续行中的 allowed values
                    for j in range(i + 1, min(i + 6, len(lines))):
                        m = re.search(r'allowed values:\s*(.+)', lines[j])
                        if m:
                            vals = m.group(1)
                            # 可能跨行，继续读取直到遇到非逗号结尾的行
                            k = j + 1
                            while k < len(lines) and vals.rstrip().endswith(","):
                                vals += " " + lines[k].strip()
                                k += 1
                            for t in vals.split(","):
                                t = t.strip()
                                if t and not t.startswith("("):
                                    cache_types.add(t)
                            break
            if cache_types:
                sorted_types = sorted(cache_types)
                for combo in [self.cache_k_type, self.cache_v_type,
                              self.spec_draft_cache_k_type, self.spec_draft_cache_v_type]:
                    cur = combo.currentText()
                    combo.clear()
                    combo.addItems(sorted_types)
                    idx = combo.findText(cur)
                    if idx >= 0:
                        combo.setCurrentIndex(idx)
                    elif combo.findText("q8_0") >= 0:
                        combo.setCurrentIndex(combo.findText("q8_0"))
        except Exception:
            pass

    def _refresh_service_status(self):
        name = self.svc_name.text().strip()
        if not name:
            return

        # ── NSSM 可用性与版本 ──
        nssm_ok = self.service_mgr.is_available()
        if nssm_ok:
            if not getattr(self, "_nssm_ver_cached", False):
                self._nssm_ver = self.service_mgr.version() or "?"
                self._nssm_ver_cached = True
            self.svc_nssm_label.setText(tr_format("已安装 (v{})", self._nssm_ver))
        else:
            self._nssm_ver_cached = False
            self.svc_nssm_label.setText(tr("未安装"))

        # ── 服务状态 ──
        st = self.service_mgr.status(name)

        if st == "NSSM_NOT_FOUND":
            self.svc_install_label.setText(tr("未知"))
            self.svc_running_label.setText(tr("未知"))
            self._set_svc_buttons("unknown")
            return

        if st == "NOT_INSTALLED":
            self.svc_install_label.setText(tr("未安装"))
            self.svc_running_label.setText(tr("-"))
            self._set_svc_buttons("install")
        else:
            self.svc_install_label.setText(tr("已安装"))
            if st == "SERVICE_RUNNING":
                self.svc_running_label.setText(tr("运行中"))
                self._set_svc_buttons("running")
            elif st == "SERVICE_STOPPED":
                self.svc_running_label.setText(tr("已停止"))
                self._set_svc_buttons("stopped")
            else:
                self.svc_running_label.setText(st)
                self._set_svc_buttons("unknown")

    # ═══════════ 事件处理 ═══════════

    def _browse(self, field):
        d = QFileDialog.getExistingDirectory(self, tr("选择目录"))
        if d:
            if field == "install_dir":
                self.install_dir.setText(d)
                self._refresh_local_versions()
            else:
                self.model_dir.setText(d)
                self._refresh_local_models()
            self._save_config_from_ui()

    def _browse_tool_chat_template(self):
        """选择工具调用的 chat template 文件"""
        f, _ = QFileDialog.getOpenFileName(
            self, tr("选择 Chat 模板文件"), "",
            "Jinja Templates (*.jinja *.j2 *.tmpl);;All Files (*)"
        )
        if f:
            self.tool_chat_template_file.setText(f)
            self._update_cmd_preview()

    # ── Tab 1: 版本管理 ───────

    def _fetch_versions(self):
        self.ver_list.clear()
        self.ver_list.addItem(tr("正在获取..."))
        w = VersionFetchWorker()
        w.signals.finished.connect(self._on_versions_ready)
        w.signals.error.connect(self._on_version_error)
        self.thread_pool.start(w)

    def _on_versions_ready(self, releases):
        self.ver_list.clear()
        self.asset_list.clear()
        for r in releases:
            tag = r.get("tag", "")
            pre = "[Pre]" if r.get("prerelease") else ""
            assets = r.get("assets", [])
            cnt = len(assets)
            label = f"{pre} {tag}  ({cnt}{tr(' 个资产')})"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, r)
            self.ver_list.addItem(item)

    def _on_version_error(self, msg):
        self.ver_list.clear()
        self.asset_list.clear()
        self.ver_list.addItem(tr("错误: ") + msg)

    def _on_version_selected(self):
        """当用户选择版本时，列出该版本的所有 assets"""
        self.asset_list.clear()
        sel = self.ver_list.currentItem()
        if not sel:
            self.release_notes.clear()
            return
        data = sel.data(Qt.ItemDataRole.UserRole)
        # 显示 Release Notes
        body = data.get("body", "")
        html_url = data.get("html_url", "")
        # 提取 <details open>...</details> 之间的内容
        import re
        m = re.search(r'<details\s+open>(.*?)</details>', body, re.DOTALL | re.IGNORECASE)
        if m:
            body = m.group(1).strip()
        if body:
            from html import escape
            html = "<pre style='white-space:pre-wrap;'>" + escape(body) + "</pre>"
            if html_url:
                html += f'<hr><a href="{html_url}">在 GitHub 上查看</a>'
            self.release_notes.setHtml(html)
        elif html_url:
            self.release_notes.setHtml(f'<a href="{html_url}">在 GitHub 上查看</a>')
        else:
            self.release_notes.clear()
        # 列出 assets
        assets = data.get("assets", [])
        for a in assets:
            name = a["name"]
            size_mb = a.get("size", 0) / (1024 * 1024)
            label = f"{name}  ({size_mb:.1f} MB)"
            item = QListWidgetItem(label)
            item.setData(Qt.ItemDataRole.UserRole, a)
            item.setToolTip(a.get("url", ""))
            self.asset_list.addItem(item)

    def _download_ver(self):
        # 获取选中的 asset
        a_sel = self.asset_list.currentItem()
        if not a_sel:
            QMessageBox.warning(self, tr("提示"), tr("请先在 Asset 列表中选择要下载的文件"))
            return
        asset = a_sel.data(Qt.ItemDataRole.UserRole)
        tag = self._selected_version_tag()
        inst = self.install_dir.text()
        if not inst:
            QMessageBox.warning(self, tr("提示"), tr("请先设置安装目录"))
            return

        url = asset["url"]
        fn  = asset["name"]
        target = os.path.join(inst, f"{tag}_{fn}")

        self.btn_cancel_ver_dl.setEnabled(True)
        self.statusBar().showMessage(tr_format("正在下载 {} ...", fn))
        self._log(f"[下载] 开始下载 {fn} ...")
        self._dl_thread = ReleaseDownloader(url, target)
        self._dl_thread.progress.connect(self._on_ver_download_progress)
        self._dl_thread.finished.connect(self._on_release_downloaded)
        self._dl_thread.error.connect(self._on_ver_download_error)
        self._dl_thread.cancelled.connect(self._on_ver_download_cancelled)
        self._dl_thread.start()

    def _cancel_ver_download(self):
        if hasattr(self, '_dl_thread') and self._dl_thread and self._dl_thread.isRunning():
            self._dl_thread.cancel()
            self.btn_cancel_ver_dl.setEnabled(False)
            self.statusBar().showMessage(tr("下载已取消"), 3000)
            self._log("[下载] 用户取消下载")

    def _on_ver_download_progress(self, cur, tot):
        if hasattr(self, '_dl_thread') and self._dl_thread and self._dl_thread._cancelled:
            return
        if tot > 0:
            pct = int(cur * 100 / tot)
            mb_cur = cur / (1024 * 1024)
            mb_tot = tot / (1024 * 1024)
            self.statusBar().showMessage(tr_format("下载中 {}%", f"{pct}% ({mb_cur:.1f}/{mb_tot:.1f} MB)"))

    def _on_ver_download_error(self, e):
        self.btn_cancel_ver_dl.setEnabled(False)
        self.statusBar().showMessage(tr("下载失败"))
        self._log_error(f"[下载失败] {e}")

    def _on_ver_download_cancelled(self):
        self.btn_cancel_ver_dl.setEnabled(False)
        self.statusBar().showMessage(tr("下载已取消"), 3000)
        self._log("[下载] 已取消")

    def _selected_version_tag(self) -> str:
        sel = self.ver_list.currentItem()
        if sel:
            data = sel.data(Qt.ItemDataRole.UserRole)
            return data.get("tag", "unknown")
        return "unknown"

    def _on_release_downloaded(self, zip_path):
        self.btn_cancel_ver_dl.setEnabled(False)
        self.statusBar().showMessage(tr("下载完成，正在解压..."))
        tag = None
        sel = self.ver_list.currentItem()
        if sel:
            data = sel.data(Qt.ItemDataRole.UserRole)
            tag = data.get("tag", "unknown")
        # 从 zip 文件名提取平台标识，避免同版本不同平台目录冲突
        # 文件名格式: llama-{tag}-bin-{os}-{platform}.zip 或 cudart-llama-bin-{os}-{platform}.zip
        import re
        zip_name = os.path.basename(zip_path)
        m = re.search(r'bin-([\w]+)-(.+?)(?:\.tar\.gz|\.zip)$', zip_name)
        if m:
            dir_name = f"{tag}-{m.group(1)}-{m.group(2)}"
        else:
            dir_name = tag
        inst = self.install_dir.text()
        ver_dir = os.path.join(inst, dir_name)
        try:
            os.makedirs(ver_dir, exist_ok=True)
            if zip_path.lower().endswith(".tar.gz"):
                with tarfile.open(zip_path, "r:gz") as tf:
                    tf.extractall(ver_dir)
            else:
                with zipfile.ZipFile(zip_path, "r") as zf:
                    zf.extractall(ver_dir)
        except (zipfile.BadZipFile, tarfile.TarError, OSError) as e:
            self._log_error(f"[解压失败] 文件已损坏: {e}")
            self.statusBar().showMessage(tr("解压失败，文件可能已损坏，请重新下载"), 8000)
            self._safe_remove(zip_path, max_retries=3, delay=0.3)
            # 清理可能创建的空目录
            try:
                if os.path.isdir(ver_dir) and not os.listdir(ver_dir):
                    os.rmdir(ver_dir)
            except OSError:
                pass
            return
        # 展平：如果解压后只有一个子目录，将内容上移一层
        self._flatten_single_subdir(ver_dir)
        self._log(f"[完成] 解压到 {ver_dir}")
        self.statusBar().showMessage(f"{tr('下载解压完成')}: {tag}", 5000)
        # 删除 zip：Windows 下可能被占用，重试几次
        self._safe_remove(zip_path, max_retries=5, delay=0.5)
        self._refresh_local_versions()
        self._save_config_from_ui()

    @staticmethod
    def _safe_remove(file_path: str, max_retries=5, delay=0.5):
        """安全删除文件，Windows 下文件可能被短暂占用，自动重试"""
        for i in range(max_retries):
            try:
                os.remove(file_path)
                return
            except (PermissionError, FileNotFoundError):
                if i < max_retries - 1:
                    time.sleep(delay)

    @staticmethod
    def _flatten_single_subdir(target_dir: str):
        """如果解压后只有一个顶层子目录，将该子目录重命名为目标目录（处理 tar.gz/zip 的多余包装目录）"""
        # 沿着唯一的子目录链向下走，找到实际内容所在目录
        chain = [target_dir]
        while True:
            try:
                entries = os.listdir(chain[-1])
            except OSError:
                return
            if len(entries) != 1:
                break
            single = os.path.join(chain[-1], entries[0])
            if not os.path.isdir(single):
                break
            chain.append(single)

        if len(chain) == 1:
            return  # 没有包装目录，无需处理

        # chain = [ver_dir, ver_dir/a, ver_dir/a/b, ...]
        # 将最深处的目录重命名为 target_dir
        rel_deepest = chain[-1][len(target_dir):]  # e.g. "/a/b/c"
        tmp = target_dir + ".tmp"
        os.rename(target_dir, tmp)
        deepest = tmp + rel_deepest  # 重命名后路径已变，重新计算
        try:
            os.rename(deepest, target_dir)
        except OSError:
            os.rename(tmp, target_dir)  # 回滚
            raise
        shutil.rmtree(tmp, ignore_errors=True)

    def _delete_ver(self):
        ver = self.local_ver.currentText()
        d = self.install_dir.text()
        if not ver or ver == tr("(未选择)") or not d:
            QMessageBox.warning(self, tr("提示"), tr("请选择要删除的版本"))
            return
        vdir = os.path.join(d, ver)
        reply = QMessageBox.question(
            self, tr("确认"), f"{tr('确认删除')} {vdir}?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )
        if reply == QMessageBox.StandardButton.Yes:
            shutil.rmtree(vdir, ignore_errors=True)
            self._log(f"[删除] {vdir}")
            self._refresh_local_versions()

    # ── Tab 2: 模型管理 ───────

    def _search_models(self):
        kw = self.search_kw.text().strip()
        if not kw:
            return
        # 获取排序选项
        sort_text = self.sort_combo.currentText()
        sort_by = "downloads" if sort_text == tr("下载量") else "id"
        order_text = self.order_combo.currentText()
        order = "desc" if order_text == tr("降序") else "asc"
        
        self.model_table.setRowCount(0)
        self.gguf_table.setRowCount(0)
        self.model_search_keyword = kw
        self.model_current_page = 1
        self.model_is_loading = True
        self.model_has_more = True
        self.model_sort_by = sort_by
        self.model_sort_order = order
        self.model_search_status.setText(tr("搜索中..."))
        
        w = ModelSearchWorker(kw, self.model_current_page, sort_by, order, page_size=20)
        w.signals.finished.connect(self._update_model_table)
        w.signals.error.connect(lambda e: self._log_error(f"搜索失败: {e}"))
        self.thread_pool.start(w)
    
    def _on_model_scroll(self, value):
        """滚动到底部时自动加载更多"""
        scroll_bar = self.model_table.verticalScrollBar()
        if value == scroll_bar.maximum() and not self.model_is_loading and self.model_has_more:
            self._load_more_models()
    
    def _load_more_models(self):
        """加载更多模型"""
        if self.model_is_loading or not self.model_has_more:
            return
        self.model_current_page += 1
        self.model_is_loading = True
        self.model_search_status.setText(tr("加载中..."))
        
        w = ModelSearchWorker(self.model_search_keyword, self.model_current_page, self.model_sort_by, self.model_sort_order, page_size=10)
        w.signals.finished.connect(self._update_model_table_append)
        self.thread_pool.start(w)
    
    def _update_model_table(self, result):
        """更新模型表格（覆盖模式）"""
        self.model_table.setRowCount(0)
        models = result.get("models", [])
        self.model_has_more = result.get("has_more", False)
        
        for model in models:
            row = self.model_table.rowCount()
            self.model_table.insertRow(row)
            self.model_table.setItem(row, 0, QTableWidgetItem(model.get("id", "")))
            self.model_table.setItem(row, 1, QTableWidgetItem(str(model.get("downloads", 0))))
        
        self.model_is_loading = False
        current_count = self.model_table.rowCount()
        
        # 检查是否还有更多结果
        if not self.model_has_more:
            self.model_search_status.setText(tr("到底了..."))
        else:
            self.model_search_status.setText(tr_format("已加载 {} 个GGUF模型，向下滚动加载更多...", current_count))
    
    def _update_model_table_append(self, result):
        """追加模型表格"""
        models = result.get("models", [])
        self.model_has_more = result.get("has_more", False)
        
        # 获取已存在的模型ID，防止重复
        existing_ids = set()
        for row in range(self.model_table.rowCount()):
            item = self.model_table.item(row, 0)
            if item:
                existing_ids.add(item.text())
        
        added_count = 0
        for model in models:
            model_id = model.get("id", "")
            # 跳过已存在的模型
            if model_id in existing_ids:
                continue
            existing_ids.add(model_id)
            
            row = self.model_table.rowCount()
            self.model_table.insertRow(row)
            self.model_table.setItem(row, 0, QTableWidgetItem(model_id))
            self.model_table.setItem(row, 1, QTableWidgetItem(str(model.get("downloads", 0))))
            added_count += 1
        
        self.model_is_loading = False
        current_count = self.model_table.rowCount()
        
        # 检查是否还有更多结果
        if not self.model_has_more or (added_count == 0 and len(models) == 0):
            self.model_has_more = False
            self.model_search_status.setText(tr("到底了..."))
        else:
            self.model_search_status.setText(tr_format("已加载 {} 个GGUF模型，向下滚动加载更多...", current_count))

    def _on_model_selected(self):
        """当选择模型时，列出该模型的GGUF文件"""
        self.gguf_table.setRowCount(0)
        selected_rows = self.model_table.selectedItems()
        if not selected_rows:
            return
        row = selected_rows[0].row()
        mid = self.model_table.item(row, 0).text()
        
        self.gguf_table.setRowCount(1)
        self.gguf_table.setItem(0, 0, QTableWidgetItem(tr("加载中...")))
        self.gguf_table.setItem(0, 1, QTableWidgetItem(""))
        
        w = GGUFFetchWorker(mid)
        w.signals.finished.connect(self._update_gguf_table)
        self.thread_pool.start(w)
    
    def _update_gguf_table(self, files):
        """更新GGUF文件表格（线程安全）"""
        self.gguf_table.setRowCount(0)
        if not files:
            self.gguf_table.setRowCount(1)
            self.gguf_table.setItem(0, 0, QTableWidgetItem(tr("该模型没有GGUF文件")))
            self.gguf_table.setItem(0, 1, QTableWidgetItem(""))
            self.gguf_status.setText(tr("共 0 个文件"))
            return
        for f in files:
            name = f.get("name", "")
            size = f.get("size", 0)
            size_mb = size / (1024 * 1024)
            row = self.gguf_table.rowCount()
            self.gguf_table.insertRow(row)
            self.gguf_table.setItem(row, 0, QTableWidgetItem(name))
            self.gguf_table.setItem(row, 1, QTableWidgetItem(f"{size_mb:.1f} MB"))

        self.gguf_status.setText(tr_format("共 {} 个GGUF文件", len(files)))

    def _dl_model(self):
        selected_rows = self.model_table.selectedItems()
        if not selected_rows:
            QMessageBox.warning(self, tr("提示"), tr("请选择模型"))
            return
        row = selected_rows[0].row()
        mid = self.model_table.item(row, 0).text()
        
        # 获取选中的GGUF文件
        selected_gguf_rows = self.gguf_table.selectedRanges()
        files_to_download = []
        for r in selected_gguf_rows:
            for i in range(r.topRow(), r.bottomRow() + 1):
                name_item = self.gguf_table.item(i, 0)
                if name_item and name_item.text() != tr("该模型没有GGUF文件"):
                    files_to_download.append(name_item.text())
        
        if not files_to_download:
            QMessageBox.warning(self, tr("提示"), tr("请至少选择一个GGUF文件"))
            return
        
        tgt = self.model_dir.text()
        if not tgt:
            QMessageBox.warning(self, tr("提示"), tr("请先设置模型目录"))
            return
            
        self._log(f"[模型下载] {mid} -> {tgt}")
        self._log(f"[文件列表] {', '.join(files_to_download)}")

        self.btn_cancel_dl.setEnabled(True)
        self.btn_dl_model.setEnabled(False)
        self.statusBar().showMessage(tr("准备下载模型..."))

        self._current_dl_worker = DownloadWorker(mid, tgt, "modelscope", files_to_download)
        self._current_dl_worker.signals.progress.connect(self._on_model_download_progress)
        self._current_dl_worker.signals.finished.connect(self._on_model_download_finished)
        self._current_dl_worker.signals.error.connect(self._on_model_download_error)
        self._current_dl_worker.signals.cancelled.connect(self._on_model_download_cancelled)
        self.thread_pool.start(self._current_dl_worker)

    def _cancel_model_download(self):
        """取消模型下载"""
        if hasattr(self, '_current_dl_worker') and self._current_dl_worker:
            self._current_dl_worker.cancel()
            self._log("[下载] 用户取消下载")

    def _on_model_download_progress(self, current, total, info):
        """更新模型下载进度"""
        if total > 0:
            pct = int(current * 100 / total)
            self.statusBar().showMessage(f"{info} ({pct}%)")
        else:
            self.statusBar().showMessage(info)
        self._log(f"  {info}")

    def _on_model_download_finished(self, path):
        """模型下载完成"""
        self.btn_cancel_dl.setEnabled(False)
        self.btn_dl_model.setEnabled(True)
        self._current_dl_worker = None
        self.statusBar().showMessage(tr("模型下载完成"))
        self._log(f"[下载完成] {path}")
        self._refresh_local_models()

    def _on_model_download_error(self, error):
        """模型下载失败"""
        self.btn_cancel_dl.setEnabled(False)
        self.btn_dl_model.setEnabled(True)
        self._current_dl_worker = None
        self.statusBar().showMessage(tr("模型下载失败"))
        self._log_error(f"[下载失败] {error}")

    def _on_model_download_cancelled(self):
        """模型下载被取消"""
        self.btn_cancel_dl.setEnabled(False)
        self.btn_dl_model.setEnabled(True)
        self._current_dl_worker = None
        self.statusBar().showMessage(tr("模型下载已取消"), 3000)
        self._log("[下载] 已取消")

    # ── Tab 3/4: 服务器 ───────

    def _update_cmd_preview(self):
        cfg = self._get_server_config()
        args = build_server_args(cfg)
        self.cmd_preview.setPlainText(" ".join(args))

    def _get_server_config(self):
        exe = self.exe_ver.currentData() or ""
        model_text = self.srv_model.currentText()
        model = ""
        if model_text and model_text != tr("(未选择)"):
            d = self.model_dir.text()
            if d:
                model = os.path.join(d, model_text.replace("/", os.sep)).replace("\\", "/")
        mmproj_data = self.srv_mmproj.currentData()
        mmproj = ""
        if mmproj_data:
            d = self.model_dir.text()
            if d:
                mmproj = os.path.join(d, mmproj_data.replace("/", os.sep)).replace("\\", "/")

        return {
            "exe_path":    exe,
            "model":       model,
            "mmproj":      mmproj,
            "host":        self.host.currentData(),
            "port":        self.port.value(),
            "ctx_size":    self.ctx.value() * 1024,
            "ngl":        "all" if self.ngl_all.isChecked() else self.ngl.value(),
            "extra_args":  self.extra.text(),
            "mmproj_offload": self.mmproj_offload.isChecked(),
            "flash_attn":     self.flash_attn.isChecked(),
            "mmap":           self.mmap.isChecked(),
            "reasoning":      self.reasoning.currentData(),
            "cache_k_type":   self.cache_k_type.currentText() if self.cache_k_enable.isChecked() else None,
            "cache_v_type":   self.cache_v_type.currentText() if self.cache_v_enable.isChecked() else None,
            # Spec 参数（总开关未启用时全部为 None）
            "spec_enable":        self.spec_enable.isChecked(),
            "spec_type":          (self.spec_type.currentText() or None) if self.spec_enable.isChecked() else None,
            "spec_draft_model":   self._get_draft_model_path() if self.spec_enable.isChecked() else None,
            "spec_draft_ngl":     (("all" if self.spec_draft_ngl_all.isChecked() else self.spec_draft_ngl.value()) if self._get_draft_model_path() else None) if self.spec_enable.isChecked() else None,
            "spec_draft_n_max":   (self.spec_draft_n_max.value() if self.spec_draft_n_max.value() != 3 else None) if self.spec_enable.isChecked() else None,
            "spec_draft_n_min":   (self.spec_draft_n_min.value() if self.spec_draft_n_min.value() > 0 else None) if self.spec_enable.isChecked() else None,
            "spec_draft_cache_k": (self.spec_draft_cache_k_type.currentText() or None) if (self.spec_enable.isChecked() and self.spec_draft_cache_k_enable.isChecked()) else None,
            "spec_draft_cache_v": (self.spec_draft_cache_v_type.currentText() or None) if (self.spec_enable.isChecked() and self.spec_draft_cache_v_enable.isChecked()) else None,
            # 工具调用参数（总开关未启用时全部为 None）
            "tool_calling_enable":       self.tool_enable.isChecked(),
            "chat_template_file":        (self.tool_chat_template_file.text().strip() or None) if self.tool_enable.isChecked() else None,
            "jinja":                     (True if self.tool_jinja.isChecked() else False) if self.tool_enable.isChecked() else None,
        }

    def _get_draft_model_path(self):
        draft_text = self.spec_draft_model.currentText()
        if not draft_text or draft_text == tr("(未选择)"):
            return None
        d = self.model_dir.text()
        if d:
            return os.path.join(d, draft_text.replace("/", os.sep)).replace("\\", "/")
        return draft_text

    def _start_server(self):
        self._save_config_from_ui()
        cfg = self._get_server_config()
        args = build_server_args(cfg)
        self._log(f"[启动命令] {' '.join(args)}")
        self.btn_start.setEnabled(False)
        self.srv_status.setText(tr("状态: 正在启动..."))
        ok = self.server_mgr.start(cfg)
        if not ok:
            self.btn_start.setEnabled(True)
            self.srv_status.setText(tr("状态: 启动失败"))
            self._log_error("[启动失败]")

    def _stop_server(self):
        self.btn_stop.setEnabled(False)
        self.srv_status.setText(tr("状态: 正在停止..."))
        self.server_mgr.stop()

    def _on_server_started(self, pid):
        self._log(f"[Server] 已启动, PID={pid}")
        self.btn_start.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.srv_status.setText(tr("状态: 运行中"))

    def _on_server_stopped(self):
        self._log("[Server] 已停止")
        self._sync_server_btn_state()

    def _sync_server_btn_state(self):
        """根据 server_mgr 运行状态同步按钮和状态标签"""
        running = self.server_mgr.is_running()
        self.btn_start.setEnabled(not running)
        self.btn_stop.setEnabled(running)
        if running:
            self.srv_status.setText(tr("状态: 运行中"))
        else:
            self.srv_status.setText(tr("状态: 已停止"))

    # ── Tab 5: Windows 服务 ───────

    def _set_svc_buttons(self, state: str):
        """根据服务状态设置按钮启用/禁用"""
        if state == "install":
            # 未安装：只能安装
            self.svc_btn_install.setEnabled(True)
            self.svc_btn_uninstall.setEnabled(False)
            self.svc_btn_start.setEnabled(False)
            self.svc_btn_stop.setEnabled(False)
        elif state == "running":
            self.svc_btn_install.setEnabled(False)
            self.svc_btn_uninstall.setEnabled(True)
            self.svc_btn_start.setEnabled(False)
            self.svc_btn_stop.setEnabled(True)
        elif state == "stopped":
            self.svc_btn_install.setEnabled(False)
            self.svc_btn_uninstall.setEnabled(True)
            self.svc_btn_start.setEnabled(True)
            self.svc_btn_stop.setEnabled(False)
        else:
            # unknown / NSSM not found: 仅允许安装（点击安装会自动下载 NSSM）
            self.svc_btn_install.setEnabled(True)
            self.svc_btn_uninstall.setEnabled(False)
            self.svc_btn_start.setEnabled(False)
            self.svc_btn_stop.setEnabled(False)

    def _svc_install(self):
        self._save_config_from_ui()
        cfg = self._get_server_config()
        name = self.svc_name.text().strip()
        if not name:
            QMessageBox.warning(self, tr("提示"), tr("请输入服务名称"))
            return
        if not cfg["exe_path"] or not os.path.isfile(cfg["exe_path"]):
            QMessageBox.warning(self, tr("提示"), tr("llama-server.exe 不存在，请先下载版本"))
            return
        if not cfg["model"] or not os.path.isfile(cfg["model"]):
            QMessageBox.warning(self, tr("提示"), tr("模型文件不存在，请先下载模型"))
            return
        args = build_server_args(cfg)[1:]  # 去掉 exe 本身
        wdir = os.path.dirname(cfg["exe_path"])
        self.service_mgr.install(name, cfg["exe_path"], args, wdir)

    def _svc_uninstall(self):
        name = self.svc_name.text().strip()
        if not name:
            return
        self.service_mgr.uninstall(name)

    def _svc_start(self):
        name = self.svc_name.text().strip()
        if not name:
            return
        self.service_mgr.start(name)

    def _svc_stop(self):
        name = self.svc_name.text().strip()
        if not name:
            return
        self.service_mgr.stop(name)

    # ── Linux systemd 服务 ───────

    def _set_lsvc_buttons(self, state: str):
        """根据服务状态设置 Linux 服务按钮启用/禁用"""
        if state == "install":
            self.lsvc_btn_install.setEnabled(True)
            self.lsvc_btn_uninstall.setEnabled(False)
            self.lsvc_btn_start.setEnabled(False)
            self.lsvc_btn_stop.setEnabled(False)
        elif state == "running":
            self.lsvc_btn_install.setEnabled(False)
            self.lsvc_btn_uninstall.setEnabled(True)
            self.lsvc_btn_start.setEnabled(False)
            self.lsvc_btn_stop.setEnabled(True)
        elif state == "stopped":
            self.lsvc_btn_install.setEnabled(False)
            self.lsvc_btn_uninstall.setEnabled(True)
            self.lsvc_btn_start.setEnabled(True)
            self.lsvc_btn_stop.setEnabled(False)
        else:
            self.lsvc_btn_install.setEnabled(False)
            self.lsvc_btn_uninstall.setEnabled(False)
            self.lsvc_btn_start.setEnabled(False)
            self.lsvc_btn_stop.setEnabled(False)

    def _svc_linux_install(self):
        self._save_config_from_ui()
        cfg = self._get_server_config()
        name = self.lsvc_name.text().strip()
        if not name:
            QMessageBox.warning(self, tr("提示"), tr("请输入服务名称"))
            return
        if not cfg["exe_path"] or not os.path.isfile(cfg["exe_path"]):
            QMessageBox.warning(self, tr("提示"), tr("llama-server.exe 不存在，请先下载版本"))
            return
        if not cfg["model"] or not os.path.isfile(cfg["model"]):
            QMessageBox.warning(self, tr("提示"), tr("模型文件不存在，请先下载模型"))
            return
        args = build_server_args(cfg)[1:]
        wdir = os.path.dirname(cfg["exe_path"])
        user_level = self.lsvc_level_user.isChecked()
        self.linux_svc_mgr.install(name, cfg["exe_path"], args, wdir, user_level)

    def _svc_linux_uninstall(self):
        name = self.lsvc_name.text().strip()
        if not name:
            return
        user_level = self.lsvc_level_user.isChecked()
        self.linux_svc_mgr.uninstall(name, user_level)

    def _svc_linux_start(self):
        name = self.lsvc_name.text().strip()
        if not name:
            return
        user_level = self.lsvc_level_user.isChecked()
        self.linux_svc_mgr.start(name, user_level)

    def _svc_linux_stop(self):
        name = self.lsvc_name.text().strip()
        if not name:
            return
        user_level = self.lsvc_level_user.isChecked()
        self.linux_svc_mgr.stop(name, user_level)

    def _refresh_linux_service_status(self):
        name = self.lsvc_name.text().strip()
        if not name:
            self.lsvc_install_label.setText(tr("未知"))
            self.lsvc_status_label.setText(tr("未知"))
            self._set_lsvc_buttons("unknown")
            return
        user_level = self.lsvc_level_user.isChecked()
        st = self.linux_svc_mgr.status(name, user_level)

        if st in ("SERVICE_RUNNING", "SERVICE_STOPPED"):
            self.lsvc_install_label.setText(tr("已安装"))
        elif st == "NOT_INSTALLED":
            self.lsvc_install_label.setText(tr("未安装"))
        else:
            self.lsvc_install_label.setText(tr("未知"))

        if st == "SERVICE_RUNNING":
            self.lsvc_status_label.setText(tr("运行中"))
            self._set_lsvc_buttons("running")
        elif st == "SERVICE_STOPPED":
            self.lsvc_status_label.setText(tr("已停止"))
            self._set_lsvc_buttons("stopped")
        elif st == "NOT_INSTALLED":
            self.lsvc_status_label.setText(tr("未安装"))
            self._set_lsvc_buttons("install")
        elif st == "SYSTEMD_NOT_FOUND":
            self.lsvc_status_label.setText(tr("systemd 不可用"))
            self._set_lsvc_buttons("unknown")
        else:
            self.lsvc_status_label.setText(st)
            self._set_lsvc_buttons("unknown")

    # ═══════════ 日志 ═══════════

    def _log(self, msg):
        self.log_view.appendPlainText(msg)

    def _log_error(self, msg):
        self._log(msg)
        self.statusBar().showMessage(msg[:80], 5000)

    # ═══════════ 关闭时清理 ═══════════

    def closeEvent(self, event):
        self._save_config_from_ui()
        if self.server_mgr.is_running():
            self.server_mgr.stop()
        super().closeEvent(event)
