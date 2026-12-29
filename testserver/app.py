"""In-process HTTP origin for reproducible engine tests, loopback only."""
from __future__ import annotations

import asyncio
import re
import time
from contextlib import asynccontextmanager

from aiohttp import web

from .scenarios import BLOCK, Scenario, Transfer


async def _serve(request: web.Request, case: Scenario) -> web.StreamResponse:
    data = case.data
    headers = case.headers
    if request.method == "HEAD":
        if not case.chunked:
            headers["Content-Length"] = str(len(data))
        return web.StreamResponse(headers=headers)

    start, stop = 0, len(data)
    status = 200
    byte_range = request.headers.get("Range")
    if byte_range:
        match = re.fullmatch(r"bytes=(\d+)-(\d*)", byte_range)
        if not match:
            raise web.HTTPRequestRangeNotSatisfiable()
        start = int(match[1])
        if match[2]:
            stop = min(stop, int(match[2]) + 1)
        if start >= stop:
            raise web.HTTPRequestRangeNotSatisfiable()
        if case.failures:
            status = case.failures.pop(0)
        elif not case.ignore_ranges:
            status = 206
            headers["Content-Range"] = f"bytes {start}-{stop - 1}/{len(data)}"
        else:
            start, stop = 0, len(data)

    case.active += 1
    case.transfers.append(Transfer(start, stop, status, dict(request.headers),
                                   time.time(), case.active))
    try:
        # Yield even for tiny bodies, so concurrent requests are observable.
        await asyncio.sleep(0)
        if status >= 400:
            if status == 429:
                headers["Retry-After"] = case.retry_after
            return web.Response(status=status, headers=headers)
        response = web.StreamResponse(status=status, headers=headers)
        if case.chunked:
            response.enable_chunked_encoding()
        else:
            response.content_length = stop - start
        await response.prepare(request)
        offset = start
        while offset < stop:
            end = min(offset + BLOCK, stop)
            if status == 206:
                for boundary in (case.hold_after, case.drop_after):
                    if boundary is not None and offset < boundary < end:
                        end = boundary
            await response.write(data[offset:end])
            offset = end
            await asyncio.sleep(0)
            if status == 206 and offset == case.hold_after:
                case.hold_after = None
                case.held.set()
                await case.release.wait()
            if status == 206 and offset == case.drop_after:
                case.drop_after = None
                request.transport.abort()
                return response
        await response.write_eof()
        return response
    except ConnectionResetError:
        # A stolen suffix or an ignored range can close the reader early.
        return response
    finally:
        case.active -= 1


@asynccontextmanager
async def serve(case: Scenario):
    async def handle(request: web.Request) -> web.StreamResponse:
        return await _serve(request, case)

    app = web.Application()
    app.router.add_get("/file", handle)
    runner = web.AppRunner(app, handler_cancellation=True)
    await runner.setup()
    try:
        await web.TCPSite(runner, "127.0.0.1", 0).start()
        port = runner.addresses[0][1]
        yield f"http://127.0.0.1:{port}/file"
    finally:
        case.release.set()
        await runner.cleanup()
