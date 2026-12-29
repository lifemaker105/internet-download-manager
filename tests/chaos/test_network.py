import asyncio
import time

import pytest

from engine import HostLimiter, HostPolicy, host_key
from engine.writer import PositionedWriter
from tests.integration.support import Job
from testserver.app import serve
from testserver.scenarios import BLOCK, Scenario


async def test_throttled_worker_loses_only_unclaimed_suffix(tmp_path, monkeypatch):
    case = Scenario(hold_after=BLOCK)
    writes = []
    write = PositionedWriter.write

    async def trace(writer, offset, data):
        await write(writer, offset, data)
        writes.append((offset, offset + len(data)))
        # Let the first reader continue once two stolen ranges have made progress.
        if len(case.transfers) >= 4:
            case.release.set()

    monkeypatch.setattr(PositionedWriter, "write", trace)
    async with serve(case) as url:
        job = Job(tmp_path, url, max_connections=2)
        result = await job.run()
    assert case.held.is_set()
    final = job.checkpoints[-1]
    steals = len(final) - job.request.max_connections
    assert steals >= 2
    assert len(case.transfers) == len(final)
    # HTTP windows may cover a stolen suffix; actual positioned writes must not.
    cursor = 0
    for start, end in sorted(writes):
        assert start == cursor < end
        cursor = end
    assert cursor == len(case.data)
    assert all(s.durable_end == s.end_exclusive for s in final)
    job.assert_complete(case, result)


async def test_tcp_abort_recovers_from_committed_cursor(tmp_path):
    # Acknowledge the checkpoint before aborting the transport. This ensures
    # the client consumed a real prefix even on machines with large TCP buffers.
    case = Scenario(hold_after=14 * BLOCK, drop_after=14 * BLOCK)
    async with serve(case) as url:
        job = Job(tmp_path, url, max_connections=1)

        async def saved(snapshots):
            await job.save(snapshots)
            case.release.set()

        result = await job.run(checkpoint=saved)
    assert case.drop_after is None
    first, retry = case.transfers
    assert first.start == 0
    assert 0 < job.checkpoints[0][0].durable_end <= retry.start <= 14 * BLOCK
    assert retry.headers["If-Range"] == case.etag
    job.assert_complete(case, result)


@pytest.mark.parametrize("status,cooldown", [(429, 1), (503, 2)])
async def test_host_backoff_drains_waiters(tmp_path, status, cooldown):
    case = Scenario(failures=[status] * 4)
    policies = []
    saved_at = []

    def record(policy):
        policies.append(policy)
        saved_at.append(time.time())

    async with serve(case) as url:
        job = Job(tmp_path, url, max_connections=4)
        limiter = HostLimiter(HostPolicy(host_key(url), 4))
        result = await job.run(limiter=limiter, save_host_policy=record)
        # No leaked slots even when the limit drops below the initial active count.
        async with asyncio.timeout(0.5):
            await limiter.acquire()
            await limiter.release()
    limits = [e.payload["max_connections"] for e in job.events if e.type == "host_limited"]
    assert limits == [2, 1, 1, 1]
    assert [p.max_connections for p in policies[:4]] == limits
    assert all(p.host == host_key(url) for p in policies)
    rejected, retries = case.transfers[:4], case.transfers[4:]
    assert [t.status for t in rejected] == [status] * 4
    assert policies[3].cooldown_until >= rejected[-1].at + cooldown
    assert policies[3].cooldown_until <= saved_at[3] + cooldown
    assert retries[0].at >= policies[3].cooldown_until
    assert all(t.status == 206 for t in retries)
    # The limiter can reward the host after eight successful transfers.
    assert all(t.concurrent == 1 for t in retries[:8])
    job.assert_complete(case, result)
