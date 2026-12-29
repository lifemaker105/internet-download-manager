from dataclasses import replace

import pytest

from engine import RemoteChangedError, UrlExpiredError, initial_segments
from tests.integration.support import Job
from testserver.app import serve
from testserver.scenarios import Scenario


@pytest.mark.parametrize("validator", ["etag", "modified"])
@pytest.mark.parametrize("when", ["resume", "midstream", "if_range_miss"])
async def test_identity_drift(tmp_path, validator, when):
    case = Scenario()
    if validator == "modified":
        case.etag = None
    original = case.etag or case.modified

    def change():
        if validator == "etag":
            case.etag = '"v2"'
        else:
            case.modified = "Tue, 02 Jan 2024 00:00:00 GMT"
        case.data = case.data[::-1]

    async with serve(case) as url:
        job = Job(tmp_path, url, max_connections=1)
        if when == "resume":
            await job.pause_and_stop()
            change()
            with pytest.raises(RemoteChangedError) as exc:
                await job.run(segments=job.checkpoints[-1])
            assert len(case.transfers) == 1  # Rejected at HEAD.
        else:
            async def mutate_after_checkpoint(snapshots):
                await job.save(snapshots)
                if len(job.checkpoints) == 1:
                    change()
                    case.ignore_ranges = when == "if_range_miss"

            with pytest.raises(RemoteChangedError) as exc:
                await job.run(segments=initial_segments(len(case.data), 2),
                              checkpoint=mutate_after_checkpoint)
            assert len(case.transfers) == 2
            assert case.transfers[-1].status == (200 if case.ignore_ranges else 206)
        assert exc.value.code == "remote_changed"
        assert all(t.headers["If-Range"] == original for t in case.transfers)
        job.assert_unfinished()

        # A clean, fresh request must not retain old bytes.
        job.request = replace(job.request, resume=False, etag=None, last_modified=None)
        job.assert_complete(case, await job.run())


@pytest.mark.parametrize("status", [403, 410])
async def test_signed_url_expiry_on_resume(tmp_path, status):
    case = Scenario()
    async with serve(case) as url:
        job = Job(tmp_path, url + "?signature=local", max_connections=1,
                  headers={"X-Session": "phase2", "Range": "bytes=1-2"},
                  cookies="session=local", referer=url)
        await job.pause_and_stop()
        segments = job.checkpoints[-1]
        case.failures.append(status)
        with pytest.raises(UrlExpiredError) as exc:
            await job.run(segments=segments)
        assert exc.value.code == "url_expired"
        job.assert_unfinished()
        assert case.transfers[-1].status == status
        assert case.transfers[-1].start == segments[0].durable_end

        job.request = replace(job.request, url=url + "?signature=renewed", max_connections=3)
        job.assert_complete(case, await job.run(segments=segments))
        assert len(case.transfers[2:]) >= 3
        for t in case.transfers:
            assert t.headers["X-Session"] == "phase2"
            assert t.headers["Cookie"] == "session=local"
            assert t.headers["Referer"] == url
            assert t.headers["Range"] == f"bytes={t.start}-{t.stop - 1}"
            assert t.headers["If-Range"] == case.etag


@pytest.mark.parametrize("advertised", [True, False])
async def test_ignore_ranges_after_pause_discards_checkpoint(tmp_path, advertised):
    case = Scenario()
    async with serve(case) as url:
        job = Job(tmp_path, url, max_connections=1)
        await job.pause_and_stop()
        case.ignore_ranges = True
        case.advertise_ranges = advertised
        segments = job.checkpoints[-1]
        result = await job.run(segments=segments)
        assert case.transfers[1].start == 0
        requested = case.transfers[1].headers["Range"]
        if advertised:
            assert requested.startswith(f"bytes={segments[0].durable_end}-")
        else:
            assert requested == "bytes=0-0"
        assert "Range" not in case.transfers[-1].headers
        assert job.checkpoints[1] == []
        job.assert_complete(case, result)
