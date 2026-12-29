import os

import pytest

from engine import SegmentSnapshot
from engine.writer import PositionedWriter, finalize
from testserver.app import serve
from testserver.scenarios import Scenario
from .support import Job


@pytest.mark.parametrize("case_kind", ["ignored", "misadvertised", "unknown"])
async def test_plain_fallback(tmp_path, case_kind):
    case = Scenario(advertise_ranges=case_kind != "ignored",
                    ignore_ranges=case_kind != "unknown", chunked=case_kind == "unknown")
    async with serve(case) as url:
        job = Job(tmp_path, url, max_connections=3)
        result = await job.run()
    job.assert_complete(case, result)
    assert result.identity.range_supported == (case_kind == "unknown")
    assert case.transfers[0].status == 200
    assert [t for t in case.transfers if "Range" not in t.headers] == [case.transfers[-1]]
    if case.chunked:
        assert len(case.transfers) == 1
        assert result.identity.size is None
        assert job.checkpoints == [[]]
    else:
        assert "Range" in case.transfers[0].headers
        size = len(case.data)
        assert job.checkpoints[-1] == [SegmentSnapshot(0, 0, size, size)]


async def test_transient_rename_errors_after_close(tmp_path, monkeypatch):
    case = Scenario()
    async with serve(case) as url:
        job = Job(tmp_path, url, max_connections=1)
        real_replace = os.replace
        close = PositionedWriter.close
        calls = []
        closed = False

        async def record_close(writer):
            nonlocal closed
            await close(writer)
            closed = True

        def busy(src, dst):
            assert closed
            assert (src, dst) == (job.part, job.final)
            calls.append(src)
            if len(calls) <= 2:
                raise PermissionError("busy")
            return real_replace(src, dst)

        monkeypatch.setattr(PositionedWriter, "close", record_close)
        monkeypatch.setattr(os, "replace", busy)
        result = await job.run()
        assert len(calls) == 3
        job.assert_complete(case, result)


async def test_permanent_rename_failure_is_bounded(tmp_path, monkeypatch):
    part, final = tmp_path / "file.part", tmp_path / "file"
    part.write_bytes(b"verified")
    calls = []

    def busy(src, dst):
        calls.append(src)
        raise PermissionError("busy")

    monkeypatch.setattr(os, "replace", busy)
    with pytest.raises(PermissionError):
        await finalize(str(part), str(final), delay=0)
    assert len(calls) == 5
    assert part.read_bytes() == b"verified" and not final.exists()


async def test_failed_fsync_cannot_publish_checkpoint_or_output(tmp_path, monkeypatch):
    # Small enough that only the final, forced checkpoint needs a sync.
    case = Scenario(data=b"pending bytes")

    def fail_sync(fd):
        raise OSError("fsync failed")

    async with serve(case) as url:
        job = Job(tmp_path, url, max_connections=1)
        with monkeypatch.context() as patch:
            patch.setattr(os, "fsync", fail_sync)
            with pytest.raises(OSError, match="fsync failed"):
                await job.run()
        assert job.checkpoints == []
        assert job.part.read_bytes() == case.data
        job.assert_unfinished()
        job.assert_complete(case, await job.run())
