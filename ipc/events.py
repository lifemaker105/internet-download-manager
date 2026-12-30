"""One core subscription per SSE connection. Stop idle streams during shutdown."""
import asyncio
import json
from contextlib import aclosing, suppress
from dataclasses import asdict

from aiohttp import web

from .routes import MANAGER

STREAMS = web.AppKey("streams", set)


async def events(request: web.Request) -> web.StreamResponse:
    response = web.StreamResponse(headers={
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-store",
        "X-Accel-Buffering": "no",
    })
    task = asyncio.current_task()
    request.app[STREAMS].add(task)
    try:
        # Subscribe before sending headers, so POST immediately after GET cannot race.
        async with aclosing(request.app[MANAGER].subscribe()) as stream:
            await response.prepare(request)
            pending = asyncio.create_task(anext(stream))
            try:
                while True:
                    done, _ = await asyncio.wait({pending}, timeout=10)
                    if done:
                        event = pending.result()
                        frame = f"data: {json.dumps(asdict(event))}\n\n".encode()
                        pending = asyncio.create_task(anext(stream))
                    else:
                        frame = b": keepalive\n\n"
                    await asyncio.wait_for(response.write(frame), timeout=10)
            finally:
                pending.cancel()
                with suppress(asyncio.CancelledError, StopAsyncIteration):
                    await pending
    except (ConnectionError, TimeoutError, StopAsyncIteration):
        pass
    finally:
        request.app[STREAMS].discard(task)
    return response


async def close_streams(app: web.Application) -> None:
    tasks = list(app[STREAMS])
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
