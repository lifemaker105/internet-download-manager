import asyncio
import os
import threading
from importlib.util import find_spec

import pytest

os.environ["QT_QPA_PLATFORM"] = "offscreen"
if find_spec("PyQt6") is None:
    pytest.skip("PyQt6 unavailable", allow_module_level=True)

from PyQt6.QtWidgets import QApplication, QSystemTrayIcon

from core.manager import CoreManager
from core.models import CoreEvent, DownloadRecord, DownloadSpec
from core.settings import Settings
from desktop.bridge import DesktopBridge
from desktop.config import RuntimeOptions
from desktop.dialogs import AddDownloadDialog, RefreshUrlDialog, SettingsDialog
from desktop.main_window import MainWindow
from desktop.models import DownloadModel
from testserver.app import serve
from testserver.scenarios import BLOCK, Scenario


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def test_ordered_deltas_and_durable_history(app):
    model = DownloadModel()
    job = DownloadRecord("id", "url", "output", "part", "", "", status="paused", size=100)
    model.load([job], {"id": 40})
    assert model.index(0, 2).data() == "40%"
    model.update_batch([
        CoreEvent(1, "state_changed", "id", "", {"status": "queued"}),
        CoreEvent(2, "state_changed", "id", "", {"status": "downloading"}),
        CoreEvent(3, "progress", "id", "", dict(total_bytes=100, durable_bytes=75, speed_bps=2048)),
        CoreEvent(2, "state_changed", "id", "", {"status": "paused"}),
    ])
    assert [model.index(0, i).data() for i in (2, 3, 4)] == ["75%", "2.0 KiB/s", "Downloading"]
    model.update_batch([CoreEvent(4, "error", "id", "", {"restarting": True})])
    assert model.rows[0].durable == 0
    model.update_batch([CoreEvent(5, "completed", "id", "", {"size": 90, "sha256": "abc"})])
    assert model.rows[0].record.sha256 == "abc"
    assert model.index(0, 2).data() == "100%" and model.index(0, 3).data() == "—"


def test_offscreen_window_and_forms(app, tmp_path):
    bridge = DesktopBridge(RuntimeOptions())
    window = MainWindow(bridge, tray=False)
    assert window.windowTitle() == "Spoolix · Download manager"
    window.show()
    bridge.preferences.emit(Settings(str(tmp_path)))
    bridge.ready.emit("local")
    dialog = AddDownloadDialog(tmp_path, window)
    dialog.show()
    app.processEvents()
    dialog.url.setText("https://example.invalid/file")
    dialog.headers.setPlainText("X-Session: example")
    dialog.referer.setText("https://example.invalid/")
    dialog.category.setCurrentText("Video")
    dialog.priority.setValue(7)
    dialog.accept()
    assert dialog.value == DownloadSpec(dialog.url.text(), tmp_path / "file", 7, "Video",
                                        {"X-Session": "example", "Referer": dialog.referer.text()})
    dialog.filename.setText("../invalid")
    with pytest.raises(ValueError):
        dialog.build()
    prefs = SettingsDialog(window.settings, window)
    prefs.speed.setValue(900)
    assert prefs.build() == Settings(str(tmp_path), speed_kib=900)
    refresh = RefreshUrlDialog(window)
    refresh.url.setText("https://example.invalid/new")
    assert refresh.build() == refresh.url.text()
    job = DownloadRecord("id", "url", "file", "part", "", "", category="Video",
                         status="failed", error="url_expired")
    bridge.snapshot.emit([job], {})
    window.nav.setCurrentRow(1)
    assert window.filtered.rowCount() == 0
    window.nav.setCurrentRow(5)
    assert window.filtered.rowCount() == 1
    window.table.selectRow(0)
    assert window.buttons["refresh_url"].isEnabled()
    assert not window.buttons["pause"].isEnabled()
    assert not window.grab().isNull()
    window.close()


async def test_live_bridge_ordered_commands_and_shutdown(app, tmp_path, monkeypatch):
    options = RuntimeOptions(tmp_path / "db", tmp_path, 0, tmp_path / "token")
    bridge = DesktopBridge(options)
    window = MainWindow(bridge, tray=False)
    assert window.windowTitle() == "Spoolix · Download manager"
    errors, stopped, events = [], [], []
    bridge.error.connect(errors.append)
    bridge.fatal.connect(errors.append)
    bridge.stopped.connect(lambda: stopped.append(True))
    bridge.changes.connect(lambda batch, _: events.extend(batch))
    gate = threading.Event()
    original = CoreManager.command

    async def hold_pause(manager, key, command):
        assert threading.current_thread() is not threading.main_thread()
        if command == "pause":
            async with asyncio.timeout(2):
                while not gate.is_set():
                    await asyncio.sleep(0.005)
        return await original(manager, key, command)

    monkeypatch.setattr(CoreManager, "command", hold_pause)

    async def until(predicate):
        async with asyncio.timeout(4):
            while not predicate():
                app.processEvents()
                assert not errors
                await asyncio.sleep(0.005)

    case = Scenario(hold_after=16 * BLOCK)
    async with serve(case) as url:
        bridge.start()
        try:
            await until(window.add_button.isEnabled)
            rows = window.model.rows
            path = tmp_path / "file"
            key = await asyncio.wrap_future(bridge.add(DownloadSpec(url, path, max_connections=1)))
            await until(lambda: rows and rows[0].durable > 0)
            assert rows[0].record.status == "downloading"
            pause = bridge.command(key, "pause")
            assert not pause.done()
            gate.set()
            await asyncio.wrap_future(pause)
            await until(lambda: rows[0].record.status == "paused")
            case.release.set()
            case.failures.append(403)
            await asyncio.wrap_future(bridge.command(key, "resume"))
            await until(lambda: rows[0].record.error == "url_expired")
            await asyncio.wrap_future(bridge.refresh_url(key, url + "?fresh"))
            await until(lambda: rows[0].record.status == "completed")
            assert rows[0].record.url.endswith("?fresh")
            assert rows[0].percent == 100 and path.read_bytes() == case.data
            assert [event.seq for event in events] == list(range(1, len(events) + 1))
            await asyncio.wrap_future(bridge.save_settings(Settings(str(tmp_path), 4, 1)))
            await until(lambda: window.settings.max_active == 4)
        finally:
            gate.set()
            bridge.shutdown()
            await asyncio.to_thread(bridge.join, 4)
            app.processEvents()
            window.close()
        assert stopped and not errors


def test_tray_status_and_window_toggle(app, monkeypatch):
    monkeypatch.setattr(QSystemTrayIcon, "isSystemTrayAvailable", lambda: True)
    bridge = DesktopBridge(RuntimeOptions())
    window = MainWindow(bridge)
    window.show()
    bridge.snapshot.emit([DownloadRecord("id", "url", "file", "part", "", "",
                                        status="downloading")], {})
    assert "1 active" in window.tray.toolTip()
    assert window.tray.toolTip().startswith("Spoolix")
    window.close()
    assert not window.isVisible()
    window.tray.toggle()
    assert window.isVisible()
    window.tray.hide()
    window.close()


def test_spin_controls_render_and_step_offscreen(app, tmp_path):
    from PyQt6.QtCore import Qt
    from PyQt6.QtTest import QTest

    add = AddDownloadDialog(tmp_path)
    settings = SettingsDialog(Settings(str(tmp_path)))
    for dialog, boxes in [(add, [add.priority]),
                          (settings, [settings.active, settings.per_host, settings.speed])]:
        dialog.show()
        app.processEvents()
        assert dialog.grab().save(str(tmp_path / (dialog.windowTitle() + ".png")))
        for box in boxes:
            before = box.value()
            for button, symbol, expected in [(box.plus, "+", before + 1), (box.minus, "−", before)]:
                assert button.isVisible() and button.text() == symbol
                # Inspect the interior, excluding borders. Blank styled buttons have no ink.
                image = button.grab().toImage()
                ink = [image.pixelColor(x, y).lightness()
                       for x in range(image.width() // 4, 3 * image.width() // 4)
                       for y in range(image.height() // 4, 3 * image.height() // 4)]
                assert max(ink) - min(ink) > 50
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                assert box.value() == expected
        dialog.close()
