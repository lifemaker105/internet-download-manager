# IDM - Internet Download Manager

![Version](https://img.shields.io/badge/version-1.0.0-blue)
![License](https://img.shields.io/badge/license-MIT-green)
![Platform](https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-orange)
![Chrome](https://img.shields.io/badge/chrome-extension-yellow)

> A fast, open source download manager with Chrome extension integration,
> multi-chunk parallel downloading, and smart file detection.

## ✨ Features

- ⚡ Multi-chunk parallel downloader with resumable transfers
- 🔎 Smart file detection and scoring for links, media, and redirects
- 🌐 Async bridge API for browser-to-desktop communication
- 🧩 Chrome extension with page capture, popup controls, and queue actions
- 🔐 Authenticated local IPC and encrypted credential handling
- 🗂️ Download categorization and configurable save locations
- 📊 Transfer telemetry, speed tracking, and health monitoring
- 🧵 Concurrent download queue management with cancellation support
- 🖥️ Qt desktop UI with tray integration and minimized background mode

## 📸 Screenshots

- Desktop app screenshot: `docs/screenshots/desktop-app.png`
- Extension popup screenshot: `docs/screenshots/extension-popup.png`
- Download dialog screenshot: `docs/screenshots/download-dialog.png`

## 🚀 Quick Start

### Requirements

- Python 3.11+
- Windows, Linux, or macOS
- Google Chrome (for extension integration)

### Installation

1. Clone the repository:

```bash
git clone https://github.com/your-org/idm.git
cd idm
```

2. Create and activate a virtual environment:

```powershell
py -m venv .venv
& ".\.venv\Scripts\Activate.ps1"
```

```bash
python3 -m venv .venv
source .venv/bin/activate
```

3. Install dependencies:

```bash
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

4. Start the desktop app:

```bash
python main.py
```

Use `python main.py --headless` to run the same queue and authenticated loopback
API without Qt. Run one mode at a time for a given database. Use Ctrl+C to stop
the daemon. In the desktop app, closing the window hides it when a tray is
available. Use **Quit Prism** in the tray menu to shut down.

### Install the Chrome Extension

1. Open `chrome://extensions`
2. Enable Developer mode
3. Click Load unpacked
4. Select the `extension/` folder

Follow the [native host setup instructions](extension/README.md) to register
the extension ID with Chrome or Edge.

## 📖 How It Works

```mermaid
flowchart LR
    A[Browser tab] --> B[Extension]
    B --> C[Native host]
    C --> D[Authenticated loopback API]
    D --> E[CoreManager]
    F[Desktop bridge] <--> E
    E --> G[Transfer adapters]
    G --> H[Saved file]
```

## ⚙️ Configuration

Use **Settings** in Prism to change the default folder, simultaneous downloads,
downloads per host and total direct HTTP(S) speed cap. A limit of zero means
unlimited speed. Queue limits govern new admissions. The speed cap applies to
active transfers too. External tools and other protocol adapters set their own rates.

Both modes use `~/.idm/prism.db` unless an existing `data/downloads.db` is
present in the checkout. Use `--database PATH` to select another file.
The core backs up a legacy database before upgrading it. Settings live in the
same database as the download history. The default API listens on
`127.0.0.1:6801`. Keep that port and the default token location when using
the browser extension.

## 🔧 Building from Source

### Windows

```powershell
powershell -ExecutionPolicy Bypass -File scripts/build_windows.ps1
```

### Linux

```bash
chmod +x scripts/build_linux.sh
./scripts/build_linux.sh
```

## 🤝 Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for the full guide.

Quick guide:

1. Fork the repository
2. Create a feature branch
3. Add tests for changes
4. Open a pull request

## 📋 Changelog

See [CHANGELOG.md](CHANGELOG.md).

## 📄 License

This project is licensed under the MIT License. See [LICENSE](LICENSE).

## 🏷️ Release Strategy

Versioning follows Semantic Versioning:

| Version Type | When to Use | Example |
| --- | --- | --- |
| Patch `1.0.X` | Bug fixes only | `1.0.1` - fix double download |
| Minor `1.X.0` | New features, backwards compatible | `1.1.0` - add FTP support |
| Major `X.0.0` | Breaking changes, major rewrites | `2.0.0` - new UI overhaul |

How to release a new version:

1. Update `CHANGELOG.md` and move Unreleased items to a version section.
2. Bump versions in `pyproject.toml` and `extension/manifest.json`.
3. Commit: `chore: release v1.0.1`
4. Tag: `git tag v1.0.1`
5. Push: `git push && git push --tags`
6. GitHub Actions builds artifacts automatically.
# internet-download-manager
