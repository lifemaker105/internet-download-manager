"""Normalize HTTP request headers and parse remote metadata."""
import email.utils
from datetime import datetime, timezone

import aiohttp

from .events import DownloadRequest, RemoteIdentity


def request_headers(request: DownloadRequest) -> dict[str, str]:
    headers = {str(k): str(v) for k, v in request.headers.items()}
    for key in list(headers):
        if key.lower() in {"range", "if-range", "accept-encoding", "host",
                           "content-length", "transfer-encoding"}:
            headers.pop(key)
    if request.referer and not any(k.lower() == "referer" for k in headers):
        headers["Referer"] = request.referer
    if request.cookies and not any(k.lower() == "cookie" for k in headers):
        headers["Cookie"] = request.cookies
    headers["Accept-Encoding"] = "identity"
    return headers


def response_identity(resp: aiohttp.ClientResponse) -> RemoteIdentity:
    size: int | None = None
    raw_range = resp.headers.get("Content-Range", "")
    if resp.status == 206 and "/" in raw_range:
        raw_total = raw_range.rsplit("/", 1)[-1]
        if raw_total.isdigit():
            size = int(raw_total)
    elif resp.headers.get("Content-Length", "").isdigit():
        size = int(resp.headers["Content-Length"])
    return RemoteIdentity(str(resp.url), size, resp.headers.get("ETag"),
                          resp.headers.get("Last-Modified"),
                          resp.status == 206 or "bytes" in
                          resp.headers.get("Accept-Ranges", "").lower())


def parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        try:
            date = email.utils.parsedate_to_datetime(value)
            return max(0.0, (date - datetime.now(timezone.utc)).total_seconds())
        except (ValueError, TypeError, OverflowError):
            return None
