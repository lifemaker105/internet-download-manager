import asyncio
import hashlib
import io
import json
import sys
from urllib.parse import urlsplit

import aiohttp
import pytest

from core.manager import CoreManager
from ipc.app import serve
from ipc.auth import TokenStore
from ipc.native_host import write_message
from testserver.app import serve as origin
from testserver.scenarios import BLOCK, Scenario
from utils import credentials


@pytest.fixture
async def server(tmp_path, monkeypatch):
    monkeypatch.setattr(credentials, "_store", None)
    monkeypatch.setattr(credentials, "HAS_KEYRING", False)
    monkeypatch.setattr(credentials.CredentialStore, "CREDENTIALS_DIR", tmp_path / "keys")
    monkeypatch.setattr(credentials.CredentialStore, "KEY_FILE", tmp_path / "keys/local.key")
    secret = tmp_path / "token"
    manager = CoreManager(tmp_path / "jobs.db")
    async with serve(manager, tmp_path / "out", port=0, token_path=secret) as base:
        assert urlsplit(base).hostname == "127.0.0.1"
        token = TokenStore(secret).load()
        async with aiohttp.ClientSession(base, headers={"Authorization": "Bearer " + token},
                                         timeout=aiohttp.ClientTimeout(total=6)) as client:
            yield client, base, secret


async def test_auth_host_origin_and_minimal_public_health(server):
    _, base, path = server
    key = TokenStore(path).load()
    port = urlsplit(base).port
    async with aiohttp.ClientSession(base) as client:
        health = await client.get("/v1/health")
        assert await health.json() == {"ok": True}
        for method, route in [("GET", "/v1/downloads"), ("POST", "/v1/downloads"),
                              ("POST", "/v1/downloads/job/commands"), ("GET", "/v1/events")]:
            for headers in [{}, {"Authorization": "Bearer wrong"},
                            [("Authorization", "Bearer " + key), ("Authorization", "Bearer bad")]]:
                r = await client.request(method, route, headers=headers)
                assert r.status == 401 and "error" in await r.json()
                assert key not in await r.text()
        client.headers["Authorization"] = "Bearer " + key
        for headers in [{"Host": f"localhost.evil:{port}"}, {"Host": "127.0.0.1"},
                        {"Host": f"127.0.0.1:{port + 1}"}, {"Origin": "null"},
                        {"Origin": "https://example.org"}, {"Origin": base + ".evil"},
                        [("Origin", base), ("Origin", "https://evil.test")]]:
            for route in ("/v1/health", "/v1/downloads"):
                r = await client.get(route, headers=headers)
                assert r.status == 403 and "error" in await r.json()
        assert (await client.get("/v1/downloads", headers={"Host": f"localhost:{port}"})).status == 200


async def test_invalid_bodies_and_commands(server, tmp_path):
    client, _, _ = server
    route = "/v1/downloads"
    for raw in [b"{", b"[]", b'{"url":"x","url":"y"}', b"\xff", b"null"]:
        response = await client.post(route, data=raw, headers={"Content-Type": "application/json"})
        assert response.status == 400 and "error" in await response.json()
    for bad in [
        {"url": "file:///etc/hosts"}, {"url": 1}, {"url": "http://host:99999"},
        {"filename": "../escape"}, {"filename": r"..\escape"}, {"filename": "NUL.txt"},
        {"filename": "x:ads"}, {"filename": "\ud800"}, {"path": "other"},
        {"priority": True}, {"priority": 2**70}, {"category": []},
        {"headers": {"Host": "evil.test"}}, {"headers": {"X": "a\r\nB: c"}},
        {"headers": {"cookie": "one"}, "cookies": "two"}, {"headers": []},
        {"cookies": 4}, {"referer": "javascript:alert(1)"},
    ]:
        response = await client.post(route, json={"url": "http://127.0.0.1/file", **bad})
        assert response.status in (400, 422) and "error" in await response.json()
    commands = route + "/missing/commands"
    for body in ({}, {"command": "delete"}, {"command": []}, {"command": "refresh_url"},
                 {"command": "pause", "extra": True}):
        response = await client.post(commands, json=body)
        assert response.status == 400 and "error" in await response.json()
    assert (await client.post(commands, json={"command": "start"})).status == 404
    assert (await client.get(route)).status == 200
    assert not (tmp_path / "out").exists()


async def until(stream, kind, status=None):
    async with asyncio.timeout(4):
        while line := await stream.content.readline():
            if not line.startswith(b"data: "):
                continue
            event = json.loads(line[6:])
            assert set(event) == {"seq", "type", "download_id", "at", "payload"}
            if event["type"] == kind and (not status or event["payload"]["status"] == status):
                return event
    pytest.fail("SSE closed early")


async def test_add_context_and_sse_completion(server, tmp_path):
    client, _, _ = server
    case = Scenario()
    async with origin(case) as url, client.get("/v1/events") as stream:
        assert stream.content_type == "text/event-stream"
        body = {"url": url, "filename": "sample.bin", "priority": 5, "category": "Test",
                "headers": {"X-Example": "phase4", "User-Agent": "Spoolix-test"},
                "cookies": "session=offline", "referer": url + "?page"}
        response = await client.post("/v1/downloads", json=body)
        assert response.status == 201
        key = (await response.json())["id"]
        progress = await until(stream, "progress")
        done = await until(stream, "completed")
        assert done["download_id"] == key and progress["seq"] < done["seq"]
        digest = hashlib.sha256(case.data).hexdigest()
        assert done["payload"]["sha256"] == digest
        assert hashlib.sha256((tmp_path / "out/sample.bin").read_bytes()).hexdigest() == digest
        for transfer in case.transfers:
            assert transfer.headers["Cookie"] == body["cookies"]
            assert transfer.headers["Referer"] == body["referer"]
            assert transfer.headers["X-Example"] == "phase4"
            assert transfer.headers["User-Agent"] == "Spoolix-test"
        response = await client.get("/v1/downloads")
        assert "session=offline" not in await response.text()
        job, = (await response.json())["downloads"]
        assert (job["status"], job["priority"], job["category"]) == ("completed", 5, "Test")


@pytest.mark.parametrize("cancel", [True, False])
async def test_commands_while_transfer_blocked(server, cancel, tmp_path):
    client, _, _ = server
    case = Scenario(hold_after=BLOCK)
    async with origin(case) as url, client.get("/v1/events") as stream:
        key = (await (await client.post("/v1/downloads", json={"url": url})).json())["id"]
        route = f"/v1/downloads/{key}/commands"
        await asyncio.wait_for(case.held.wait(), 3)
        action, target = ("cancel", "cancelled") if cancel else ("pause", "paused")
        assert (await client.post(route, json={"command": action})).status == 200
        await until(stream, "state_changed", target)
        assert not (tmp_path / "out/file").exists()
        assert (await client.post(route, json={"command": action})).status == 422
        case.release.set()
        if not cancel:
            assert (await client.post(route, json={"command": "resume"})).status == 200
            await until(stream, "completed")
            assert (tmp_path / "out/file").read_bytes() == case.data


async def test_native_process_framing_and_forwarding(server, tmp_path):
    client, base, path = server
    code = ("import sys; from ipc.native_host import run; "
            "run(sys.stdin.buffer, sys.stdout.buffer, port=int(sys.argv[1]), token_path=sys.argv[2])")
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", code, str(urlsplit(base).port), str(path),
        stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE)

    async def send(message):
        packet = io.BytesIO()
        write_message(packet, message)
        process.stdin.write(packet.getvalue())
        size = int.from_bytes(await process.stdout.readexactly(4), "little")
        return json.loads(await process.stdout.readexactly(size))

    try:
        case = Scenario(hold_after=BLOCK)
        async with asyncio.timeout(6), origin(case) as url, client.get("/v1/events") as stream:
            assert await send({"action": "health"}) == {"ok": True, "data": {"ok": True}}
            assert not (await send({"action": "unknown\n雪"}))["ok"]
            body = {"url": url, "filename": "雪.bin", "cookies": {"lang": "en"}}
            key = (await send({"action": "add_download", "payload": body}))["data"]["id"]
            await case.held.wait()
            assert (await send({"action": "command", "payload": {"id": key, "command": "pause"}}))["ok"]
            listed = await send({"action": "list_downloads"})
            job, = listed["data"]["downloads"]
            assert (job["filename"], job["status"]) == ("雪.bin", "paused")
            assert TokenStore(path).load() not in str(listed)
            case.release.set()
            assert (await send({"action": "command", "payload": {"id": key, "command": "resume"}}))["ok"]
            await until(stream, "completed")
            assert (tmp_path / "out/雪.bin").read_bytes() == case.data
    finally:
        process.stdin.close()
        await asyncio.wait_for(process.wait(), 3)
    assert process.returncode == 0


async def test_refresh_url_requeues_expired_download(server, tmp_path):
    client, _, _ = server
    case = Scenario(failures=[403])
    async with origin(case) as url, client.get("/v1/events") as stream:
        response = await client.post("/v1/downloads", json={"url": url + "?expired"})
        key = (await response.json())["id"]
        assert (await until(stream, "error"))["payload"]["code"] == "url_expired"
        response = await client.post(f"/v1/downloads/{key}/commands", json={
            "command": "refresh_url", "new_url": url + "?renewed", "headers": {"X-New": "ok"}})
        assert response.status == 200
        await until(stream, "completed")
        assert case.transfers[-1].headers["X-New"] == "ok"
        assert (tmp_path / "out/file").read_bytes() == case.data
