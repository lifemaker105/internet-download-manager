"""Resolve per-user paths without moving prior databases, tokens or keys."""
from pathlib import Path


def data_path(name: str, *, previous: str | None = None) -> Path:
    home = Path.home()
    current = home / ".spoolix" / name
    old = home / ".idm" / (previous or name)
    return old if not current.exists() and old.exists() else current


def database_path(root: Path) -> Path:
    # Existing checkout installations used this path ahead of the per-user DB.
    legacy = root / "data" / "downloads.db"
    if legacy.is_file():
        return legacy
    return data_path("spoolix.db", previous="prism.db")
