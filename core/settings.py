"""Preferences shared by the queue, direct transfers and incoming browser jobs."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class Settings:
    download_dir: str = ""  # Use the application's default until configured.
    max_active: int = 3
    per_host: int = 2
    speed_kib: int = 0

    def __post_init__(self):
        if self.download_dir and not Path(self.download_dir).is_absolute():
            raise ValueError("Choose an absolute download folder")
        if any(type(n) is not int or n < 1 for n in (self.max_active, self.per_host)):
            raise ValueError("Download limits must be positive integers")
        if type(self.speed_kib) is not int or self.speed_kib < 0:
            raise ValueError("Speed must be zero or a positive integer")


class SpeedLimit:
    """Pace all HTTP readers together. A cancelled reader leaves no outstanding debt."""

    def __init__(self):
        self._rate = 0
        self._turn = asyncio.Lock()
        self._changed = asyncio.Event()

    def configure(self, kib: int) -> None:
        if kib * 1024 != self._rate:
            self._rate = kib * 1024
            self._changed.set()

    async def wait(self, count: int) -> None:
        if not self._rate:
            return
        async with self._turn:
            loop = asyncio.get_running_loop()
            remaining = float(count)
            while self._rate and remaining > 0:
                self._changed.clear()
                start, rate = loop.time(), self._rate
                try:
                    async with asyncio.timeout(remaining / rate):
                        await self._changed.wait()
                except TimeoutError:
                    return
                remaining -= (loop.time() - start) * rate
