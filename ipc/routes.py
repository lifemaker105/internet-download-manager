"""Validate the wire format before calling the public CoreManager API."""
from __future__ import annotations

import json
import re
from dataclasses import asdict
from pathlib import Path, PureWindowsPath
from urllib.parse import unquote, urlsplit

from aiohttp import web

from core.manager import CoreManager
from core.models import DownloadSpec

MANAGER = web.AppKey("manager", CoreManager)
DIRECTORY = web.AppKey("downloads", Path)
routes = web.RouteTableDef()
_HEADER = re.compile(r"[!#$%&'*+.^_\x60|~0-9A-Za-z-]+")
_RESERVED = {"host", "connection", "content-length", "transfer-encoding", "upgrade",
             "range", "if-range", "accept-encoding", "proxy-authorization", "proxy-connection",
             "te", "trailer", "expect"}
_FIELDS = {"url", "filename", "headers", "cookies", "referer", "category", "priority"}


class InvalidBody(ValueError):
    pass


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


def _string(value, limit=8192) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit or re.search(
        r"[\x00-\x1f\x7f\ud800-\udfff]", value
    ):
        raise InvalidBody("Invalid string")
    return value


def _url(value) -> str:
    url = _string(value)
    try:
        parsed = urlsplit(url)
        valid = (parsed.scheme in ("http", "https") and parsed.hostname
                 and parsed.username is None and parsed.port != 0
                 and not re.search(r"[\s\\]", url))
    except ValueError:
        valid = False
    if not valid:
        raise InvalidBody("Expected an HTTP(S) URL")
    return url


def _destination(folder: Path, data: dict, url: str) -> Path:
    default = unquote(urlsplit(url).path.rsplit("/", 1)[-1]) or "download"
    name = _string(data.get("filename", default), 220)
    if (re.search(r'[<>:"/\\|?*]', name) or name.endswith((" ", "."))
            or PureWindowsPath(name).is_reserved() or len(name.encode()) > 240):
        raise InvalidBody("Expected a single safe filename")
    path = folder / name
    part = folder / (name + ".part")
    if path.is_symlink() or part.is_symlink() or path.exists() or part.exists():
        raise InvalidBody("Destination already exists")
    return path


def _headers(data: dict) -> dict[str, str]:
    headers = data.get("headers", {})
    if not isinstance(headers, dict) or len(headers) > 64:
        raise InvalidBody("Expected a header object")
    result = {}
    names = set()
    for key, value in headers.items():
        name = key.lower()
        if (not _HEADER.fullmatch(key) or len(key) > 128 or name in _RESERVED
                or name in names or name.startswith("proxy-")):
            raise InvalidBody("Invalid or reserved header")
        names.add(name)
        result[key] = _url(value) if name == "referer" else _string(value)
    for field, key in (("cookies", "Cookie"), ("referer", "Referer")):
        if field not in data:
            continue
        if key.lower() in names:
            raise InvalidBody("Duplicate header")
        value = data[field]
        if field == "cookies" and isinstance(value, dict):
            if any(not _HEADER.fullmatch(k) or ";" in _string(v) for k, v in value.items()):
                raise InvalidBody("Invalid cookies")
            value = "; ".join(f"{k}={v}" for k, v in value.items())
        if value != "":
            result[key] = _url(value) if field == "referer" else _string(value)
    return result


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
    url = _url(data.get("url"))
    priority = data.get("priority", 0)
    if type(priority) is not int or not -(2**31) <= priority < 2**31:
        raise InvalidBody("Invalid priority")
    spec = DownloadSpec(url, _destination(request.app[DIRECTORY], data, url),
                        headers=_headers(data), category=_string(data.get("category", "Other"), 128),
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
        headers = _headers(data) if "headers" in data else None
        await manager.refresh_url(job_id, _url(data.get("new_url")), headers)
    elif action in ("start", "pause", "resume", "cancel", "retry") and len(data) == 1:
        await manager.command(job_id, action)
    else:
        raise InvalidBody("Invalid command")
    return web.json_response({"ok": True})
