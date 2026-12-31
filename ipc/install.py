"""Write a user-local Chrome/Edge Native Messaging manifest."""
import json
import os
import shlex
import shutil
import sys
from pathlib import Path

from .native_host import HOST_NAME, manifest

_WINDOWS_REG_KEYS = (
    rf"Software\Google\Chrome\NativeMessagingHosts\{HOST_NAME}",
    rf"Software\Microsoft\Edge\NativeMessagingHosts\{HOST_NAME}",
)


def _find_launcher(executable: Path, windows: bool) -> Path | None:
    name = "spoolix-native-host.exe" if windows else "spoolix-native-host"
    candidates = [executable.with_name(name)]
    if windows:
        candidates.append(executable.parent / "Scripts" / name)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    found = shutil.which(name)
    return Path(found) if found else None


def _register_windows_host(manifest_path: Path) -> None:
    import winreg
    for subkey in _WINDOWS_REG_KEYS:
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(key, "", 0, winreg.REG_SZ, str(manifest_path))


def _cmd_escape(value: Path) -> str:
    return str(value).replace("%", "%%")


def install_native_host(
    ids: list[str],
    directory: Path,
    launcher: Path | None = None,
    *,
    register: bool = False,
) -> Path:
    directory = directory.expanduser().resolve()
    windows = sys.platform == "win32"
    executable = Path(sys.executable)
    if launcher is None:
        launcher = _find_launcher(executable, windows)
    default_name = "spoolix-native-host.cmd" if windows else "spoolix-native-host"
    target = launcher.resolve() if launcher else directory / default_name
    data = manifest(target, ids)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if launcher is None:
        # Browsers launch executables without arguments and with an arbitrary cwd.
        root = Path(__file__).resolve().parents[1]
        if windows:
            script = (
                "@echo off\n"
                "setlocal\n"
                f'cd /d "{_cmd_escape(root)}" || exit /b 1\n'
                f'"{_cmd_escape(executable)}" -m ipc.native_host %*\n'
            )
            target.write_text(script, encoding="utf-8", newline="\r\n")
        else:
            script = (
                "#!/bin/sh\n"
                f"cd {shlex.quote(str(root))} || exit 1\n"
                f'exec {shlex.quote(str(executable))} -m ipc.native_host "$@"\n'
            )
            target.write_text(script, encoding="utf-8", newline="\n")
            target.chmod(0o700)
    elif not target.is_file() or not os.access(target, os.X_OK):
        raise ValueError("Expected an executable native host launcher")
    path = directory / f"{HOST_NAME}.json"
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    if windows and register:
        _register_windows_host(path)
    return path
