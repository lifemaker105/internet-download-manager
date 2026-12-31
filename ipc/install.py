"""Write a user-local Chrome/Edge Native Messaging manifest."""
import json
import os
import shlex
import sys
from pathlib import Path

from .native_host import HOST_NAME, manifest


def install_native_host(ids: list[str], directory: Path, launcher: Path | None = None) -> Path:
    directory = directory.expanduser().resolve()
    windows = sys.platform == "win32"
    executable = Path(sys.executable)
    installed = executable.with_name("spoolix-native-host.exe" if windows else "spoolix-native-host")
    if launcher is None and installed.is_file():
        launcher = installed
    if launcher is None and windows:
        raise ValueError("Install spoolix-native-host.exe or specify --native-host-path")
    target = launcher.resolve() if launcher else directory / "spoolix-native-host"
    data = manifest(target, ids)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if launcher is None:
        # Browsers launch executables without arguments and with an arbitrary cwd.
        root = Path(__file__).resolve().parents[1]
        script = ("#!/bin/sh\n"
                  f"cd {shlex.quote(str(root))} || exit 1\n"
                  f'exec {shlex.quote(str(executable))} -m ipc.native_host "$@"\n')
        target.write_text(script, encoding="utf-8")
        target.chmod(0o700)
    elif not target.is_file() or not os.access(target, os.X_OK):
        raise ValueError("Expected an executable native host launcher")
    path = directory / f"{HOST_NAME}.json"
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    return path
