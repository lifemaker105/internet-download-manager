"""Per-server fault controls. Offsets are half-open, like engine segments."""
from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass, field

# Non-repeating bytes make misplaced chunks visible even at aligned offsets.
BLOCK = 64 * 1024
PAYLOAD = hashlib.shake_256(b"prism-phase-2").digest(32 * BLOCK + 37)


@dataclass(frozen=True)
class Transfer:
    start: int
    stop: int
    status: int
    headers: dict[str, str]
    at: float
    concurrent: int


@dataclass
class Scenario:
    data: bytes = PAYLOAD
    etag: str | None = '"v1"'
    modified: str = "Mon, 01 Jan 2024 00:00:00 GMT"
    advertise_ranges: bool = True
    ignore_ranges: bool = False
    chunked: bool = False
    # Ordered one-shot responses to ranged GETs, after a successful HEAD.
    failures: list[int] = field(default_factory=list)
    retry_after: str = "1"
    # Throttle the first range at a precise byte boundary until released.
    hold_after: int | None = None
    drop_after: int | None = None
    held: asyncio.Event = field(default_factory=asyncio.Event)
    release: asyncio.Event = field(default_factory=asyncio.Event)
    transfers: list[Transfer] = field(default_factory=list)
    active: int = 0

    @property
    def headers(self) -> dict[str, str]:
        headers = {"Last-Modified": self.modified}
        if self.etag is not None:
            headers["ETag"] = self.etag
        if self.advertise_ranges:
            headers["Accept-Ranges"] = "bytes"
        return headers
