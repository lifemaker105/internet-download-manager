import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("source", [ROOT / "main.py", *sorted((ROOT / "desktop").rglob("*.py"))],
                         ids=lambda p: str(p.relative_to(ROOT)))
def test_desktop_isolated_from_storage_and_engine(source):
    banned = {"engine", "sqlite3", "aiosqlite", "core.downloader", "core.assembler",
              "core.storage", "core.network", "core.repository", "server"}
    for node in ast.walk(ast.parse(source.read_text(encoding="utf-8-sig"))):
        if isinstance(node, ast.Import):
            names = [item.name for item in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [f"{node.module}.{item.name}" for item in node.names]
        else:
            continue
        for name in names:
            assert not any(name == mod or name.startswith(mod + ".") for mod in banned), (
                source, node.lineno, name)
