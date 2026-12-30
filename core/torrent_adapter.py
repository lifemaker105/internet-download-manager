"""Torrent content is named and piece-verified by libtorrent in the target parent."""
import asyncio

from engine import DownloadError

from .models import AdapterCapabilities, DownloadRecord


class TorrentAdapter:
    capabilities = AdapterCapabilities(pause=True, resume=True, multi_file=True)

    async def download(self, job: DownloadRecord, headers: dict[str, str]) -> int:
        from .torrent import TorrentManager

        if job.expected_sha256:
            raise ValueError("A single SHA-256 digest cannot verify a torrent tree")
        manager = TorrentManager({})
        try:
            add = manager.add_magnet if job.url.startswith("magnet:") else manager.add_torrent_file
            key = await add(job.url, job.path)
            while True:
                status = manager.get_status(key)
                if not status:
                    raise DownloadError("torrent_failed", "Torrent handle unavailable")
                if status["is_seeding"]:
                    return status["total_wanted"]
                await asyncio.sleep(0.5)
        finally:
            await manager.stop()
