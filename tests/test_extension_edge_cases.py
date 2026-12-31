"""Check the consolidated extension's privilege and fallback boundaries."""

import json
from pathlib import Path

EXT = Path(__file__).resolve().parents[1] / "extension"
MANIFEST = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
WORKER = (EXT / MANIFEST["background"]["service_worker"]).read_text(encoding="utf-8")


def test_native_messaging_replaces_localhost_permissions():
    assert "nativeMessaging" in MANIFEST["permissions"]
    assert not MANIFEST.get("host_permissions")
    assert "fetch(" not in WORKER
    assert "chrome.runtime.sendNativeMessage" in WORKER


def test_do_not_queue_duplicate_retries_after_browser_fallback():
    assert "chrome.downloads.resume(item.id)" in WORKER
    assert "chrome.downloads.cancel(item.id)" in WORKER
    assert "alarms" not in MANIFEST["permissions"]


def test_cookie_access_is_optional_and_origin_scoped():
    assert "cookies" in MANIFEST["optional_permissions"]
    assert "cookies" not in MANIFEST["permissions"]
    assert "cookieOrigins.includes(target.origin)" in WORKER
    assert "target.origin !== page.origin" in WORKER


def test_popup_uses_runtime_messages_and_opens_options():
    popup = (EXT / "popup" / "popup.js").read_text(encoding="utf-8")
    assert "chrome.runtime.sendMessage" in popup
    assert "chrome.runtime.openOptionsPage" in popup
    assert "Spoolix offline" in popup


def test_content_only_submits_trusted_clicks():
    content = (EXT / "content" / "capture_clicks.js").read_text(encoding="utf-8")
    assert "event.isTrusted" in content
    assert "current.url !== item.url" in content
    assert "document.cookie" not in content
    assert "sendNativeMessage" not in content
