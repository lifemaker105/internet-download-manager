"""Real download process killed by test_restart while its next read is blocked."""
import asyncio
import json
import os
import sys
from dataclasses import asdict
from pathlib import Path

from engine import DownloadRequest, HttpEngine


async def main(root: Path, url: str):
    engine = HttpEngine()
    request = DownloadRequest("job", url, str(root / "download.part"),
                              str(root / "download.bin"), max_connections=1)
    identity = await engine.probe(request)

    async def persist(segments):
        pending = root / "pending"
        with pending.open("w", encoding="utf-8") as file:
            json.dump({"identity": asdict(identity),
                       "segments": [asdict(s) for s in segments]}, file)
            file.flush()
            os.fsync(file.fileno())
        pending.replace(root / "checkpoint.json")

    await engine.download(request, checkpoint=persist)


if __name__ == "__main__":
    asyncio.run(main(Path(sys.argv[1]), sys.argv[2]))
