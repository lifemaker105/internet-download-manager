"""Qt owns presentation. A single asyncio thread owns all application services."""
from __future__ import annotations

import asyncio
import threading
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path

from PyQt6.QtCore import QObject, pyqtSignal

from core.inputs import http_url, unused_path
from core.models import DownloadSpec
from core.settings import Settings
from core.state import Command

from .api import runtime
from .config import RuntimeOptions


class DesktopBridge(QObject):
    snapshot = pyqtSignal(object, object)  # records and durable offsets
    changes = pyqtSignal(object, object)  # ordered events and affected records
    preferences = pyqtSignal(object)
    capabilities = pyqtSignal(object)
    ready = pyqtSignal(str)
    error = pyqtSignal(str)
    fatal = pyqtSignal(str)
    stopped = pyqtSignal()

    def __init__(self, options: RuntimeOptions):
        super().__init__()
        self.options = options
        self._thread = threading.Thread(target=self._run, name="spoolix-core")
        self._lock = threading.Lock()
        self._loop = None
        self._closing = False

    def start(self) -> None:
        self._thread.start()

    def shutdown(self) -> None:
        # Serialize the sentinel with submissions. Already accepted commands drain first.
        with self._lock:
            if self._loop and not self._closing:
                self._loop.call_soon_threadsafe(self._commands.put_nowait, None)
            self._closing = True

    def join(self, timeout=None) -> None:
        self._thread.join(timeout)

    def _submit(self, action, *args) -> Future:
        future = Future()
        with self._lock:
            if self._loop and not self._closing:
                self._loop.call_soon_threadsafe(self._commands.put_nowait, (future, action, args))
                return future
        future.set_exception(RuntimeError("Download service unavailable"))
        self.error.emit("Download service unavailable")
        return future

    def add(self, spec: DownloadSpec) -> Future:
        return self._submit("add", replace(spec, headers=dict(spec.headers)))

    def command(self, job_id: str, action: Command) -> Future:
        return self._submit("command", job_id, action)

    def refresh_url(self, job_id: str, url: str, headers=None) -> Future:
        return self._submit("refresh_url", job_id, url, None if headers is None else dict(headers))

    def save_settings(self, settings: Settings) -> Future:
        return self._submit("save_settings", settings)

    def _run(self):
        try:
            asyncio.run(self._serve())
        except Exception as exc:
            self.fatal.emit(str(exc))
        finally:
            with self._lock:
                self._loop = None
            self.stopped.emit()

    async def _serve(self):
        async with runtime(self.options) as (manager, address):
            # Register before reading history. Even an IPC add during the snapshot is seen.
            stream = manager.subscribe()
            self.snapshot.emit(await manager.list(), await manager.durable_bytes())
            settings = manager.settings
            if not settings.download_dir:
                settings = replace(settings, download_dir=str(self.options.download_dir.resolve()))
            self.preferences.emit(settings)
            self.capabilities.emit(manager.capabilities())
            self._commands = asyncio.Queue()
            with self._lock:
                if self._closing:
                    return
                self._loop = asyncio.get_running_loop()
            self.ready.emit(address)
            async with asyncio.TaskGroup() as group:
                feed = group.create_task(self._forward(manager, stream))
                try:
                    while (item := await self._commands.get()) is not None:
                        await self._dispatch(manager, *item)
                finally:
                    feed.cancel()

    async def _dispatch(self, manager, future, action, args):
        if not future.set_running_or_notify_cancel():
            return
        try:
            if action == "add":
                await asyncio.to_thread(unused_path, Path(args[0].path))
                result = await manager.add(*args)
            elif action == "save_settings":
                result = await manager.save_settings(*args)
                self.preferences.emit(manager.settings)
            elif action == "refresh_url":
                http_url(args[1])
                result = await manager.refresh_url(*args)
            else:
                result = await manager.command(*args)
            future.set_result(result)
        except Exception as exc:
            future.set_exception(exc)
            self.error.emit(str(exc))

    async def _forward(self, manager, stream):
        pending = []
        dirty = asyncio.Event()

        async def collect():
            async for event in stream:
                pending.append(event)
                dirty.set()

        async with asyncio.TaskGroup() as group:
            group.create_task(collect())
            while True:
                await dirty.wait()
                await asyncio.sleep(1 / 15)
                events, pending = pending, []
                dirty.clear()
                # Progress already carries the necessary bytes. Resolve new rows,
                # changed URLs, errors and publication details only on transitions.
                keys = dict.fromkeys(e.download_id for e in events if e.type == "state_changed")
                records = [await manager.get(key) for key in keys]
                self.changes.emit(events, records)
