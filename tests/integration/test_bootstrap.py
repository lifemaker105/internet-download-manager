import asyncio
import hashlib
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

import aiohttp
import pytest

from core.settings import Settings
from desktop.api import runtime
from desktop.config import RuntimeOptions
from ipc.auth import TokenStore
from testserver.app import serve
from testserver.scenarios import Scenario

ROOT = Path(__file__).resolve().parents[2]


def client(base, token_path):
    token = TokenStore(token_path).load()
    return aiohttp.ClientSession(base, headers={"Authorization": f"Bearer {token}"})


async def transfer(base, token, url, case, folder):
    assert base.startswith("http://127.0.0.1:")
    async with client(base, token) as session:
        async with session.get("/v1/health") as response:
            assert await response.json() == {"ok": True}
        async with session.get("/v1/downloads") as response:
            assert await response.json() == {"downloads": []}
        async with session.post("/v1/downloads", json={"url": url}) as response:
            assert response.status == 201
            key = (await response.json())["id"]
        async with asyncio.timeout(4):
            while True:
                async with session.get("/v1/downloads") as response:
                    job, = (await response.json())["downloads"]
                assert job["id"] == key and job["status"] != "failed"
                if job["status"] == "completed":
                    break
                await asyncio.sleep(0.01)
        assert job["sha256"] == hashlib.sha256(case.data).hexdigest()
        assert (folder / "file").read_bytes() == case.data


async def test_headless_cli_auth_transfer_shutdown(tmp_path):
    database, token = tmp_path / "spoolix.db", tmp_path / "token"
    # Reject even an accidental Qt import. On Windows deliver the same shutdown
    # callback from stdin since terminate() bypasses Python signal handlers.
    script = """
import sys
sys.modules['PyQt6'] = None
import main
if sys.platform == 'win32':
    import threading
    from contextlib import contextmanager
    @contextmanager
    def signals(callback):
        threading.Thread(target=lambda: (input(), callback()), daemon=True).start()
        yield
    main.exit_signals = signals
sys.exit(main.main())
"""
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-c", script, "--headless", "--database", str(database),
        "--token-path", str(token), "--download-dir", str(tmp_path), "--port", "0",
        cwd=ROOT, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)
    case = Scenario()
    try:
        line = await asyncio.wait_for(proc.stdout.readline(), 6)
        base = line.decode().strip().removeprefix("Spoolix listening at ")
        async with serve(case) as url:
            await transfer(base, token, url, case, tmp_path)
        if sys.platform == "win32":
            proc.stdin.write(b"\n")
            await proc.stdin.drain()
        else:
            proc.terminate()
        assert await asyncio.wait_for(proc.wait(), 4) == 0
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    assert not Path(str(database) + "-wal").exists()
    with closing(sqlite3.connect(database)) as connection:
        assert connection.execute("SELECT status FROM downloads").fetchall() == [("completed",)]


async def test_persisted_limits_and_folder_apply_to_ipc_and_running_transfers(tmp_path):
    options = RuntimeOptions(tmp_path / "db", tmp_path, 0, tmp_path / "token")
    folder = tmp_path / "changed"
    settings = Settings(str(folder), max_active=2, per_host=1, speed_kib=1)
    async with runtime(options) as (manager, _):
        await manager.save_settings(settings)
    case = Scenario()
    async with runtime(options) as (manager, address), serve(case) as url:
        assert manager.settings == settings
        assert (manager.queue.max_active, manager.queue.per_host) == (2, 1)
        task = asyncio.create_task(transfer(address, options.token_path, url, case, folder))
        async with asyncio.timeout(3):
            while not case.transfers:
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.08)
            job, = await manager.list()
            assert job.status == "downloading" and not await manager.durable_bytes()
            await manager.save_settings(Settings(str(folder)))
            await task


async def test_manifest_setup(tmp_path):
    target = tmp_path / "native"
    args = ["--install-native-host", "a" * 32, "b" * 32, "--manifest-dir", str(target)]
    if os.name == "nt":
        args += ["--native-host-path", sys.executable]
    proc = await asyncio.create_subprocess_exec(sys.executable, "main.py", *args, cwd=ROOT)
    assert await asyncio.wait_for(proc.wait(), 6) == 0
    data = json.loads((target / "com.spoolix.native_host.json").read_text())
    assert data["allowed_origins"] == ["chrome-extension://" + c * 32 + "/" for c in "ab"]
    assert os.access(data["path"], os.X_OK)
    if os.name != "nt":
        host = await asyncio.create_subprocess_exec(
            data["path"], cwd=tmp_path, stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE)
        stdout, _ = await asyncio.wait_for(host.communicate(b""), 6)
        assert host.returncode == 0 and stdout == b""


async def test_second_launch_fails_before_starting_recovery(tmp_path):
    options = RuntimeOptions(tmp_path / "first", tmp_path, 0, tmp_path / "token")
    async with runtime(options) as (_, address):
        port = int(address.rsplit(":", 1)[1])
        other = RuntimeOptions(tmp_path / "second", tmp_path, port, options.token_path)
        with pytest.raises(OSError):
            async with runtime(other):
                pytest.fail("Duplicate listener")
        assert not other.database.exists()
        async with client(address, options.token_path) as session:
            async with session.get("/v1/downloads") as response:
                assert response.status == 200
