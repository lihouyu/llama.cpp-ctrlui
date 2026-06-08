"""从 ModelScope / HuggingFace 下载模型"""

import os
import requests
from PyQt6.QtCore import QObject, pyqtSignal, QRunnable
from modules.i18n import tr, tr_format


def search_modelscope(keyword: str, page_number=1, page_size=10, sort_by="id", order="desc") -> dict:
    """使用 ModelScope API 搜索模型，返回 {"models": [...], "has_more": True/False}，直接搜索GGUF模型
    
    Args:
        keyword: 搜索关键词
        page_number: 页码
        page_size: 每页数量
        sort_by: 排序方式 ("id" 或 "downloads")
        order: 排序顺序 ("asc" 或 "desc")
    """
    try:
        url = "https://modelscope.cn/openapi/v1/models"
        # 在搜索关键词中添加GGUF，让API直接过滤GGUF模型
        search_query = f"{keyword} gguf" if keyword else "gguf"
        params = {
            "search": search_query,
            "page_size": page_size,
            "page_number": page_number,
        }
        
        # 添加排序参数
        if sort_by == "downloads":
            params["sort"] = "downloads"
            params["order"] = order
        
        response = requests.get(url, params=params, timeout=30)
        response.raise_for_status()
        data = response.json()
        models = []
        
        if data.get("success"):
            item_list = data.get("data", {}).get("models", [])
            for item in item_list:
                model_id = item.get("id")
                downloads = item.get("downloads", 0)
                # 确认是GGUF模型（双重检查）
                if model_id and "gguf" in model_id.lower():
                    models.append({
                        "id": model_id,
                        "downloads": downloads,
                    })
        
        # 如果按模型ID排序，在客户端排序（因为API可能不支持按ID排序）
        if sort_by == "id":
            reverse = (order == "desc")
            models = sorted(models, key=lambda x: x.get("id", ""), reverse=reverse)
        
        # 判断是否还有更多结果（如果返回的模型数量少于page_size，说明到底了）
        has_more = len(models) >= page_size
        
        return {"models": models, "has_more": has_more}
    except Exception as e:
        print(f"ModelScope search error: {e}")
        return {"models": [], "has_more": False}


def list_gguf_files(model_id: str) -> list:
    """获取模型仓库中所有GGUF文件列表"""
    try:
        url = f"https://modelscope.cn/api/v1/models/{model_id}/repo/files"
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        data = response.json()
        files = []
        
        # 检查响应是否成功（Code为200或Success为True）
        if data.get("Code") == 200 or data.get("Success"):
            file_list = data.get("Data", {}).get("Files", [])
            for f in file_list:
                filename = f.get("Name") or f.get("name") or f.get("Key") or f.get("key")
                if filename and filename.lower().endswith(".gguf"):
                    files.append({
                        "name": filename,
                        "size": f.get("Size", 0)
                    })
        
        return sorted(files, key=lambda x: x["name"])
    except Exception as e:
        print(f"List GGUF files error: {e}")
        return []


class DownloadWorker(QRunnable):
    """后台下载模型，通过 Qt signals 报告进度"""

    class Signals(QObject):
        progress = pyqtSignal(int, int, str)
        finished = pyqtSignal(str)
        error = pyqtSignal(str)
        cancelled = pyqtSignal()

    def __init__(self, model_id: str, target_dir: str, source: str = "modelscope", files_to_download=None):
        super().__init__()
        self.signals        = self.Signals()
        self.model_id       = model_id
        self.target_dir     = target_dir
        self.source         = source
        self.files_to_download = files_to_download  # 可选：指定要下载的文件列表
        self._cancelled     = False

    def cancel(self):
        """取消下载"""
        self._cancelled = True

    def run(self):
        try:
            os.makedirs(self.target_dir, exist_ok=True)

            if self.source == "modelscope":
                self._download_modelscope()
            else:
                self._download_huggingface()

            if self._cancelled:
                self.signals.cancelled.emit()
            else:
                local_path = os.path.join(
                    self.target_dir, self.model_id.replace("/", "--")
                )
                self.signals.finished.emit(local_path)

        except Exception as e:
            self.signals.error.emit(str(e))

    def _download_modelscope(self):
        """使用 requests 流式下载，支持进度报告和取消"""
        files = self.files_to_download if self.files_to_download else []
        if not files:
            # 如果没有指定文件，使用 snapshot_download
            from modelscope.hub.snapshot_download import snapshot_download
            snapshot_download(
                self.model_id,
                cache_dir=self.target_dir,
                local_dir=os.path.join(self.target_dir, self.model_id.replace("/", "--")),
                revision='master'
            )
            return
        
        # 创建目标目录
        local_dir = os.path.join(self.target_dir, self.model_id.replace("/", "--"))
        os.makedirs(local_dir, exist_ok=True)
        
        # 逐个下载文件并报告进度
        total_files = len(files)
        for idx, filename in enumerate(files):
            if self._cancelled:
                break
            
            # 构建下载URL
            url = f"https://modelscope.cn/models/{self.model_id}/resolve/master/{filename}"
            target_path = os.path.join(local_dir, filename)
            
            # 创建子目录
            os.makedirs(os.path.dirname(target_path), exist_ok=True)
            
            # 使用 requests 流式下载
            self.signals.progress.emit(idx, total_files, f"{tr_format('正在下载 {}', filename)} ({idx+1}/{total_files})")
            
            try:
                response = requests.get(url, stream=True, timeout=300)
                response.raise_for_status()
                
                total_size = int(response.headers.get('content-length', 0))
                downloaded = 0
                
                with open(target_path, 'wb') as f:
                    for chunk in response.iter_content(chunk_size=8192):
                        if self._cancelled:
                            break
                        if chunk:
                            f.write(chunk)
                            downloaded += len(chunk)
                            if total_size > 0:
                                # 计算总体进度：已完成文件数 + 当前文件进度
                                file_progress = downloaded / total_size
                                overall_progress = (idx + file_progress) / total_files
                                percentage = int(overall_progress * 100)
                                size_mb = downloaded / (1024 * 1024)
                                total_mb = total_size / (1024 * 1024)
                                self.signals.progress.emit(
                                    percentage, 100,
                                    f"{tr_format('正在下载 {}', filename)} ({size_mb:.1f}/{total_mb:.1f} MB)"
                                )
                
                # 如果取消，删除未完成的文件
                if self._cancelled and os.path.exists(target_path):
                    os.remove(target_path)
                
            except Exception as e:
                if not self._cancelled:
                    self.signals.progress.emit(idx, total_files, f"{tr_format('下载失败 {}', filename)}: {e}")
        
        if not self._cancelled:
            self.signals.progress.emit(100, 100, tr_format("下载完成，共 {} 个文件", total_files))

    def _download_huggingface(self):
        try:
            from huggingface_hub import snapshot_download
            snapshot_download(
                repo_id=self.model_id,
                cache_dir=self.target_dir,
                resume_download=True,
            )
        except ImportError:
            repo_url = f"https://huggingface.co/{self.model_id}"
            target = os.path.join(self.target_dir, self.model_id.replace("/", "--"))
            subprocess.run(["git", "clone", repo_url, target], check=True)
