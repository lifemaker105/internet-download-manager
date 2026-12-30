"""Local REST and SSE server. The legacy desktop entry point remains independent."""
from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path

from aiohttp import web

from core.manager import CoreManager

from . import PORT
from .auth import TokenStore, authentication
from .events import STREAMS, close_streams, events
from .routes import DIRECTORY, MANAGER, InvalidBody, routes


@web.middleware
async def errors(request, handler):
    try:
        result = await handler(request)
    except InvalidBody as exc:
        result = web.json_response({"error": str(exc)}, status=400)
    except KeyError:
        result = web.json_response({"error": "Download not found"}, status=404)
    except ValueError:
        result = web.json_response({"error": "Invalid download or state transition"}, status=422)
    except web.HTTPException as exc:
        result = web.json_response({"error": exc.reason}, status=exc.status)
    if not result.prepared:
        result.headers["Cache-Control"] = "no-store"
    return result


def create_app(manager: CoreManager, download_dir: str | Path, *,
               token_path: str | Path | None = None, manage_core: bool = True) -> web.Application:
    """Use manage_core=False when a desktop process already owns the manager lifetime."""
    token = TokenStore(token_path).load_or_create()
    app = web.Application(middlewares=[errors, authentication(token)], client_max_size=64 * 1024)
    app[DIRECTORY] = Path(download_dir).resolve()
    app[MANAGER] = manager
    app[STREAMS] = set()
    app.add_routes(routes)
    app.router.add_get("/v1/events", events, allow_head=False)
    app.on_shutdown.append(close_streams)

    async def lifetime(app):
        try:
            await manager.start()
            yield
        finally:
            await manager.stop()

    if manage_core:
        app.cleanup_ctx.append(lifetime)
    return app


@asynccontextmanager
async def serve(manager: CoreManager, download_dir: str | Path, *, port: int = PORT,
                token_path: str | Path | None = None, manage_core: bool = True):
    """Yield the loopback base URL. A port of zero requests an ephemeral test port."""
    app = create_app(manager, download_dir, token_path=token_path, manage_core=manage_core)
    runner = web.AppRunner(app, access_log=None, handler_cancellation=True)
    try:
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", port).start()
        yield f"http://127.0.0.1:{runner.addresses[0][1]}"
    finally:
        await runner.cleanup()
