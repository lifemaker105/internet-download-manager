"""Isolate legacy HLS fragments per run, and reject partial playlists."""
import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory

from engine import DownloadError
from engine.writer import finalize

from .media import MediaAdapter
from .models import AdapterCapabilities, DownloadRecord


class HLSAdapter:
    capabilities = AdapterCapabilities(segmented=True)

    def __init__(self, media: MediaAdapter):
        self.media = media

    async def download(self, job: DownloadRecord, headers: dict[str, str]) -> int:
        from .hls_worker import HLSDownloadWorker, HLSWorkerConfig

        # Legacy run() doesn't join its segment tasks on CancelledError.
        workers = set()

        class Worker(HLSDownloadWorker):
            async def _segment_worker(self, worker_id):
                workers.add(asyncio.current_task())
                await super()._segment_worker(worker_id)

        with TemporaryDirectory(dir=Path(job.path).parent) as folder:
            config = HLSWorkerConfig(job.url, str(Path(folder, "media.ts")), headers=headers,
                                     max_concurrent_segments=job.max_connections,
                                     merge_mode="ts_concat")
            try:
                result = await Worker(config).run()
            finally:
                for task in workers:
                    task.cancel()
                await asyncio.gather(*workers, return_exceptions=True)
            if not result.success or result.total_segments != result.downloaded_segments:
                raise DownloadError("hls_failed", "Incomplete HLS playlist")
            if Path(job.path).suffix.lower() == ".mp4":
                await self.media.remux(result.output_path, job.part_path, "mp4")
            else:
                await finalize(result.output_path, job.part_path, overwrite=True)
        return Path(job.part_path).stat().st_size
