"""Async, UI-independent download facade. One manager owns a database at a time."""
from __future__ import annotations

import asyncio
import hashlib
import os
import time
from collections.abc import AsyncIterator, Mapping
from functools import partial
from pathlib import Path
from weakref import WeakSet

from engine import DownloadError, host_key
from engine.writer import finalize

from .ftp_adapter import FTPAdapter
from .hls_adapter import HLSAdapter
from .host_policy import HostPolicyStore
from .http_adapter import HttpAdapter
from .media import MediaAdapter
from .models import (
    AdapterCapabilities, CoreEvent, DownloadRecord, DownloadSpec, EventType, Mode,
    ProtocolAdapter, timestamp,
)
from .queue import DownloadQueue
from .repository import Repository
from .scheduler import Scheduler
from .settings import Settings, SpeedLimit
from .state import Command, Status, command_target
from .torrent_adapter import TorrentAdapter


def _verify(path: str, size: int, expected: str | None) -> str:
    with open(path, "r+b") as stream:
        if os.fstat(stream.fileno()).st_size != size:
            raise DownloadError("size_mismatch", "Incomplete staged file")
        os.fsync(stream.fileno())
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if expected and digest != expected.lower():
        raise DownloadError("hash_mismatch", "SHA-256 verification failed")
    return digest


class CoreManager:
    def __init__(self, db_path: str | Path, *, max_active: int = 3, per_host: int = 2,
                 host_connections: int = 8, scheduler: Scheduler | None = None,
                 media: MediaAdapter | None = None):
        self.repository = Repository(db_path)
        self.hosts = HostPolicyStore(self.repository, host_connections)
        self.queue = DownloadQueue(max_active, per_host, scheduler)
        self.settings = Settings(max_active=max_active, per_host=per_host)
        self._speed = SpeedLimit()
        media = media or MediaAdapter()
        self.adapters: dict[Mode, ProtocolAdapter] = {
            "http": HttpAdapter(self.repository, self.hosts, self._emit, self._speed.wait),
            "ftp": FTPAdapter(), "hls": HLSAdapter(media),
            "torrent": TorrentAdapter(), "media": media,
        }
        self._seq = 0
        self._listeners: WeakSet[asyncio.Queue[CoreEvent | None]] = WeakSet()
        self._control = asyncio.Lock()
        self._lifecycle = asyncio.Lock()
        self._wake = asyncio.Event()
        self._dispatcher: asyncio.Task | None = None
        self._active: dict[str, tuple[str, asyncio.Task]] = {}

    def capabilities(self) -> dict[Mode, AdapterCapabilities]:
        return {mode: adapter.capabilities for mode, adapter in self.adapters.items()}

    def subscribe(self) -> AsyncIterator[CoreEvent]:
        inbox: asyncio.Queue[CoreEvent | None] = asyncio.Queue()
        self._listeners.add(inbox)

        async def events():
            try:
                while (event := await inbox.get()) is not None:
                    yield event
            finally:
                self._listeners.discard(inbox)

        return events()

    def _emit(self, kind: EventType, job_id: str, **payload: object) -> None:
        self._seq += 1
        event = CoreEvent(self._seq, kind, job_id, timestamp(), payload)
        for inbox in self._listeners:
            inbox.put_nowait(event)

    async def _change(self, job: DownloadRecord, status: Status, **fields) -> DownloadRecord:
        updated = await self.repository.transition(job.id, status, **fields)
        self._emit("state_changed", job.id, previous=job.status, status=status)
        return updated

    async def start(self) -> None:
        async with self._lifecycle, self._control:
            if self._dispatcher is not None:
                return
            await self.repository.open()
            self._apply_settings(await self.repository.load_settings(self.settings))
            await self.hosts.load()
            await self._recover_publications()
            for job in await self.repository.recover():
                self._emit("state_changed", job.id, previous=job.status, status="queued",
                           recovered=True)
            self._dispatcher = asyncio.create_task(self._dispatch(), name="core-queue")
            self._wake.set()

    async def _recover_publications(self) -> None:
        # A crash can land on either side of the atomic rename. Accept an existing
        # final file only if its bytes match the digest committed before publication.
        for job in await self.repository.list("verifying"):
            if job.size is None or not job.sha256:
                continue
            staged = Path(job.staged_path).is_file()
            path = job.staged_path if staged else job.path
            try:
                await asyncio.to_thread(_verify, path, job.size, job.sha256)
                if staged:
                    await finalize(path, job.path, overwrite=job.overwrite)
            except (OSError, DownloadError):
                continue  # recover() requeues it for a safe transfer.
            await self._complete(job)

    async def stop(self) -> None:
        async with self._lifecycle:
            async with self._control:
                dispatcher, self._dispatcher = self._dispatcher, None
                self._wake.set()
                tasks = []
                for job_id, (_, task) in list(self._active.items()):
                    # A verification/rename must finish. Interrupted downloads are
                    # deliberately left recoverable, unlike explicit user pauses.
                    if (await self.get(job_id)).status == "downloading":
                        task.cancel()
                    tasks.append(task)
            try:
                await asyncio.gather(*tasks, return_exceptions=True)
                if dispatcher:
                    await dispatcher
            finally:
                for inbox in self._listeners:
                    inbox.put_nowait(None)
                self._listeners.clear()
                await self.repository.close()

    async def add(self, spec: DownloadSpec) -> str:
        """Jobs may be submitted before start() to populate a priority queue."""
        async with self._control:
            await self.repository.open()
            job_id = await self.repository.add(spec)
            self._emit("state_changed", job_id, previous=None, status="queued")
            self._wake.set()
            return job_id

    async def get(self, job_id: str) -> DownloadRecord:
        return await self.repository.get(job_id)

    async def list(self) -> list[DownloadRecord]:
        return await self.repository.list()

    async def durable_bytes(self) -> dict[str, int]:
        return await self.repository.durable_bytes()

    def _apply_settings(self, settings: Settings) -> None:
        self.settings = settings
        self.queue.max_active = settings.max_active
        self.queue.per_host = settings.per_host
        self._speed.configure(settings.speed_kib)
        self._wake.set()

    async def save_settings(self, settings: Settings) -> None:
        async with self._control:
            await self.repository.save_settings(settings)
            self._apply_settings(settings)

    async def command(self, job_id: str, command: Command) -> None:
        async with self._control:
            job = await self.get(job_id)
            if command == "start" and job.status == "downloading":
                return
            target = command_target(job.status, command)
            if command in ("pause", "cancel", "resume"):
                if not getattr(self.adapters[job.protocol].capabilities, command):
                    raise ValueError(f"{job.protocol} does not support {command}")
            if command in ("pause", "cancel"):
                # Interrupt blocked sockets too. Join before releasing a slot or
                # granting a new writer ownership of the same part.
                task = self._active[job_id][1]
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            if target != job.status:
                await self._change(job, target)
            self._wake.set()

    async def refresh_url(self, job_id: str, new_url: str,
                          headers: Mapping[str, str] | None = None) -> None:
        async with self._control:
            job = await self.get(job_id)
            if host_key(new_url) != job.host and headers is None:
                headers = {}  # Never forward old credentials to a different origin.
            await self._change(job, "queued", new_url=new_url, headers=headers)
            self._wake.set()

    def _finished(self, job_id: str, task: asyncio.Task) -> None:
        self._active.pop(job_id)
        self._wake.set()

    async def _dispatch(self) -> None:
        while True:
            async with self._control:
                if self._dispatcher is None:
                    return
                self._wake.clear()
                queued = await self.repository.list("queued")
                active = {key: host for key, (host, _) in self._active.items()}
                jobs, wake = self.queue.select(
                    queued, active, time.time(), lambda host: self.hosts.limiter(host).snapshot())
                for job in jobs:
                    job = await self._change(job, "downloading")
                    task = asyncio.create_task(self._run(job), name=job.id)
                    self._active[job.id] = job.host, task
                    task.add_done_callback(partial(self._finished, job.id))
            delay = None if wake is None else max(0, wake - time.time())
            try:
                await asyncio.wait_for(self._wake.wait(), delay)
            except TimeoutError:
                pass

    async def _complete(self, job: DownloadRecord) -> None:
        result = await self._change(job, "completed")
        self._emit("completed", job.id, path=result.path, size=result.size, sha256=result.sha256)

    async def _run(self, job: DownloadRecord) -> None:
        try:
            adapter = self.adapters[job.protocol]
            await asyncio.to_thread(Path(job.path).parent.mkdir, parents=True, exist_ok=True)
            headers = await self.repository.headers(job.id)
            size = await adapter.download(job, headers)
            async with self._control:
                job = await self._change(job, "verifying", size=size)
            if not adapter.capabilities.multi_file:
                digest = await asyncio.to_thread(_verify, job.staged_path, size, job.expected_sha256)
                await self.repository.verified(job.id, digest)
                await finalize(job.staged_path, job.path, overwrite=job.overwrite)
            await self._complete(job)
        except Exception as exc:
            code = exc.code if isinstance(exc, DownloadError) else type(exc).__name__
            async with self._control:
                await self._change(job, "failed", error=code)
                self._emit("error", job.id, code=code)
