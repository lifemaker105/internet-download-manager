"""Startup options shared by both application modes."""
from dataclasses import dataclass, field
from pathlib import Path

from ipc import PORT


def default_database() -> Path:
    legacy = Path(__file__).resolve().parents[1] / "data" / "downloads.db"
    return legacy if legacy.is_file() else Path.home() / ".idm" / "prism.db"


@dataclass(frozen=True)
class RuntimeOptions:
    database: Path = field(default_factory=default_database)
    download_dir: Path = field(default_factory=lambda: Path.home() / "Downloads")
    port: int = PORT
    token_path: Path | None = None
