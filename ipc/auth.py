"""Per-user IPC secret and checks independent of the desktop UI."""
from __future__ import annotations

import hmac
import os
import re
import secrets
import stat
import sys
import tempfile
from pathlib import Path

from aiohttp import web

from utils.paths import data_path


def _dpapi(data: bytes, *, protect: bool) -> bytes:
    # No CRYPTPROTECT_LOCAL_MACHINE. Only the installing Windows user can decrypt.
    import ctypes as c
    from ctypes import wintypes as w

    class Blob(c.Structure):
        _fields_ = [("size", w.DWORD), ("data", c.POINTER(c.c_ubyte))]

    crypt = c.WinDLL("crypt32", use_last_error=True)
    free = c.WinDLL("kernel32", use_last_error=True).LocalFree
    free.argtypes = [c.c_void_p]
    free.restype = c.c_void_p
    fn = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    fn.argtypes = [c.POINTER(Blob), w.LPCWSTR if protect else c.POINTER(w.LPWSTR),
                   c.POINTER(Blob), c.c_void_p, c.c_void_p, w.DWORD, c.POINTER(Blob)]
    fn.restype = w.BOOL
    raw = (c.c_ubyte * len(data)).from_buffer_copy(data)
    source = Blob(len(data), raw)
    result = Blob()
    # CRYPTPROTECT_UI_FORBIDDEN allows a headless native messaging process.
    if not fn(c.byref(source), None, None, None, None, 1, c.byref(result)):
        raise c.WinError(c.get_last_error())
    try:
        return c.string_at(result.data, result.size)
    finally:
        free(result.data)


class TokenStore:
    def __init__(self, path: str | Path | None = None):
        self.path = Path(path) if path is not None else data_path("ipc.token")

    def load(self) -> str:
        if self.path.is_symlink():
            raise PermissionError("Invalid token file")
        with self.path.open("rb") as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_size > 16384:
                raise ValueError("Invalid token file")
            if sys.platform != "win32":
                if info.st_uid != os.getuid():
                    raise PermissionError("Invalid token owner")
                if stat.S_IMODE(info.st_mode) != 0o600:
                    os.fchmod(stream.fileno(), 0o600)
            data = stream.read()
        if sys.platform == "win32":
            data = _dpapi(data, protect=False)
        if not re.fullmatch(rb"[0-9a-f]{64}", data):
            raise ValueError("Invalid IPC secret")
        return data.decode("ascii")

    def load_or_create(self) -> str:
        try:
            return self.load()
        except FileNotFoundError:
            pass
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        data = secrets.token_hex(32).encode("ascii")
        if sys.platform == "win32":
            data = _dpapi(data, protect=True)
        # Publish a fully written secret without replacing another installer's key.
        fd, tmp = tempfile.mkstemp(dir=self.path.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            try:
                if sys.platform == "win32":
                    os.rename(tmp, self.path)  # Windows rename refuses existing targets.
                else:
                    os.link(tmp, self.path)
            except FileExistsError:
                pass
        finally:
            Path(tmp).unlink(missing_ok=True)
        return self.load()


def authentication(token: str):
    expected = b"Bearer " + token.encode("ascii")

    @web.middleware
    async def check(request: web.Request, handler):
        transport = request.transport
        local = transport.get_extra_info("sockname") if transport else None
        hosts = request.headers.getall("Host", [])
        if not local or local[0] != "127.0.0.1" or len(hosts) != 1 or hosts[0] not in (
            f"127.0.0.1:{local[1]}", f"localhost:{local[1]}"
        ):
            return web.json_response({"error": "Invalid host"}, status=403)
        # Native clients omit Origin. No cross-origin browser API or wildcard CORS.
        if request.headers.getall("Origin", []) not in ([], ["http://" + hosts[0]]):
            return web.json_response({"error": "Forbidden origin"}, status=403)
        if (request.method, request.path) != ("GET", "/v1/health"):
            values = request.headers.getall("Authorization", [])
            if len(values) != 1 or not hmac.compare_digest(values[0].encode("utf-8", "surrogateescape"), expected):
                return web.json_response({"error": "Authentication required"}, status=401,
                                         headers={"WWW-Authenticate": "Bearer"})
        return await handler(request)

    return check
