"""HLS data models, playlist parsing and variant selection."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable
from urllib.parse import urljoin

ProgressCallback = Callable[[dict[str, Any]], Awaitable[None] | None]


# ----------------------------- Data Models ------------------------------------

@dataclass(slots=True)
class HLSKey:
    method: str
    uri: str
    iv: bytes | None = None


@dataclass(slots=True)
class HLSSegment:
    seq: int
    uri: str
    duration: float
    key: HLSKey | None = None


@dataclass(slots=True)
class HLSVariant:
    uri: str
    bandwidth: int
    resolution: str | None = None
    codecs: str | None = None


@dataclass(slots=True)
class MediaPlaylist:
    target_duration: float
    media_sequence: int
    endlist: bool
    segments: list[HLSSegment]


@dataclass(slots=True)
class HLSWorkerConfig:
    master_or_media_url: str
    output_path: str
    user_agent: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/122.0.0.0 Safari/537.36"
    )
    referer: str | None = None
    origin: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    cookies: dict[str, str] = field(default_factory=dict)
    authorization: str | None = None

    # Variant selection
    variant: str = "best"  # best | worst | index:<n> | bandwidth:<bps>

    # Polling and live behavior
    playlist_refresh_factor: float = 0.6
    min_refresh_seconds: float = 1.0
    max_refresh_seconds: float = 8.0
    live_inactivity_timeout_seconds: float = 45.0

    # Segment worker behavior
    max_concurrent_segments: int = 8
    queue_maxsize: int = 300
    request_timeout_seconds: float = 20.0
    max_retries: int = 5
    retry_base_delay_seconds: float = 0.8
    retry_max_delay_seconds: float = 8.0

    # Output behavior
    merge_mode: str = "auto"  # auto | ts_concat | ffmpeg_mp4
    ffmpeg_path: str = "ffmpeg"
    keep_temp_files: bool = False

    # Optional runtime progress hook.
    progress_callback: ProgressCallback | None = None


@dataclass(slots=True)
class HLSDownloadResult:
    success: bool
    output_path: str
    selected_variant_url: str
    total_segments: int
    downloaded_segments: int
    elapsed_seconds: float
    reason: str


# ----------------------------- Parsing Helpers --------------------------------

ATTR_RE = re.compile(r"([A-Z0-9-]+)=((?:\"[^\"]*\")|[^,]*)")


def _parse_attribute_list(raw: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for key, value in ATTR_RE.findall(raw):
        value = value.strip()
        if len(value) >= 2 and value[0] == '"' and value[-1] == '"':
            value = value[1:-1]
        attrs[key] = value
    return attrs


def _parse_hex_iv(value: str) -> bytes:
    v = value.strip()
    if v.startswith("0x") or v.startswith("0X"):
        v = v[2:]
    if len(v) % 2 == 1:
        v = "0" + v
    return bytes.fromhex(v)


def _iv_from_media_sequence(seq: int) -> bytes:
    return int(seq).to_bytes(16, byteorder="big", signed=False)


def _is_master_playlist(text: str) -> bool:
    return "#EXT-X-STREAM-INF" in text


def parse_master_playlist(text: str, base_url: str) -> list[HLSVariant]:
    variants: list[HLSVariant] = []
    lines = [line.strip() for line in text.splitlines() if line.strip()]

    i = 0
    while i < len(lines):
        line = lines[i]
        if line.startswith("#EXT-X-STREAM-INF:"):
            attrs = _parse_attribute_list(line.split(":", 1)[1])
            bandwidth = int(attrs.get("BANDWIDTH", "0") or "0")
            resolution = attrs.get("RESOLUTION")
            codecs = attrs.get("CODECS")

            i += 1
            while i < len(lines) and lines[i].startswith("#"):
                i += 1
            if i < len(lines):
                uri = urljoin(base_url, lines[i])
                variants.append(
                    HLSVariant(
                        uri=uri,
                        bandwidth=bandwidth,
                        resolution=resolution,
                        codecs=codecs,
                    )
                )
        i += 1

    return variants


def parse_media_playlist(text: str, base_url: str) -> MediaPlaylist:
    target_duration = 4.0
    media_sequence = 0
    endlist = False

    current_key: HLSKey | None = None
    current_duration = 0.0
    segments: list[HLSSegment] = []

    lines = [line.strip() for line in text.splitlines() if line.strip()]

    for line in lines:
        if line.startswith("#EXT-X-TARGETDURATION:"):
            target_duration = float(line.split(":", 1)[1].strip())
            continue

        if line.startswith("#EXT-X-MEDIA-SEQUENCE:"):
            media_sequence = int(line.split(":", 1)[1].strip())
            continue

        if line.startswith("#EXT-X-KEY:"):
            attrs = _parse_attribute_list(line.split(":", 1)[1])
            method = attrs.get("METHOD", "NONE")
            if method == "NONE":
                current_key = None
                continue

            key_uri = attrs.get("URI", "")
            iv_raw = attrs.get("IV")
            iv = _parse_hex_iv(iv_raw) if iv_raw else None

            if key_uri:
                current_key = HLSKey(
                    method=method,
                    uri=urljoin(base_url, key_uri),
                    iv=iv,
                )
            continue

        if line.startswith("#EXTINF:"):
            raw_dur = line.split(":", 1)[1].split(",", 1)[0]
            current_duration = float(raw_dur)
            continue

        if line.startswith("#EXT-X-ENDLIST"):
            endlist = True
            continue

        if line.startswith("#"):
            continue

        seq = media_sequence + len(segments)
        segments.append(
            HLSSegment(
                seq=seq,
                uri=urljoin(base_url, line),
                duration=current_duration,
                key=current_key,
            )
        )

    return MediaPlaylist(
        target_duration=target_duration,
        media_sequence=media_sequence,
        endlist=endlist,
        segments=segments,
    )


def select_variant(variants: list[HLSVariant], variant_rule: str) -> HLSVariant:
    if not variants:
        raise ValueError("No variants found in master playlist")

    rule = (variant_rule or "best").strip().lower()

    if rule == "best":
        return max(variants, key=lambda v: v.bandwidth)
    if rule == "worst":
        return min(variants, key=lambda v: v.bandwidth)

    if rule.startswith("index:"):
        idx = int(rule.split(":", 1)[1])
        if idx < 0 or idx >= len(variants):
            raise ValueError(f"Variant index out of range: {idx}")
        return variants[idx]

    if rule.startswith("bandwidth:"):
        target = int(rule.split(":", 1)[1])
        return min(variants, key=lambda v: abs(v.bandwidth - target))

    raise ValueError(f"Unknown variant selection rule: {variant_rule}")
