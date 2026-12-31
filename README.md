# Spoolix

Spoolix is a download manager for Windows and Linux. Queue files from the desktop
or a Chrome or Edge tab, pause a transfer, and resume from a verified checkpoint
when the server supports it.

## Quick start

Use Python 3.11 or newer. From the checkout, create a virtual environment and
activate it with the command for your shell.

```sh
python -m venv .venv
# Linux
source .venv/bin/activate
# Windows PowerShell
.\.venv\Scripts\Activate.ps1
```

Install Spoolix and start the desktop.

```sh
python -m pip install -e .
python main.py
```

**Add download** accepts a URL, destination, filename, category, priority,
request headers and referer. Higher priorities run first. **Settings** controls
the default folder, simultaneous downloads, downloads per host and shared
HTTP(S) speed cap. Zero means unlimited. When a tray is available, closing the
window hides it. Choose **Quit Spoolix** in the tray to shut down.

To run the same queue and API without loading Qt, stop the desktop first and run

```sh
python main.py --headless
```

Press Ctrl+C to shut down. Use one process per database. New installations use
`~/.spoolix/spoolix.db`. Existing checkout and per-user databases are reused
in place. Spoolix backs up a v1 database before migration. Use `--database PATH`
to select a specific history file.

## Chrome and Edge

1. Open `chrome://extensions` or `edge://extensions` and enable **Developer mode**.
2. Choose **Load unpacked**, select the repository's `extension/` folder and
   copy its extension ID.
3. Generate the Native Messaging manifest, replacing the example ID. Pass a
   second ID separated by a space if the browsers assigned different IDs.

   ```sh
   python main.py --install-native-host abcdefghijklmnopabcdefghijklmnop
   ```

4. Register the printed path for `com.spoolix.native_host` using the
   [browser-specific instructions](extension/README.md#registering-a-host).
   Repeat registration after moving the launcher or upgrading from a previous host.
5. Start Spoolix with its default port and token location, then use **Settings →
   Check connection** in the extension. Right-click a link and select
   **Download with Spoolix**.

The browser starts a local host process. It sends authenticated requests to
`127.0.0.1:6801`. Both processes must run as the same user. Cookie forwarding
is opt-in and restricted to approved origins.

## Architecture

| Directory | Responsibility |
| --- | --- |
| `engine/` | HTTP ranges, remote identity checks, retries and durable positioned writes |
| `core/` | Queue, scheduler, SQLite WAL history, protocol adapters and ordered events |
| `ipc/` | Authenticated loopback API, event stream, Native Messaging host and manifest setup |
| `desktop/` | PyQt6 window, dialogs, tray and background asyncio bridge |
| `extension/` | Manifest V3 capture, service worker, popup and options |

See [architecture](docs/ARCHITECTURE.md) and [security](docs/SECURITY.md).
Media tools are optional. Install `.[media]` for yt-dlp and put FFmpeg on
your PATH for remuxing. Torrent support needs compatible libtorrent Python bindings.

## Offline tests

Install Node.js 22 for the extension checks. Install test dependencies once,
then run the full suite. Tests use temporary files, offscreen Qt and loopback
servers on ephemeral ports. No browser profile or external service is required.

```sh
python -m pip install -e ".[dev]"
pytest -q
```

## Build

Install the build tools with `python -m pip install -e ".[build]"`. Run
`bash scripts/build_linux.sh` on Linux or `.\scripts\build_windows.ps1`
in PowerShell. Both scripts smoke-test the generated manifest and native framing.
Keep the whole `dist/Spoolix/` folder together. It contains the Spoolix executable,
the `spoolix-native-host` launcher and their shared runtime. Use the executable
in place of `python main.py` for the commands above.

[MIT license](LICENSE)
