import io
import json
import os
import stat
import struct
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from ipc import auth, native_host


def test_one_install_secret_with_private_permissions(tmp_path):
    store = auth.TokenStore(tmp_path / "private" / "ipc.token")
    with ThreadPoolExecutor(4) as pool:
        keys = list(pool.map(lambda _: store.load_or_create(), range(8)))
    assert set(keys) == {store.load()}
    assert len(bytes.fromhex(keys[0])) == 32
    assert auth.TokenStore(tmp_path / "other").load_or_create() != keys[0]
    if os.name == "posix":
        assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
        store.path.chmod(0o644)
        assert store.load() == keys[0]
        assert stat.S_IMODE(store.path.stat().st_mode) == 0o600
    store.path.write_bytes(b"bad")
    with pytest.raises((ValueError, OSError)):
        store.load_or_create()


def test_windows_store_uses_protection_both_ways(tmp_path, monkeypatch):
    calls = []

    def protect(data, *, protect):
        calls.append(protect)
        return bytes(b ^ 255 for b in data)

    monkeypatch.setattr(auth, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(auth, "_dpapi", protect)
    store = auth.TokenStore(tmp_path / "secret")
    key = store.load_or_create()
    assert key.encode() not in store.path.read_bytes()
    assert store.load() == key
    assert calls == [True, False, False]


def test_manifest_limits_callers(tmp_path):
    path = tmp_path / "spoolix-native-host.exe"
    ids = ["a" * 32, "p" * 32]
    data = json.loads(json.dumps(native_host.manifest(path, ids)))
    assert data["allowed_origins"] == [f"chrome-extension://{key}/" for key in ids]
    assert data["path"] == str(path)
    assert data["type"] == "stdio"
    for invalid in ([], ["*"], [ids[0] + "/"]):
        with pytest.raises(ValueError):
            native_host.manifest(path, invalid)


def test_utf8_framing_partial_reads_and_newline_length_byte():
    class SlowStream(io.BytesIO):
        def read(self, n):
            return super().read(min(2, n))

    stream = SlowStream()
    for message in ({"k": "ab"}, {"s": "雪\n🌐"}):
        native_host.write_message(stream, message)
    assert stream.getvalue()[:4] == b"\n\x00\x00\x00"
    stream.seek(0)
    assert native_host.read_message(stream) == {"k": "ab"}
    assert native_host.read_message(stream) == {"s": "雪\n🌐"}
    assert native_host.read_message(stream) is None


@pytest.mark.parametrize("frame", [
    b"\0", b"\0" * 4, b"\xff" * 4, struct.pack("<I", 9) + b"{}",
    struct.pack("<I", 1) + b"\xff", struct.pack("<I", 2) + b"[]",
])
def test_invalid_frame_stops_cleanly(frame):
    out = io.BytesIO()
    native_host.run(io.BytesIO(frame), out)
    out.seek(0)
    assert native_host.read_message(out)["ok"] is False
    assert not out.read()


def test_native_host_never_accepts_transport_overrides(tmp_path):
    for message in [{"action": "fetch"}, {"action": "health", "port": 8080},
                    {"action": "command", "payload": {"id": "../health"}},
                    {"action": "list_downloads", "payload": {"url": "https://example.org"}}]:
        assert native_host.forward(message, token_path=tmp_path / "absent") == {
            "ok": False, "error": "Invalid native action"}
