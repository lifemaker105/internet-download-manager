"""Translate the legacy FTP worker's status callbacks, including swallowed errors."""
from pathlib import Path

from engine import DownloadError

from .models import AdapterCapabilities, DownloadRecord


class FTPAdapter:
    capabilities = AdapterCapabilities(pause=True, resume=True)

    async def download(self, job: DownloadRecord, headers: dict[str, str]) -> int:
        from .ftp import FtpDownloader

        states = []
        total = None

        def progress(downloaded, size, speed, eta):
            nonlocal total
            total = size

        worker = FtpDownloader(job.url, job.part_path, {}, progress, states.append)
        await worker.start()
        if not states or states[-1] != "completed":
            raise DownloadError("ftp_failed", "FTP transfer failed")
        size = Path(job.part_path).stat().st_size
        if total is not None and total >= 0 and size != total:
            raise DownloadError("size_mismatch", "Incomplete FTP output")
        return size
