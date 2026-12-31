# One distribution with separate entry points. Both need binary-capable stdio.
import ssl
from pathlib import Path

root = Path(SPECPATH).parent
# Some Python distributions load a CA rejection list next to ssl.py at startup.
ssl_data = [(str(p), ".") for p in Path(ssl.__file__).parent.glob("*-rejected-cas.pem")]


def launcher(entry, name):
    analysis = Analysis([str(root / entry)], pathex=[str(root)], datas=ssl_data)
    executable = EXE(
        PYZ(analysis.pure), analysis.scripts, [], exclude_binaries=True,
        name=name, console=True, upx=False,
    )
    return executable, analysis.binaries, analysis.datas


app = launcher("main.py", "Spoolix")
host = launcher("scripts/native_entry.py", "spoolix-native-host")
distribution = COLLECT(*app, *host, name="Spoolix", upx=False)
