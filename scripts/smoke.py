"""Check both packaged binaries without contacting an existing installation."""
import json
import struct
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def check(directory: Path):
    suffix = ".exe" if sys.platform == "win32" else ""
    app = directory / ("Spoolix" + suffix)
    host = directory / ("spoolix-native-host" + suffix)
    with TemporaryDirectory() as folder:
        subprocess.run([app, "--install-native-host", "a" * 32, "--manifest-dir", folder],
                       cwd=folder, check=True, timeout=30)
        manifest = Path(folder, "com.spoolix.native_host.json")
        data = json.loads(manifest.read_text(encoding="utf-8"))
        if Path(data["path"]) != host or data["name"] != manifest.stem:
            raise RuntimeError("Manifest does not select the bundled native host")
        # An invalid action exercises stdin/stdout without requiring a live server.
        reply = subprocess.run([host], input=struct.pack("<I", 2) + b"{}", cwd=folder,
                               capture_output=True, check=True, timeout=30).stdout
        if struct.unpack("<I", reply[:4])[0] != len(reply) - 4 or json.loads(reply[4:])["ok"]:
            raise RuntimeError("Unexpected native messaging frame")


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve())
