"""Shipped packages, launcher identity and compatibility with installed data."""
import ast
import importlib
import json
import re
import tomllib
from importlib.util import resolve_name
from pathlib import Path

from core.manager import CoreManager
from core.settings import Settings
from ipc.auth import TokenStore
from ipc.native_host import HOST_NAME
from utils.paths import database_path

ROOT = Path(__file__).resolve().parents[2]
PACKAGES = ("core", "desktop", "engine", "ipc", "utils")


def test_shipped_modules_import_and_obey_line_budget():
    for name in (*PACKAGES, "main"):
        assert importlib.import_module(name)
    sources = [ROOT / "main.py", *(ROOT / "scripts").glob("*.py")]
    for package in PACKAGES:
        for source in (ROOT / package).rglob("*.py"):
            sources.append(source)
            module = ".".join(source.relative_to(ROOT).with_suffix("").parts)
            importlib.import_module(module.removesuffix(".__init__"))
    dead = {"server", "ui", "bootstrap", "core.downloader", "core.network", "core.assembler",
            "core.storage", "desktop.downloader", "desktop.storage", "desktop.websocket",
            "desktop.credentials", "desktop.mime_types", "desktop.main", "utils.legacy_config",
            "utils.categoriser", "utils.scheduler", "utils.speed_tuning", "utils.clipboard_monitor",
            "utils.media_extractor"}
    for path in sources:
        code = path.read_text(encoding="utf-8-sig")
        assert len(code.splitlines()) <= 350, path
        for node in ast.walk(ast.parse(code)):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                module = resolve_name("." * node.level + (node.module or ""), path.parent.name)
                modules = [module, *(f"{module}.{alias.name}" for alias in node.names)]
            else:
                continue
            for module in modules:
                assert not any(module == old or module.startswith(old + ".") for old in dead), (
                    path, node.lineno, module)


def test_brand_and_native_identity():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["name"] == "spoolix"
    assert project["scripts"]["spoolix-native-host"] == "ipc.native_host:main"
    extension = ROOT / "extension"
    manifest = json.loads((extension / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["name"].startswith("Spoolix")
    worker = extension / manifest["background"]["service_worker"]
    assert HOST_NAME == "com.spoolix.native_host" and HOST_NAME in worker.read_text(encoding="utf-8")
    for source in [ROOT / "main.py", *(ROOT / "desktop").glob("*.py"), *extension.rglob("*")]:
        if source.suffix in {".html", ".js", ".json", ".py"}:
            assert not re.search(r"\b(Prism|IDM)\b", source.read_text(encoding="utf-8")), source


async def test_previous_installation_reuses_history_token_and_preferences(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path))
    assert database_path(tmp_path) == tmp_path / ".spoolix" / "spoolix.db"
    prior = tmp_path / ".idm" / "prism.db"
    prior.parent.mkdir()
    token = TokenStore(prior.parent / "ipc.token").load_or_create()
    assert TokenStore().load() == token
    manager = CoreManager(prior)
    await manager.start()
    try:
        async with manager.repository._connection(write=True) as db:
            await db.execute("INSERT INTO settings VALUES('prism.v2', ?)",
                             (json.dumps({"max_active": 9, "speed_kib": 10}),))
    finally:
        await manager.stop()
    assert database_path(tmp_path) == prior
    manager = CoreManager(database_path(tmp_path))
    await manager.start()
    try:
        assert manager.settings == Settings(max_active=9, speed_kib=10)
        await manager.save_settings(Settings(max_active=4))
    finally:
        await manager.stop()
    await manager.start()
    try:
        assert manager.settings == Settings(max_active=4)
    finally:
        await manager.stop()
    legacy = tmp_path / "data" / "downloads.db"
    legacy.parent.mkdir()
    legacy.touch()
    assert database_path(tmp_path) == legacy and prior.is_file()
