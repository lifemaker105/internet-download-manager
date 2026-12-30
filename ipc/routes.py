"""Validate the wire format before calling the public CoreManager API."""
from __future__ import annotations

import json
from dataclasses import asdict
from pathlib import Path

from aiohttp import web

from core.inputs import InvalidBody, destination, headers_for, http_url, text_value, unused_path
from core.manager import CoreManager
from core.models import DownloadSpec

MANAGER = web.AppKey("manager", CoreManager)
DIRECTORY = web.AppKey("downloads", Path)
routes = web.RouteTableDef()
_FIELDS = {"url", "filename", "headers", "cookies", "referer", "category", "priority"}


def _unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise InvalidBody("Duplicate JSON key")
    return result


async def _body(request: web.Request) -> dict:
    if request.content_type != "application/json":
        raise InvalidBody("Expected application/json")
    raw = await request.read()
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique)
    except (ValueError, RecursionError) as exc:
        raise InvalidBody("Invalid JSON") from exc
    if not isinstance(data, dict):
        raise InvalidBody("Expected an object")
    return data


@routes.get("/v1/health", allow_head=False)
async def health(request: web.Request) -> web.Response:
    return web.json_response({"ok": True})


@routes.get("/v1/downloads", allow_head=False)
async def downloads(request: web.Request) -> web.Response:
    jobs = await request.app[MANAGER].list()
    return web.json_response({"downloads": [dict(asdict(j), filename=Path(j.path).name)
                                            for j in jobs]})


@routes.post("/v1/downloads")
async def add(request: web.Request) -> web.Response:
    data = await _body(request)
    if data.keys() - _FIELDS:
        raise InvalidBody("Unknown download field")
    url = http_url(data.get("url"))
    priority = data.get("priority", 0)
    if type(priority) is not int or not -(2**31) <= priority < 2**31:
        raise InvalidBody("Invalid priority")
    folder = request.app[MANAGER].settings.download_dir or request.app[DIRECTORY]
    path = unused_path(destination(Path(folder), data, url))
    spec = DownloadSpec(url, path,
                        headers=headers_for(data), category=text_value(data.get("category", "Other"), 128),
                        priority=priority)
    job_id = await request.app[MANAGER].add(spec)
    return web.json_response({"id": job_id}, status=201)


@routes.post("/v1/downloads/{id}/commands")
async def command(request: web.Request) -> web.Response:
    job_id = request.match_info["id"]
    data = await _body(request)
    action = data.get("command")
    manager = request.app[MANAGER]
    if action == "refresh_url":
        if data.keys() - {"command", "new_url", "headers"}:
            raise InvalidBody("Unknown refresh field")
        headers = headers_for(data) if "headers" in data else None
        await manager.refresh_url(job_id, http_url(data.get("new_url")), headers)
    elif action in ("start", "pause", "resume", "cancel", "retry") and len(data) == 1:
        await manager.command(job_id, action)
    else:
        raise InvalidBody("Invalid command")
    return web.json_response({"ok": True})
