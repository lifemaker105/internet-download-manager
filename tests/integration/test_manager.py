import asyncio
import hashlib
import sqlite3
import time
from contextlib import asynccontextmanager, closing
from pathlib import Path

import pytest

from core.manager import CoreManager
from core.models import DownloadSpec
from engine import host_key
from testserver.app import serve
from testserver.scenarios import BLOCK, Scenario
from utils import credentials


class Events:
    def __init__(self, manager):
        self.stream = manager.subscribe()
        self.seen = []

    async def until(self, kind, **payload):
        async with asyncio.timeout(3):
            async for event in self.stream:
                self.seen.append(event)
                if event.type == kind and payload.items() <= event.payload.items():
                    return event
                if event.type == "error" and not event.payload.get("restarting"):
                    pytest.fail(str(event))
        pytest.fail("Event stream ended before " + kind)


@asynccontextmanager
async def running(tmp_path, **kwargs):
    manager = CoreManager(tmp_path / "jobs.db", **kwargs)
    try:
        events = Events(manager)
        await manager.start()
        yield manager, events
    finally:
        await manager.stop()


async def paused(manager, events, tmp_path, url):
    key = await manager.add(DownloadSpec(url, tmp_path / "output", max_connections=1))
    await manager.command(key, "start")
    progress = await events.until("progress")
    await manager.command(key, "pause")
    assert (await manager.get(key)).status == "paused"
    segment, = await manager.repository.segments(key)
    assert 0 < segment.durable_end == progress.payload["durable_bytes"] < 16 * BLOCK
    assert set(progress.payload) == {"durable_bytes", "total_bytes", "speed_bps", "segments"}
    assert (tmp_path / "output.part").is_file()
    assert not (tmp_path / "output").exists()
    return key, segment.durable_end


async def completed(manager, events, key, case):
    event = await events.until("completed")
    record = await manager.get(key)
    assert record.status == "completed" and record.error is None
    digest = hashlib.sha256(case.data).hexdigest()
    assert event.download_id == key
    assert hashlib.sha256(Path(record.path).read_bytes()).hexdigest() == record.sha256 == digest
    assert not Path(record.part_path).exists()
    assert not list(Path(record.path).parent.glob("*.ready"))
    return record


async def test_lifecycle_and_ordered_broadcasts(tmp_path):
    case = Scenario(hold_after=16 * BLOCK)
    async with serve(case) as url, running(tmp_path) as (manager, events):
        other = Events(manager)
        key, offset = await paused(manager, events, tmp_path, url)
        case.release.set()
        await manager.command(key, "resume")
        await completed(manager, events, key, case)
        await other.until("completed")
        assert events.seen == other.seen
        assert [e.seq for e in events.seen] == list(range(1, len(events.seen) + 1))
        assert [e.payload["status"] for e in events.seen if e.type == "state_changed"] == [
            "queued", "downloading", "paused", "queued", "downloading", "verifying", "completed"]
        assert [t.start for t in case.transfers] == [0, offset]
        assert case.transfers[1].headers["If-Range"] == case.etag


async def test_startup_replays_from_only_the_last_durable_checkpoint(tmp_path):
    case = Scenario(hold_after=16 * BLOCK)
    async with serve(case) as url:
        async with running(tmp_path) as (manager, events):
            key = await manager.add(DownloadSpec(url, tmp_path / "output", max_connections=1))
            progress = await events.until("progress")
            offset = progress.payload["durable_bytes"]
        with closing(sqlite3.connect(tmp_path / "jobs.db")) as db:
            assert db.execute("SELECT status FROM downloads").fetchone() == ("downloading",)
        with (tmp_path / "output.part").open("r+b") as stream:
            stream.seek(offset)
            stream.write(b"stale" * 200)
        case.release.set()
        async with running(tmp_path) as (manager, events):
            await events.until("state_changed", previous="downloading", status="queued",
                               recovered=True)
            await completed(manager, events, key, case)
        assert [t.start for t in case.transfers] == [0, offset]


async def test_identity_change_discards_stale_part_and_map(tmp_path, monkeypatch):
    case = Scenario(hold_after=16 * BLOCK)
    async with serve(case) as url, running(tmp_path) as (manager, events):
        key, _ = await paused(manager, events, tmp_path, url)
        case.etag = '"changed"'
        case.data = case.data[::-1]
        case.release.set()
        resets = []
        save = manager.repository.checkpoint

        async def trace(job_id, snapshots, identity):
            await save(job_id, snapshots, identity)
            if not snapshots:
                resets.append(await manager.repository.segments(job_id))

        monkeypatch.setattr(manager.repository, "checkpoint", trace)
        await manager.command(key, "resume")
        await events.until("error", code="remote_changed", restarting=True)
        result = await completed(manager, events, key, case)
        assert resets == [[]]
        assert result.etag == case.etag
        assert [t.start for t in case.transfers] == [0, 0]
        assert case.transfers[1].headers["If-Range"] == case.etag


async def test_refresh_expired_url_preserves_checkpoint_and_updates_headers(tmp_path, monkeypatch):
    for attr, name in [("CREDENTIALS_DIR", "keys"), ("KEY_FILE", "keys/local.key")]:
        monkeypatch.setattr(credentials.CredentialStore, attr, tmp_path / name)
    monkeypatch.setattr(credentials, "HAS_KEYRING", False)
    monkeypatch.setattr(credentials, "_store", None)
    case = Scenario(hold_after=16 * BLOCK)
    async with serve(case) as url, running(tmp_path) as (manager, events):
        key, offset = await paused(manager, events, tmp_path, url + "?old")
        case.release.set()
        case.failures.append(403)
        await manager.command(key, "resume")
        await events.until("error", code="url_expired")
        job = await manager.get(key)
        assert (job.status, job.error) == ("failed", "url_expired")
        await manager.refresh_url(key, url + "?new", {"X-Session": "local"})
        result = await completed(manager, events, key, case)
        assert result.url == result.final_url == url + "?new"
        assert case.transfers[-1].headers["X-Session"] == "local"
        assert [t.start for t in case.transfers] == [0, offset, offset]


@pytest.mark.parametrize("status", [429, 503])
async def test_backoff_persists_and_blocks_new_admissions_on_restart(tmp_path, status):
    case = Scenario(failures=[status])
    async with serve(case) as url:
        async with running(tmp_path, host_connections=4) as (manager, events):
            await manager.add(DownloadSpec(url, tmp_path / "output", max_connections=1))
            await events.until("host_limited", max_connections=2)
            policy, = await manager.repository.host_policies()
            assert policy.host == host_key(url) and policy.cooldown_until > time.time()
        async with running(tmp_path, host_connections=4) as (manager, events):
            assert manager.hosts.limiter(policy.host).snapshot() == policy
            await events.until("state_changed", recovered=True)
            assert (await manager.list())[0].status == "queued"
            assert len(case.transfers) == 1


async def test_queue_dispatch_limits_and_priority_with_two_origins(tmp_path):
    first = Scenario(hold_after=BLOCK)
    second = Scenario(hold_after=BLOCK)
    async with serve(first) as a, serve(second) as b, serve(Scenario()) as c:
        manager = CoreManager(tmp_path / "queue.db", max_active=2, per_host=1)
        try:
            events = Events(manager)
            for name, url, priority in [("low", a, 2), ("high", a, 3), ("other", b, 1),
                                        ("last", c, 0)]:
                await manager.add(DownloadSpec(url, tmp_path / name, priority, max_connections=1))
            await manager.start()
            async with asyncio.timeout(3):
                await asyncio.gather(first.held.wait(), second.held.wait())
            low, high, other, last = await manager.list()
            assert [j.status for j in [low, high, other, last]] == [
                "queued", "downloading", "downloading", "queued"]
            await manager.command(high.id, "cancel")
            await events.until("state_changed", status="cancelled")
            event = await events.until("state_changed", status="downloading")
            assert event.download_id == low.id
            first.release.set()
            second.release.set()
            for _ in range(3):
                await events.until("completed")
            assert (await manager.get(high.id)).status == "cancelled"
        finally:
            await manager.stop()


async def test_wrong_digest_never_publishes_and_retry_can_finish(tmp_path):
    case = Scenario(data=b"wrong")
    expected = hashlib.sha256(b"correct").hexdigest()
    async with serve(case) as url, running(tmp_path) as (manager, events):
        path = tmp_path / "target"
        key = await manager.add(DownloadSpec(url, path, expected_sha256=expected))
        await events.until("error", code="hash_mismatch")
        assert not path.exists()
        case.etag, case.data = '"fixed"', b"correct"
        await manager.command(key, "retry")
        await completed(manager, events, key, case)


@pytest.mark.parametrize("published", [False, True])
async def test_restart_around_atomic_rename_without_redownloading(tmp_path, published):
    case = Scenario(data=b"verified")
    async with serve(case) as url:
        manager = CoreManager(tmp_path / "jobs.db")
        try:
            key = await manager.add(DownloadSpec(url, tmp_path / "output"))
            await manager.repository.transition(key, "downloading")
            job = await manager.repository.transition(key, "verifying", size=len(case.data))
            await manager.repository.verified(key, hashlib.sha256(case.data).hexdigest())
            Path(job.path if published else job.staged_path).write_bytes(case.data)
        finally:
            await manager.stop()
        async with running(tmp_path) as (manager, events):
            await completed(manager, events, key, case)
        assert not case.transfers


async def test_deferred_unknown_length_stream_reports_durable_eof(tmp_path):
    case = Scenario(chunked=True)
    async with serve(case) as url, running(tmp_path) as (manager, events):
        not_before = time.time() + 0.1
        key = await manager.add(DownloadSpec(url, tmp_path / "stream", not_before=not_before))
        progress = await events.until("progress")
        assert progress.payload["durable_bytes"] == len(case.data)
        await completed(manager, events, key, case)
        assert case.transfers[0].at >= not_before
        assert not await manager.repository.segments(key)
