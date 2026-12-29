"""Public API for the standalone HTTP download engine."""

from .events import (
    CheckpointCallback,
    DownloadError,
    DownloadRequest,
    DownloadResult,
    EngineEvent,
    EventCallback,
    RangeUnsupportedError,
    RemoteChangedError,
    RemoteIdentity,
    SegmentSnapshot,
    UrlExpiredError,
)
from .http import HttpEngine
from .limits import HostLimiter, HostPolicy, host_key
from .segments import SegmentPool, initial_segments

__all__ = [
    "CheckpointCallback", "DownloadError", "DownloadRequest", "DownloadResult",
    "EngineEvent", "EventCallback", "HostLimiter", "HostPolicy", "HttpEngine",
    "RangeUnsupportedError", "RemoteChangedError", "RemoteIdentity", "SegmentPool",
    "SegmentSnapshot", "UrlExpiredError", "host_key", "initial_segments",
]
