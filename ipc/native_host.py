"""Chrome/Edge native messaging. stdout is exclusively a framed binary channel."""
from __future__ import annotations

import http.client
import json
import os
import re
import struct
import sys
from pathlib import Path
from typing import BinaryIO

from . import PORT
from .auth import TokenStore

HOST_NAME = "com.spoolix.native_host"
MAX_FRAME = 1024 * 1024
_LENGTH = struct.Struct("<I")


def manifest(executable: str | Path, extension_ids: list[str]) -> dict:
    """Return a native host manifest for a locally installed console launcher."""
    if not Path(executable).is_absolute() or not extension_ids:
        raise ValueError("Absolute launcher path and extension IDs required")
    if any(not re.fullmatch("[a-p]{32}", item) for item in extension_ids):
        raise ValueError("Invalid Chrome/Edge extension ID")
    return {
        "name": HOST_NAME, "description": "Spoolix desktop bridge",
        "path": str(executable), "type": "stdio",
        "allowed_origins": [f"chrome-extension://{item}/" for item in extension_ids],
    }


def _read_exact(stream: BinaryIO, count: int) -> bytes:
    data = bytearray()
    while len(data) < count:
        chunk = stream.read(count - len(data))
        if not chunk:
            raise EOFError("Truncated native message")
        data.extend(chunk)
    return bytes(data)


def read_message(stream: BinaryIO) -> dict | None:
    first = stream.read(1)
    if not first:
        return None
    length, = _LENGTH.unpack(first + _read_exact(stream, 3))
    if not 0 < length <= MAX_FRAME:
        raise ValueError("Invalid native message size")
    message = json.loads(_read_exact(stream, length).decode("utf-8"))
    if not isinstance(message, dict):
        raise ValueError("Expected a JSON object")
    return message


def _encode(message: dict) -> bytes:
    return json.dumps(message, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def write_message(stream: BinaryIO, message: dict) -> None:
    raw = _encode(message)
    if len(raw) > MAX_FRAME:
        raw = _encode({"ok": False, "error": "Response exceeds native message limit"})
    stream.write(_LENGTH.pack(len(raw)))
    stream.write(raw)
    stream.flush()


def _route(message: dict) -> tuple[str, str, bytes | None]:
    action = message.get("action")
    payload = message.get("payload", {})
    if message.keys() - {"action", "payload"} or not isinstance(payload, dict):
        raise ValueError("Invalid request")
    if action == "health" and not payload:
        return "GET", "/v1/health", None
    if action == "list_downloads" and not payload:
        return "GET", "/v1/downloads", None
    if action == "add_download":
        return "POST", "/v1/downloads", _encode(payload)
    if action == "command":
        payload = payload.copy()
        key = payload.pop("id", None)
        if isinstance(key, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", key):
            return "POST", f"/v1/downloads/{key}/commands", _encode(payload)
    raise ValueError("Unknown action or invalid request")


def forward(message: dict, *, port: int = PORT, token_path: str | Path | None = None) -> dict:
    """Only the local process controls the endpoint. Never use proxies or follow redirects."""
    try:
        method, path, body = _route(message)
    except (ValueError, TypeError, RecursionError):
        return {"ok": False, "error": "Invalid native action"}
    try:
        token = TokenStore(token_path).load()
    except (OSError, ValueError):
        return {"ok": False, "error": "Start Spoolix to initialize desktop authentication"}
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        headers = {"Content-Type": "application/json"}
        if path != "/v1/health":
            headers["Authorization"] = f"Bearer {token}"
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        raw = response.read(MAX_FRAME + 1)
        if len(raw) > MAX_FRAME:
            return {"ok": False, "error": "Desktop response too large"}
        if response.status == 401:
            return {"ok": False, "error": "Desktop authentication failed"}
        if not 200 <= response.status < 300:
            return {"ok": False, "error": f"Desktop rejected request (HTTP {response.status})"}
        result = json.loads(raw.decode("utf-8"))
        if not isinstance(result, dict):
            raise ValueError("Invalid desktop response")
        return {"ok": True, "data": result}
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        return {"ok": False, "error": "Spoolix not running or unavailable"}
    finally:
        connection.close()


def run(stdin: BinaryIO, stdout: BinaryIO, *, port: int = PORT,
        token_path: str | Path | None = None) -> None:
    while True:
        try:
            message = read_message(stdin)
        except (EOFError, ValueError, RecursionError):
            write_message(stdout, {"ok": False, "error": "Invalid native frame"})
            return
        if message is None:
            return
        write_message(stdout, forward(message, port=port, token_path=token_path))


def main() -> None:
    if sys.platform == "win32":
        import msvcrt

        for stream in (sys.stdin, sys.stdout):
            msvcrt.setmode(stream.fileno(), os.O_BINARY)
    run(sys.stdin.buffer, sys.stdout.buffer)


if __name__ == "__main__":
    main()
