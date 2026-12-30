"""Prism desktop, authenticated headless daemon and browser setup."""
from __future__ import annotations

import argparse
import asyncio
import os
import signal
import sys
from contextlib import contextmanager
from pathlib import Path

from desktop.api import runtime
from desktop.config import RuntimeOptions
from ipc.install import install_native_host
from utils.legacy_config import (  # noqa: F401 - compatibility for existing Python callers
    BatchedConfigSaver, deep_merge, get_default_config, get_theme_stylesheet, load_config, save_config,
)


@contextmanager
def exit_signals(callback):
    previous = {}
    try:
        for sig in (signal.SIGINT, signal.SIGTERM):
            previous[sig] = signal.signal(sig, lambda *_: callback())
        yield
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


async def run_headless(options: RuntimeOptions) -> None:
    loop = asyncio.get_running_loop()
    stop = asyncio.Event()
    with exit_signals(lambda: loop.call_soon_threadsafe(stop.set)):
        async with runtime(options) as (_, address):
            print(f"Prism listening at {address}", flush=True)
            await stop.wait()


def run_gui(options: RuntimeOptions, *, tray: bool, minimized: bool) -> int:
    if sys.platform.startswith("linux") and not any(
        os.environ.get(key) for key in ("DISPLAY", "WAYLAND_DISPLAY", "QT_QPA_PLATFORM")
    ):
        print("No desktop display available. Use --headless to run the daemon.", file=sys.stderr)
        return 1
    try:
        from PyQt6.QtCore import QTimer
        from PyQt6.QtWidgets import QApplication, QMessageBox

        from desktop.bridge import DesktopBridge
        from desktop.main_window import MainWindow
    except ImportError as exc:
        print(f"Unable to load the desktop ({exc}). Install PyQt6 or use --headless.",
              file=sys.stderr)
        return 1

    app = QApplication([sys.argv[0]])
    app.setApplicationName("Prism")
    bridge = DesktopBridge(options)
    window = MainWindow(bridge, tray=tray)

    def fatal(message):
        QMessageBox.critical(window, "Prism could not run", message)
        app.exit(1)

    bridge.fatal.connect(fatal)
    app.aboutToQuit.connect(bridge.shutdown)
    if not minimized:
        window.show()
    elif not window.tray:
        window.showMinimized()
    # Return periodically to Python so SIGINT/SIGTERM work even when Qt is idle.
    pulse = QTimer(app)
    pulse.timeout.connect(lambda: None)
    pulse.start(250)
    with exit_signals(app.quit):
        bridge.start()
        try:
            return app.exec()
        finally:
            bridge.shutdown()
            bridge.join()  # Qt has exited. Let CoreManager finish verification and close WAL.


def main(argv: list[str] | None = None) -> int:
    defaults = RuntimeOptions()
    parser = argparse.ArgumentParser(prog="idm", description="Prism download manager")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--headless", action="store_true", help="Run the local API without Qt")
    mode.add_argument("--install-native-host", nargs="+", metavar="EXTENSION_ID",
                      help="Write a Chrome/Edge manifest for one or more extension IDs")
    parser.add_argument("--manifest-dir", type=Path, default=Path.home() / ".idm")
    parser.add_argument("--native-host-path", type=Path, help="Installed prism-native-host launcher")
    parser.add_argument("--database", type=Path, default=defaults.database)
    parser.add_argument("--download-dir", type=Path, default=defaults.download_dir,
                        help="Initial folder until changed in Settings")
    parser.add_argument("--port", type=int, default=defaults.port)
    parser.add_argument("--token-path", type=Path)
    parser.add_argument("--no-tray", action="store_true")
    parser.add_argument("--minimized", action="store_true")
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("Port must be between 0 and 65535")
    options = RuntimeOptions(args.database.expanduser(), args.download_dir.expanduser().resolve(),
                             args.port, args.token_path)
    try:
        if args.install_native_host:
            print(install_native_host(args.install_native_host, args.manifest_dir,
                                      args.native_host_path))
        elif args.headless:
            asyncio.run(run_headless(options))
        else:
            return run_gui(options, tray=not args.no_tray, minimized=args.minimized)
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"Prism startup failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
