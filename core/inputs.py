"""Common download input validation for desktop and IPC callers."""
import re
from pathlib import Path, PureWindowsPath
import ntpath
from urllib.parse import unquote, urlsplit

_HEADER = re.compile(r"[!#$%&'*+.^_\x60|~0-9A-Za-z-]+")
_RESERVED = {"host", "connection", "content-length", "transfer-encoding", "upgrade",
             "range", "if-range", "accept-encoding", "proxy-authorization", "proxy-connection",
             "te", "trailer", "expect"}


class InvalidBody(ValueError):
    pass


def text_value(value, limit=8192) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > limit or re.search(
        r"[\x00-\x1f\x7f\ud800-\udfff]", value
    ):
        raise InvalidBody("Invalid string")
    return value


def http_url(value) -> str:
    url = text_value(value)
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


def _is_reserved(name: str) -> bool:
    check = getattr(ntpath, "isreserved", None)
    return bool(check(name)) if check else PureWindowsPath(name).is_reserved()


def destination(folder: Path, data: dict, url: str) -> Path:
    default = unquote(urlsplit(url).path.rsplit("/", 1)[-1]) or "download"
    name = text_value(data.get("filename", default), 220)
    if (re.search(r'[<>:"/\\|?*]', name) or name.endswith((" ", "."))
            or _is_reserved(name) or len(name.encode()) > 240):
        raise InvalidBody("Expected a single safe filename")
    return folder / name


def unused_path(path: Path) -> Path:
    part = Path(str(path) + ".part")
    if path.is_symlink() or part.is_symlink() or path.exists() or part.exists():
        raise InvalidBody("Destination already exists")
    return path


def headers_for(data: dict) -> dict[str, str]:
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
        result[key] = http_url(value) if name == "referer" else text_value(value)
    for field, key in (("cookies", "Cookie"), ("referer", "Referer")):
        if field not in data:
            continue
        if key.lower() in names:
            raise InvalidBody("Duplicate header")
        value = data[field]
        if field == "cookies" and isinstance(value, dict):
            if any(not _HEADER.fullmatch(k) or ";" in text_value(v) for k, v in value.items()):
                raise InvalidBody("Invalid cookies")
            value = "; ".join(f"{k}={v}" for k, v in value.items())
        if value != "":
            result[key] = http_url(value) if field == "referer" else text_value(value)
    return result
