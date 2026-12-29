"""Shared Phase 2 assertions and in-memory checkpoint sink."""
import asyncio
import hashlib
from dataclasses import replace
from pathlib import Path

from engine import DownloadRequest, HttpEngine, SegmentSnapshot
from testserver.scenarios import Scenario


class Job:
    def __init__(self, root: Path, url: str, **options):
        self.part = root / "download.part"
        self.final = root / "download.bin"
        self.request = DownloadRequest("job", url, str(self.part), str(self.final),
                                       **options)
        self.engine = HttpEngine()
        self.checkpoints: list[list[SegmentSnapshot]] = []
        self.events = []

    async def save(self, snapshots):
        self.checkpoints.append(snapshots)

    async def run(self, *, checkpoint=None, **kwargs):
        async with asyncio.timeout(5):
            return await self.engine.download(
                self.request, checkpoint=checkpoint or self.save,
                emit=self.events.append, **kwargs,
            )

    async def pause_and_stop(self):
        """Stop an actual paused transfer at its first durable checkpoint."""
        identity = await self.engine.probe(self.request)
        paused = asyncio.Event()

        async def pause(snapshots):
            await self.save(snapshots)
            self.engine.pause(self.request.job_id)
            paused.set()

        async with asyncio.TaskGroup() as group:
            task = group.create_task(self.run(checkpoint=pause))
            await paused.wait()
            self.engine.cancel(self.request.job_id)
        assert task.cancelled()
        assert self.part.exists() and not self.final.exists()
        assert 0 < self.checkpoints[-1][0].durable_end < identity.size
        self.request = replace(self.request, resume=True, expected_size=identity.size,
                               etag=identity.etag, last_modified=identity.last_modified)

    def assert_complete(self, case: Scenario, result):
        assert Path(result.path) == self.final
        assert result.size == len(case.data)
        assert hashlib.sha256(self.final.read_bytes()).digest() == hashlib.sha256(case.data).digest()
        assert not self.part.exists()
        assert [e.type for e in self.events].count("completed") == 1

    def assert_unfinished(self):
        assert not self.final.exists()
        assert all(e.type != "completed" for e in self.events)
