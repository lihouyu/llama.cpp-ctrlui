# llama.cpp Control UI

[llama.cpp](https://github.com/ggml-org/llama.cpp) 服务器管理和 GGUF 模型管理的桌面图形界面。

## 功能特性

- **llama.cpp 版本管理** — 浏览 GitHub Releases，下载安装指定版本（自动识别平台，避免目录冲突）
- **模型管理** — 从 ModelScope 搜索下载 GGUF 模型，管理本地模型文件
- **服务器配置** — 完整的 llama-server 参数图形化配置：
  - 模型选择，自动检测 mmproj 文件
  - 上下文长度滑块，自动读取 GGUF 元数据
  - GPU 层数控制，支持 All 选项
  - Flash Attention、K/V 缓存量化、Memory Map
  - Reasoning 模式
  - Speculative Decoding 设置（Draft 模型、Draft GPU 层数、Draft 缓存类型）
  - 实时命令预览
- **服务控制** — 启动/停止服务器，通过 NSSM 安装为 Windows 服务
- **多语言支持** — 支持简体中文、English、日本語、Français，状态栏切换语言

## 环境要求

- Python 3.10+
- Windows（主要支持），macOS/Linux（部分支持）

## 安装

```bash
pip install -r requirements.txt
```

## 使用

```bash
python main.py
```

或使用启动脚本：

```bash
# Windows
run.bat

# Linux/macOS
bash run.sh
```

## 打包

打包为 Windows 独立可执行文件：

```bash
pip install pyinstaller
pyinstaller --onefile --windowed --icon=app.ico main.py
```

## 项目结构

```
├── main.py                  # 入口文件
├── app.ico                  # 应用图标
├── requirements.txt         # Python 依赖
├── modules/
│   ├── main_window.py       # 主窗口 UI 和逻辑
│   ├── config_manager.py    # 配置持久化
│   ├── server_manager.py    # 服务器进程管理
│   ├── service_manager.py   # Windows 服务（NSSM）管理
│   ├── model_downloader.py  # ModelScope 模型下载
│   ├── version_fetcher.py   # GitHub Release 获取
│   ├── i18n.py              # 国际化框架
│   └── translations/        # 翻译文件
│       ├── zh_CN.py         # 简体中文
│       ├── en.py            # English
│       ├── ja.py            # 日本語
│       └── fr.py            # Français
└── tools/
    └── nssm.zip             # NSSM，用于安装 Windows 服务
```

## 许可证

[MIT License](LICENSE) — 可自由用于个人和商业用途。

## 作者

HouYu Li <karadog@qq.com>
