import asyncio
import json
import sys
from pathlib import Path

from engine import SegmentSnapshot
from tests.integration.support import Job
from testserver.app import serve
from testserver.scenarios import BLOCK, Scenario


async def test_hard_kill_replays_only_after_last_checkpoint(tmp_path):
    boundary = 16 * BLOCK
    case = Scenario(hold_after=boundary)
    part = tmp_path / "download.part"
    saved = tmp_path / "checkpoint.json"
    async with serve(case) as url:
        proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "tests.chaos.crash_worker", str(tmp_path), url,
            cwd=Path(__file__).resolve().parents[2],
        )
        try:
            async with asyncio.timeout(5):
                await case.held.wait()
                # The part is preallocated. Verify actual bytes, not file length.
                while not saved.exists() or part.read_bytes()[:boundary] != case.data[:boundary]:
                    assert proc.returncode is None
                    await asyncio.sleep(0.005)
                assert proc.returncode is None
                proc.kill()
                assert await proc.wait() != 0
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
            case.release.set()

        record = json.loads(saved.read_text(encoding="utf-8"))
        segments = [SegmentSnapshot(**row) for row in record["segments"]]
        durable = segments[0].durable_end
        assert 0 < durable < boundary < len(case.data)
        assert part.read_bytes()[durable:boundary] == case.data[durable:boundary]
        assert not (tmp_path / "download.bin").exists()

        # Poison uncheckpointed bytes so trusting disk contents would fail SHA-256.
        with part.open("r+b") as file:
            file.seek(durable)
            file.write(bytes(boundary - durable))

        identity = record["identity"]
        job = Job(tmp_path, url, resume=True, max_connections=1,
                  expected_size=identity["size"], etag=identity["etag"],
                  last_modified=identity["last_modified"])
        job.assert_complete(case, await job.run(segments=segments))
        assert [t.start for t in case.transfers] == [0, durable]
        assert case.transfers[-1].headers["If-Range"] == case.etag
