"""One lifetime for IPC, the dispatcher, transfer workers and the WAL connection."""
from contextlib import asynccontextmanager

from core.manager import CoreManager
from ipc.app import serve

from .config import RuntimeOptions


@asynccontextmanager
async def runtime(options: RuntimeOptions):
    manager = CoreManager(options.database)
    async with serve(manager, options.download_dir, port=options.port,
                     token_path=options.token_path) as address:
        yield manager, address
