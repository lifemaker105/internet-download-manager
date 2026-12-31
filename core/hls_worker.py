"""Download authorized HLS streams and assemble the ordered segments."""
from __future__ import annotations

import asyncio
import logging
import shlex
import time
from contextlib import suppress
from pathlib import Path

import aiofiles
import aiohttp

from engine.writer import finalize

from .hls_playlist import (
    HLSDownloadResult, HLSSegment, HLSWorkerConfig, _is_master_playlist, _iv_from_media_sequence,
    parse_master_playlist, parse_media_playlist, select_variant,
)
from .hls_transport import HLSTransport

log = logging.getLogger(__name__)


class HLSDownloadWorker(HLSTransport):
    def __init__(self, config: HLSWorkerConfig) -> None:
        super().__init__(config)

        self._segment_queue: asyncio.PriorityQueue[tuple[int, HLSSegment]] = asyncio.PriorityQueue(
            maxsize=max(10, self.config.queue_maxsize)
        )
        self._enqueued_sequences: set[int] = set()
        self._downloaded_sequences: set[int] = set()
        self._failed_sequences: set[int] = set()
        self._segment_attempts: dict[int, int] = {}

        self._segments_dir = Path(f"{self.config.output_path}.segments")
        self._partial_output = Path(f"{self.config.output_path}.part.ts")
        self._stop = asyncio.Event()
        self._endlist_seen = False
        self._last_new_segment_at = time.monotonic()
        self._selected_media_playlist_url = ""

        self._started_at = time.monotonic()
        self._bytes_downloaded = 0

    async def _resolve_media_playlist_url(self, entry_url: str) -> str:
        text = await self._fetch_text(entry_url)
        if not _is_master_playlist(text):
            return entry_url

        variants = parse_master_playlist(text, entry_url)
        selected = select_variant(variants, self.config.variant)
        log.info(
            "Selected variant bandwidth=%s resolution=%s url=%s",
            selected.bandwidth,
            selected.resolution,
            selected.uri,
        )
        return selected.uri

    async def _poll_media_playlist(self, media_url: str) -> None:
        while not self._stop.is_set():
            text = await self._fetch_text(media_url)
            playlist = parse_media_playlist(text, media_url)

            new_count = 0
            for seg in playlist.segments:
                if seg.seq in self._enqueued_sequences or seg.seq in self._downloaded_sequences:
                    continue

                await self._segment_queue.put((seg.seq, seg))
                self._enqueued_sequences.add(seg.seq)
                new_count += 1

            if new_count > 0:
                self._last_new_segment_at = time.monotonic()
                log.info("Enqueued %d new segments, queue=%d", new_count, self._segment_queue.qsize())
                await self._emit_progress()

            self._endlist_seen = playlist.endlist

            if self._endlist_seen:
                log.info("EXT-X-ENDLIST seen, waiting for queue to drain")
                await self._emit_progress()
                return

            inactive_for = time.monotonic() - self._last_new_segment_at
            if inactive_for >= self.config.live_inactivity_timeout_seconds:
                log.warning(
                    "No new segments for %.1f seconds; stopping live capture",
                    inactive_for,
                )
                self._stop.set()
                await self._emit_progress()
                return

            refresh_after = min(
                self.config.max_refresh_seconds,
                max(
                    self.config.min_refresh_seconds,
                    playlist.target_duration * self.config.playlist_refresh_factor,
                ),
            )
            await asyncio.sleep(refresh_after)

    async def _download_one_segment(self, seg: HLSSegment) -> tuple[Path, int]:
        seg_path = self._segments_dir / f"{seg.seq:012d}.seg"

        # Basic resume support: reuse already-downloaded segment files.
        if seg_path.exists() and seg_path.stat().st_size > 0:
            return seg_path, int(seg_path.stat().st_size)

        payload = await self._fetch_bytes(seg.uri)

        if seg.key is not None:
            if seg.key.method != "AES-128":
                raise RuntimeError(f"Unsupported encryption method: {seg.key.method}")

            assert self._session is not None
            key = await self._decryptor.get_key(
                session=self._session,
                key_url=seg.key.uri,
                timeout=self._build_timeout(),
                retries=self.config.max_retries,
                retry_base_delay_seconds=self.config.retry_base_delay_seconds,
                retry_max_delay_seconds=self.config.retry_max_delay_seconds,
            )
            iv = seg.key.iv or _iv_from_media_sequence(seg.seq)
            payload = self._decryptor.decrypt_aes128_cbc(payload, key, iv)

        async with aiofiles.open(seg_path, "wb") as f:
            await f.write(payload)

        return seg_path, len(payload)

    async def _emit_progress(self) -> None:
        callback = self.config.progress_callback
        if callback is None:
            return

        elapsed = max(0.001, time.monotonic() - self._started_at)
        payload = {
            "downloaded_bytes": int(self._bytes_downloaded),
            "downloaded_segments": len(self._downloaded_sequences),
            "total_segments": len(self._enqueued_sequences),
            "failed_segments": len(self._failed_sequences),
            "queue_size": self._segment_queue.qsize(),
            "speed_bps": float(self._bytes_downloaded / elapsed),
            "endlist_seen": bool(self._endlist_seen),
        }

        maybe_coro = callback(payload)
        if asyncio.iscoroutine(maybe_coro):
            await maybe_coro

    async def _segment_worker(self, worker_id: int) -> None:
        while not self._stop.is_set() or not self._segment_queue.empty():
            try:
                seq, seg = await asyncio.wait_for(self._segment_queue.get(), timeout=1.0)
            except asyncio.TimeoutError:
                if self._endlist_seen and self._segment_queue.empty():
                    return
                continue

            try:
                _, bytes_written = await self._download_one_segment(seg)
                self._downloaded_sequences.add(seq)
                self._bytes_downloaded += int(bytes_written)
                self._segment_attempts.pop(seq, None)
                await self._emit_progress()
            except Exception as exc:
                attempts = self._segment_attempts.get(seq, 0) + 1
                self._segment_attempts[seq] = attempts

                if attempts < self.config.max_retries:
                    delay = min(
                        self.config.retry_max_delay_seconds,
                        self.config.retry_base_delay_seconds * (2 ** (attempts - 1)),
                    )
                    log.warning(
                        "Worker %d retrying segment %d attempt %d/%d in %.2fs (%s)",
                        worker_id,
                        seq,
                        attempts,
                        self.config.max_retries,
                        delay,
                        exc,
                    )
                    await asyncio.sleep(delay)
                    await self._segment_queue.put((seg.seq, seg))
                else:
                    log.error(
                        "Worker %d failed segment %d after %d attempts (%s): %s",
                        worker_id,
                        seq,
                        attempts,
                        seg.uri,
                        exc,
                    )
                    self._failed_sequences.add(seq)
                    await self._emit_progress()
            finally:
                self._segment_queue.task_done()

    async def _merge_segments_to_ts(self) -> str:
        self._partial_output.parent.mkdir(parents=True, exist_ok=True)

        ordered = sorted(self._segments_dir.glob("*.seg"))
        if not ordered:
            raise RuntimeError("No segment files downloaded")

        async with aiofiles.open(self._partial_output, "wb") as out:
            for seg_path in ordered:
                async with aiofiles.open(seg_path, "rb") as src:
                    while True:
                        chunk = await src.read(1024 * 1024)
                        if not chunk:
                            break
                        await out.write(chunk)

        final_path = Path(self.config.output_path)
        final_path.parent.mkdir(parents=True, exist_ok=True)

        mode = self.config.merge_mode
        if mode == "auto":
            suffix = Path(self.config.output_path).suffix.lower()
            mode = "ffmpeg_mp4" if suffix == ".mp4" else "ts_concat"

        if mode == "ts_concat":
            await finalize(str(self._partial_output), str(final_path), overwrite=True)
            return str(final_path)

        # ffmpeg_mp4 path
        return await self._remux_with_ffmpeg(str(self._partial_output), str(final_path))

    async def _remux_with_ffmpeg(self, input_ts_path: str, output_path: str) -> str:
        out = Path(output_path)
        if out.suffix.lower() != ".mp4":
            out = out.with_suffix(".mp4")

        cmd = [
            self.config.ffmpeg_path,
            "-y",
            "-i",
            input_ts_path,
            "-c",
            "copy",
            str(out),
        ]
        log.info("Running ffmpeg remux: %s", " ".join(shlex.quote(c) for c in cmd))

        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        _, stderr = await proc.communicate()

        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg remux failed: {stderr.decode(errors='ignore')}")

        return str(out)

    async def run(self) -> HLSDownloadResult:
        started = time.monotonic()
        self._segments_dir.mkdir(parents=True, exist_ok=True)

        connector = aiohttp.TCPConnector(limit=max(20, self.config.max_concurrent_segments * 4))
        timeout = self._build_timeout()

        async with aiohttp.ClientSession(
            connector=connector,
            timeout=timeout,
            headers=self._build_headers(),
            cookies=self.config.cookies,
            raise_for_status=False,
        ) as session:
            self._session = session

            media_url = await self._resolve_media_playlist_url(self.config.master_or_media_url)
            self._selected_media_playlist_url = media_url

            poll_task = asyncio.create_task(self._poll_media_playlist(media_url), name="hls-poll")
            workers = [
                asyncio.create_task(self._segment_worker(i + 1), name=f"hls-seg-{i+1}")
                for i in range(max(1, self.config.max_concurrent_segments))
            ]

            reason = "completed"
            try:
                await poll_task

                # Wait until all currently enqueued segments are consumed.
                await self._segment_queue.join()

                # Signal workers to exit once queue is drained.
                self._stop.set()
                await asyncio.gather(*workers, return_exceptions=False)
                await self._emit_progress()

                if self._failed_sequences:
                    reason = f"completed_with_failures:{len(self._failed_sequences)}"
            except Exception as exc:
                reason = f"failed:{exc}"
                self._stop.set()
                poll_task.cancel()
                for w in workers:
                    w.cancel()
                raise

        merged_output = await self._merge_segments_to_ts()

        if not self.config.keep_temp_files:
            for p in self._segments_dir.glob("*.seg"):
                with suppress(Exception):
                    p.unlink(missing_ok=True)
            with suppress(Exception):
                self._segments_dir.rmdir()
            if str(merged_output).lower().endswith(".mp4"):
                with suppress(Exception):
                    self._partial_output.unlink(missing_ok=True)

        elapsed = time.monotonic() - started
        return HLSDownloadResult(
            success=True,
            output_path=merged_output,
            selected_variant_url=self._selected_media_playlist_url,
            total_segments=len(self._enqueued_sequences),
            downloaded_segments=len(self._downloaded_sequences),
            elapsed_seconds=elapsed,
            reason=reason,
        )


async def run_hls_download(config: HLSWorkerConfig) -> HLSDownloadResult:
    worker = HLSDownloadWorker(config)
    return await worker.run()
