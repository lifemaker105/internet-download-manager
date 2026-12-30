"""Connect the engine's exact probe, fsync snapshots and backoff callbacks to core."""
from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from pathlib import Path

from engine import (
    DownloadError, DownloadRequest, EngineEvent, HttpEngine,
    RemoteIdentity, SegmentSnapshot, UrlExpiredError,
)

from .host_policy import HostPolicyStore
from .models import AdapterCapabilities, DownloadRecord
from .repository import Repository


class _Transfer(HttpEngine):
    """Capture the identity from the actual transfer, avoiding a second HEAD race."""
    identity: RemoteIdentity

    async def probe(self, request, session=None) -> RemoteIdentity:
        self.identity = await super().probe(request, session)
        return self.identity


class HttpAdapter:
    capabilities = AdapterCapabilities(pause=True, resume=True, probe=True, segmented=True)

    def __init__(self, repo: Repository, hosts: HostPolicyStore, emit: Callable,
                 throttle: Callable | None = None):
        self.throttle = throttle
        self.repo = repo
        self.hosts = hosts
        self.emit = emit

    async def probe(self, url: str, headers: dict[str, str] | None = None) -> RemoteIdentity:
        return await HttpEngine().probe(DownloadRequest("probe", url, "", "", headers or {}))

    async def download(self, job: DownloadRecord, headers: dict[str, str]) -> int:
        restarting = False
        while True:
            try:
                return await self._attempt(job, headers)
            except DownloadError as exc:
                if exc.code not in {"remote_changed", "missing_part", "part_size_mismatch"}:
                    raise
                # Invalidate the DB first. A crash before unlink can only replay from zero.
                await self.repo.checkpoint(job.id, [], None)
                await asyncio.to_thread(Path(job.part_path).unlink, missing_ok=True)
                if restarting:
                    raise
                restarting = True
                self.emit("error", job.id, code=exc.code, restarting=True)

    async def _attempt(self, job: DownloadRecord, headers: dict[str, str]) -> int:
        engine = _Transfer(throttle=self.throttle)
        snapshots = [s.snapshot() for s in await self.repo.segments(job.id)]
        request = DownloadRequest(
            job.id, job.url, job.part_path, job.staged_path, headers=headers,
            max_connections=job.max_connections, overwrite=True, resume=bool(snapshots),
            expected_size=job.size if snapshots else None, etag=job.etag if snapshots else None,
            last_modified=job.last_modified if snapshots else None,
        )
        started = time.monotonic()
        baseline = sum(s.durable_end - s.start for s in snapshots)

        async def checkpoint(parts: list[SegmentSnapshot]) -> None:
            nonlocal baseline
            await self.repo.checkpoint(job.id, parts, engine.identity)
            if not parts:
                baseline = 0
                return
            durable = sum(s.durable_end - s.start for s in parts)
            speed = max(0, durable - baseline) / max(0.001, time.monotonic() - started)
            self.emit("progress", job.id, durable_bytes=durable, total_bytes=engine.identity.size,
                      speed_bps=speed, segments=len(parts))

        def report(event: EngineEvent) -> None:
            if event.type == "host_limited":
                self.emit("host_limited", job.id, **event.payload)

        try:
            result = await engine.download(
                request, segments=snapshots or None, checkpoint=checkpoint, emit=report,
                limiter=self.hosts.limiter(job.host), save_host_policy=self.hosts.save)
        except DownloadError as exc:
            # The engine specializes expiry on resume. Also support an already-expired link.
            if exc.code in {"http_error", "range_unsupported"}:
                for status in (403, 410):
                    if str(exc).endswith(f" {status}"):
                        raise UrlExpiredError(status) from exc
            raise
        if result.identity.size is None:  # Plain streams only sync at EOF.
            speed = result.size / max(0.001, time.monotonic() - started)
            self.emit("progress", job.id, durable_bytes=result.size, total_bytes=result.size,
                      speed_bps=speed, segments=0)
        return result.size
