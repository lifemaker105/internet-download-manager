"""Core values shared by callers, the repository and protocol adapters."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from math import isfinite
from pathlib import Path
from typing import Literal, Protocol
from urllib.parse import urlsplit

from engine import SegmentSnapshot, host_key

from .state import Status

EventType = Literal["state_changed", "progress", "host_limited", "error", "completed"]
Mode = Literal["http", "ftp", "torrent", "media", "hls"]


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True, slots=True)
class DownloadSpec:
    url: str
    path: str | Path
    priority: int = 0  # Higher numbers run first, FIFO for ties.
    category: str = "Other"
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)
    max_connections: int = 4
    not_before: float = 0  # Unix seconds
    expected_sha256: str | None = None
    overwrite: bool = False
    protocol: Mode | None = None

    def mode(self) -> Mode:
        parsed = urlsplit(self.url)
        if not self.path or self.max_connections < 1:
            raise ValueError("Destination and positive connection count required")
        if not isinstance(self.priority, int) or not isfinite(self.not_before):
            raise ValueError("Expected integer priority and finite not_before time")
        if self.expected_sha256 is not None:
            if len(self.expected_sha256) != 64 or len(bytes.fromhex(self.expected_sha256)) != 32:
                raise ValueError("Expected a hexadecimal SHA-256 digest")
        local_torrent = self.url.lower().endswith(".torrent") and (
            not parsed.scheme or Path(self.url).is_absolute()
        )
        if parsed.scheme == "magnet" or local_torrent:
            if self.protocol in (None, "torrent"):
                return "torrent"
        elif parsed.scheme == "ftp" and parsed.hostname and self.protocol in (None, "ftp"):
            return "ftp"
        elif parsed.scheme in ("http", "https") and self.protocol in (None, "http", "hls", "media"):
            host_key(self.url)
            return self.protocol or ("hls" if parsed.path.lower().endswith(".m3u8") else "http")
        raise ValueError("Unsupported URL or incompatible protocol")


@dataclass(frozen=True, slots=True)
class DownloadRecord:
    id: str
    url: str
    path: str
    part_path: str
    created_at: str
    updated_at: str
    status: Status = "queued"
    priority: int = 0
    category: str = "Other"
    size: int | None = None
    etag: str | None = None
    last_modified: str | None = None
    final_url: str | None = None
    error: str | None = None
    protocol: Mode = "http"
    max_connections: int = 4
    not_before: float = 0
    expected_sha256: str | None = None
    sha256: str | None = None
    overwrite: bool = False

    @property
    def staged_path(self) -> str:
        # HTTP's engine closes and renames its part before core verifies and publishes it.
        if self.protocol == "http":
            return str(Path(self.part_path).with_name(f".{self.id}.ready"))
        return self.part_path

    @property
    def host(self) -> str:
        if self.protocol == "torrent":
            return "torrent"
        if self.protocol == "ftp":
            return f"ftp://{urlsplit(self.url).hostname}"
        try:
            return host_key(self.url)
        except ValueError:
            # A malformed legacy URL must fail in its own worker, never stop dispatch.
            return "invalid"


@dataclass(frozen=True, slots=True)
class SegmentRecord:
    id: int
    download_id: str
    start: int
    end_exclusive: int
    durable_end: int
    lease_epoch: int

    def snapshot(self) -> SegmentSnapshot:
        return SegmentSnapshot(self.id, self.start, self.end_exclusive, self.durable_end)


@dataclass(frozen=True, slots=True)
class CoreEvent:
    seq: int
    type: EventType
    download_id: str
    at: str
    payload: Mapping[str, object]


@dataclass(frozen=True, slots=True)
class AdapterCapabilities:
    pause: bool = False
    resume: bool = False
    cancel: bool = True
    probe: bool = False
    segmented: bool = False
    multi_file: bool = False


class ProtocolAdapter(Protocol):
    capabilities: AdapterCapabilities

    async def download(self, job: DownloadRecord, headers: dict[str, str]) -> int:
        """Write to job.staged_path and return size. Multi-file jobs manage their own files."""
        ...
