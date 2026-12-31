"""Run explicitly configured media tools, with no shell or implicit tool installs."""
from __future__ import annotations

import asyncio
import json
import sys
from contextlib import suppress
from pathlib import Path
from tempfile import TemporaryDirectory

from engine import DownloadError
from engine.writer import finalize

from .models import AdapterCapabilities, DownloadRecord


class MediaAdapter:
    capabilities = AdapterCapabilities(probe=True)

    def __init__(self, yt_dlp: str | None = None, ffmpeg: str = "ffmpeg"):
        if yt_dlp is None and getattr(sys, "frozen", False):
            yt_dlp = "yt-dlp"  # sys.executable is the packaged desktop launcher.
        self.yt_dlp = [yt_dlp] if yt_dlp else [sys.executable, "-m", "yt_dlp"]
        self.ffmpeg = ffmpeg

    @staticmethod
    async def _run(*args: str) -> bytes:
        process = await asyncio.create_subprocess_exec(
            *args, stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE)
        try:
            stdout, _ = await process.communicate()
        except asyncio.CancelledError:
            with suppress(ProcessLookupError):
                process.kill()
            await process.communicate()
            raise
        if process.returncode:
            raise DownloadError("media_error", f"Media tool exited with {process.returncode}")
        return stdout

    async def versions(self) -> tuple[str, str]:
        yt = await self._run(*self.yt_dlp, "--version")
        ff = await self._run(self.ffmpeg, "-version")
        return yt.decode().strip(), ff.decode().splitlines()[0]

    def _options(self, headers: dict[str, str]) -> list[str]:
        args = [*self.yt_dlp, "--ignore-config", "--no-playlist", "--no-progress"]
        if self.ffmpeg != "ffmpeg":
            args.extend(["--ffmpeg-location", self.ffmpeg])
        for key, value in headers.items():
            args.extend(["--add-headers", f"{key}:{value}"])
        return args

    async def probe(self, url: str, headers: dict[str, str] | None = None) -> dict:
        return json.loads(await self._run(
            *self._options(headers or {}), "--dump-single-json", "--skip-download", "--", url))

    async def remux(self, source: str, target: str, container: str) -> None:
        await self._run(self.ffmpeg, "-nostdin", "-y", "-i", source, "-c", "copy",
                        "-f", container, target)

    async def download(self, job: DownloadRecord, headers: dict[str, str]) -> int:
        with TemporaryDirectory(dir=Path(job.path).parent) as folder:
            template = str(Path(folder, "output.%(ext)s"))
            await self._run(*self._options(headers), "--output", template, "--", job.url)
            outputs = list(Path(folder).glob("output.*"))
            if len(outputs) != 1:
                raise DownloadError("media_output", "Expected one media file")
            source = outputs[0]
            extension = Path(job.path).suffix.lower()
            if extension and extension != source.suffix.lower():
                container = {".mkv": "matroska", ".m4a": "ipod"}.get(extension, extension[1:])
                await self.remux(str(source), job.part_path, container)
            else:
                await finalize(str(source), job.part_path, overwrite=True)
        return Path(job.part_path).stat().st_size
