# llama.cpp Control UI

A desktop GUI for managing [llama.cpp](https://github.com/ggml-org/llama.cpp) server instances and GGUF models.

## Features

- **llama.cpp Version Management** — Browse GitHub releases, download and install specific versions (with platform-aware directory naming to avoid conflicts)
- **Model Management** — Search and download GGUF models from ModelScope, manage local model files
- **Server Configuration** — Full GUI for configuring llama-server parameters:
  - Model selection with auto-detected mmproj support
  - Context length slider with GGUF metadata auto-detection
  - GPU layer control with "All" option
  - Flash Attention, K/V cache quantization, Memory Map
  - Reasoning mode
  - Speculative Decoding settings (draft model, draft GPU layers, draft cache types)
  - Real-time command preview
- **Service Control** — Start/stop server, install as Windows service via NSSM

## Requirements

- Python 3.10+
- Windows (primary), macOS/Linux (partial support)

## Installation

```bash
pip install -r requirements.txt
```

## Usage

```bash
python main.py
```

Or use the provided scripts:

```bash
# Windows
run.bat

# Linux/macOS
bash run.sh
```

## Building

To package as a standalone Windows executable:

```bash
pip install pyinstaller
pyinstaller --onefile --windowed --icon=app.ico main.py
```

## Project Structure

```
├── main.py                  # Entry point
├── app.ico                  # Application icon
├── requirements.txt         # Python dependencies
├── modules/
│   ├── main_window.py       # Main window UI and logic
│   ├── config_manager.py    # Configuration persistence
│   ├── server_manager.py    # Server process management
│   ├── service_manager.py   # Windows service (NSSM) management
│   ├── model_downloader.py  # Model download from ModelScope
│   └── version_fetcher.py   # GitHub release fetcher
└── tools/
    └── nssm.zip             # NSSM for Windows service installation
```

## License

[MIT License](LICENSE) — Free for personal and commercial use.
