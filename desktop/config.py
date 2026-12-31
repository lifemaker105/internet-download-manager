"""Startup options shared by both application modes."""
import sys
from dataclasses import dataclass, field
from pathlib import Path

from ipc import PORT
from utils.paths import database_path


def default_database() -> Path:
    root = (Path(sys.executable).parent if getattr(sys, "frozen", False)
            else Path(__file__).resolve().parents[1])
    return database_path(root)


@dataclass(frozen=True)
class RuntimeOptions:
    database: Path = field(default_factory=default_database)
    download_dir: Path = field(default_factory=lambda: Path.home() / "Downloads")
    port: int = PORT
    token_path: Path | None = None
