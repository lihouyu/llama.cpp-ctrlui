# llama.cpp Control UI

A desktop GUI for managing [llama.cpp](https://github.com/ggml-org/llama.cpp) server and GGUF models.

## Features

- **Version Management** — Browse GitHub Releases, download and install specific llama.cpp versions with automatic platform detection and directory conflict avoidance
- **Model Management** — Search and download GGUF models from ModelScope with pagination and sorting (by downloads or model ID), plus local model file management
- **Server Configuration** — Full graphical configuration for llama-server parameters:
  - Model selection with automatic mmproj file detection and offload control
  - Context length slider with automatic GGUF metadata reading
  - GPU layers control with "All" toggle and per-model layer count detection
  - Flash Attention, K/V cache quantization, Memory Map
  - Reasoning mode (auto/on/off)
  - Speculative Decoding settings (draft type, draft model, draft GPU layers, draft cache quantization)
  - Tool calling support (chat template file, Jinja toggle)
  - Extra arguments for any additional parameters
  - Real-time command preview
- **Server Control** — Start/stop the server with real-time log output and process monitoring
- **Windows Service** — Install/uninstall/start/stop as a Windows service via NSSM with automatic NSSM download and UAC elevation
- **Linux systemd Service** — Install/uninstall/start/stop as a user-level or system-level systemd service
- **Multi-language Support** — English, Simplified Chinese, Japanese, French (switchable in Preferences)
- **Theme System** — Three built-in themes: Default (light), Warm, Cyber (dark), with instant preview
- **GGUF Metadata Parser** — Automatically reads context length and layer count from GGUF files to configure optimal server settings

## Screenshots

The application has six tabs:

1. **llama.cpp Versions** — browse GitHub releases, view release notes, select and download platform-specific assets
2. **Model Management** — search ModelScope for GGUF models, browse GGUF files, download selected files with progress tracking
3. **Server Settings** — configure all server parameters with sub-tabs for basic, spec, and tool calling options
4. **Run Control** — start/stop the server and view real-time output logs
5. **Windows Service** / **Linux Service** — install and manage the server as a system service (platform-dependent tab)
6. **Preferences** — language and theme selection, author and license information

## Requirements

- Python 3.10+
- Windows (primary target), macOS/Linux (partial support)

### Dependencies

| Package     | Minimum Version | Purpose                  |
|-------------|-----------------|--------------------------|
| PyQt6       | 6.6.0           | GUI framework            |
| psutil      | 5.9.0           | Process monitoring       |
| requests    | 2.31.0          | HTTP downloads and API calls |
| modelscope  | 1.30.0          | ModelScope model downloads  |

## Installation

Automated setup (installs uv, creates virtual environment, and installs dependencies):

```bash
# Windows
setup.bat

# Linux/macOS
bash setup.sh
```

Or manually:

```bash
pip install -r requirements.txt
```

## Usage

```bash
python main.py
```

Or use the launch scripts:

```bash
# Windows
run.bat

# Linux/macOS
bash run.sh
```

## Packaging

Build a standalone Windows executable:

```bash
pip install pyinstaller
pyinstaller --onefile --windowed --icon=app.ico main.py
```

## Project Structure

```
llama.cpp-ctrlui/
├── main.py                      # Application entry point
├── app.ico                      # Application icon (Windows)
├── app.png                      # Application icon preview
├── requirements.txt             # Python dependencies
├── run.bat / run.sh             # Launch scripts
├── setup.bat / setup.sh         # First-time setup scripts
├── modules/
│   ├── main_window.py           # Main window UI and all interaction logic
│   ├── config_manager.py        # JSON config persistence (~/.llama_ctrlui/config.json)
│   ├── server_manager.py        # llama-server subprocess management (start/stop/monitor)
│   ├── service_manager.py       # Windows service management via NSSM (auto-download)
│   ├── linux_service_manager.py # Linux systemd service management (user/system level)
│   ├── model_downloader.py      # ModelScope GGUF model downloader with progress
│   ├── version_fetcher.py       # GitHub Releases API fetcher for llama.cpp versions
│   ├── i18n.py                  # Internationalization framework (tr() function)
│   ├── theme_manager.py         # QSS theme loading and switching
│   └── translations/
│       ├── en.py                # English translations
│       ├── zh_CN.py             # Simplified Chinese translations
│       ├── ja.py                # Japanese translations
│       └── fr.py                # French translations
├── themes/
│   ├── default.qss              # Default light theme
│   ├── warm.qss                 # Warm color theme
│   └── cyber.qss                # Cyber dark theme
└── tools/
    └── nssm.zip                 # NSSM archive for Windows service installation
```

## Configuration

All settings are saved to `~/.llama_ctrlui/config.json` and include:

- `llama_install_dir` — installation directory for llama.cpp versions
- `model_dir` — directory for downloaded GGUF models
- `language` — UI language code (en, zh_CN, ja, fr)
- `theme` — theme identifier (default, warm, cyber)
- `server.*` — all server parameters (host, port, context size, GPU layers, flash attention, spec decoding, tool calling, etc.)
- `service.*` — Windows/Linux service settings

## License

[MIT License](LICENSE)

## Author

HouYu Li <karadog@gmail.com>