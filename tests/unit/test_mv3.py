"""MV3 dependency graph, native host identity and browser asset integrity."""
import json
import re
import shutil
import struct
import subprocess
import zlib
from html.parser import HTMLParser
from pathlib import Path

import pytest

from ipc.native_host import HOST_NAME

ROOT = Path(__file__).resolve().parents[2] / "extension"
LEGACY = {"background.js", "content.js", "popup.html", "popup.js", "options.html",
          "options.js", "download_scorer.js", "download-scorer.js"}


class References(HTMLParser):
    def __init__(self):
        super().__init__()
        self.refs = []

    def handle_starttag(self, tag, attrs):
        for attr, value in attrs:
            if attr in ("src", "href"):
                self.refs.append(value)


def test_mv3_layout_and_references():
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["manifest_version"] == 3
    assert "nativeMessaging" in manifest["permissions"]
    assert manifest["background"]["service_worker"] == "background/service_worker.js"
    assert manifest["action"]["default_popup"] == "popup/popup.html"
    assert manifest["options_page"] == "options/options.html"
    pending = [manifest["background"]["service_worker"], manifest["action"]["default_popup"],
               manifest["options_page"]]
    for group in manifest["content_scripts"]:
        pending.extend(group["js"])
        pending.extend(group.get("css", []))
    for group in manifest.get("web_accessible_resources", []):
        pending.extend(group["resources"])
    visited = set()
    while pending:
        path = (ROOT / pending.pop()).resolve()
        relative = path.relative_to(ROOT).as_posix()
        assert relative not in LEGACY and path.is_file()
        if relative in visited:
            continue
        visited.add(relative)
        text = path.read_text(encoding="utf-8")
        if path.suffix == ".html":
            parser = References()
            parser.feed(text)
            pending.extend(path.parent / ref for ref in parser.refs)
        if path.suffix == ".js":
            pending.extend(path.parent / ref for ref in re.findall(
                r"""importScripts\(["']([^"']+)["']\)""", text))
            pending.extend(re.findall(r"""(?:chrome\.)?runtime\.getURL\(["']([^"']+)["']\)""", text))
            assert "Bearer " not in text and "document.cookie" not in text
            assert "/api/" not in text and "127.0.0.1:" not in text
    assert "shared/download-scorer.js" in visited
    assert "content/capture_clicks.js" in visited
    assert all(p.relative_to(ROOT).as_posix() in visited for p in ROOT.glob("*/*.js"))
    worker = (ROOT / manifest["background"]["service_worker"]).read_text(encoding="utf-8")
    assert "chrome.runtime.sendNativeMessage" in worker and HOST_NAME in worker


def test_no_legacy_entrypoints():
    assert not any((ROOT / name).exists() for name in LEGACY)


def test_icons_decode_at_declared_sizes():
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    for icons in (manifest["icons"], manifest["action"]["default_icon"]):
        for size, name in icons.items():
            png = (ROOT / name).read_bytes()
            assert png[:8] == b"\x89PNG\r\n\x1a\n"
            assert struct.unpack(">II", png[16:24]) == (int(size), int(size))
            chunks = png[8:]
            while chunks:
                length = int.from_bytes(chunks[:4], "big")
                crc = int.from_bytes(chunks[length + 8:length + 12], "big")
                assert zlib.crc32(chunks[4:length + 8]) == crc
                chunks = chunks[length + 12:]


@pytest.mark.skipif(not shutil.which("node"), reason="Node unavailable")
def test_js_parses_and_handoff_uses_native_messaging():
    for path in sorted(ROOT.rglob("*.js")):
        subprocess.run(["node", "--check", str(path)], check=True, timeout=5)
    subprocess.run(["node", str(Path(__file__).with_name("mv3_handoff.cjs"))],
                   cwd=ROOT, check=True, timeout=5)
