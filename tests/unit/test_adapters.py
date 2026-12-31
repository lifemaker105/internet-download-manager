from pathlib import Path
from types import SimpleNamespace

import pytest

from core.ftp_adapter import FTPAdapter
from core.hls_adapter import HLSAdapter
from core.media import MediaAdapter
from core.models import DownloadRecord
from core.torrent_adapter import TorrentAdapter
from engine import DownloadError


def record(tmp_path, url, protocol):
    name = str(tmp_path / "target.mp4")
    return DownloadRecord("job", url, name, name + ".part", "", "", protocol=protocol)


async def test_ftp_failed_callback_is_not_success(monkeypatch, tmp_path):
    from core import ftp

    async def fail(self):
        self._on_status("failed")

    monkeypatch.setattr(ftp.FtpDownloader, "start", fail)
    job = record(tmp_path, "ftp://local/file", "ftp")
    adapter = FTPAdapter()
    assert adapter.capabilities.resume
    with pytest.raises(DownloadError, match="FTP"):
        await adapter.download(job, {})


async def test_hls_rejects_partial_merge(monkeypatch, tmp_path):
    from core import hls_worker

    async def partial(self):
        assert self.config.headers == {"X-Test": "local"}
        return SimpleNamespace(success=True, total_segments=2, downloaded_segments=1)

    monkeypatch.setattr(hls_worker.HLSDownloadWorker, "run", partial)
    job = record(tmp_path, "http://localhost/file.m3u8", "hls")
    adapter = HLSAdapter(MediaAdapter())
    assert adapter.capabilities.segmented and not adapter.capabilities.pause
    with pytest.raises(DownloadError, match="Incomplete"):
        await adapter.download(job, {"X-Test": "local"})


async def test_torrent_waits_for_verified_content_and_stops(monkeypatch, tmp_path):
    from core import torrent

    calls = []

    class FakeSession:
        def __init__(self, config):
            pass

        async def add_magnet(self, uri, path):
            calls.append((uri, path))
            return "hash"

        def get_status(self, key):
            calls.append(key)
            return {"is_seeding": True, "total_wanted": 12}

        async def stop(self):
            calls.append("stop")

    monkeypatch.setattr(torrent, "TorrentManager", FakeSession)
    job = record(tmp_path, "magnet:?xt=local", "torrent")
    adapter = TorrentAdapter()
    assert adapter.capabilities.multi_file
    assert await adapter.download(job, {}) == 12
    assert calls == [(job.url, job.path), "hash", "stop"]


async def test_managed_media_probe_download_and_remux(monkeypatch, tmp_path):
    adapter = MediaAdapter("managed/yt-dlp", "managed/ffmpeg")
    job = record(tmp_path, "https://example.invalid/watch?v=local", "media")
    calls = []

    async def run(*args):
        calls.append(args)
        if "--dump-single-json" in args:
            return b'{"title":"test"}'
        if "--output" in args:
            template = args[args.index("--output") + 1]
            Path(template.replace("%(ext)s", "mkv")).write_bytes(b"video")
        else:
            Path(args[-1]).write_bytes(Path(args[args.index("-i") + 1]).read_bytes())

    monkeypatch.setattr(adapter, "_run", run)
    assert adapter.capabilities.probe
    assert await adapter.probe(job.url) == {"title": "test"}
    assert await adapter.download(job, {}) == 5
    assert [call[0] for call in calls] == ["managed/yt-dlp", "managed/yt-dlp", "managed/ffmpeg"]
    assert calls[1][-2:] == ("--", job.url)
    assert Path(job.part_path).read_bytes() == b"video"


def test_ftp_url_parsing(tmp_path):
    from core.ftp import FtpDownloader

    worker = FtpDownloader("ftp://user:pass@ftp.example.com:2121/file.zip",
                           str(tmp_path / "file.zip"), {})
    assert (worker._host, worker._port, worker._user, worker._password) == (
        "ftp.example.com", 2121, "user", "pass")


async def test_hls_worker_reads_and_assembles_segments_offline(tmp_path, monkeypatch):
    from core.hls_worker import HLSDownloadWorker, HLSWorkerConfig
    from testserver.app import serve
    from testserver.scenarios import Scenario

    case = Scenario(data=b"sample segment")

    async def playlist(self, url):
        return "#EXTM3U\n#EXTINF:2,\n/file\n#EXTINF:2,\n/file\n#EXT-X-ENDLIST\n"

    monkeypatch.setattr(HLSDownloadWorker, "_fetch_text", playlist)
    output = tmp_path / "video.ts"
    async with serve(case) as url:
        worker = HLSDownloadWorker(HLSWorkerConfig(url, str(output), max_concurrent_segments=2))
        result = await worker.run()
    assert result.success and result.downloaded_segments == 2
    assert output.read_bytes() == case.data * 2
