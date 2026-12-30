"""Compatibility helpers for existing config.json consumers, separate from v2 settings."""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Optional

DEFAULT_DOWNLOAD_ROOT = str(Path.home() / "Downloads")
DEFAULT_CONFIG_TEMPLATE: dict[str, Any] = {
    "general": {
        "download_directory": DEFAULT_DOWNLOAD_ROOT,
        "max_concurrent_downloads": 4,
        "default_chunks": 5,
        "auto_start_downloads": True,
        "minimize_to_tray": True,
        "close_button_behavior": "minimize_to_tray",
        "start_minimized": False,
        "start_with_system": False,
        "language": "en",
        "theme": "dark",
        "confirm_on_exit": True,
        "sound_on_complete": True,
        "show_notifications": True,
    },
    "network": {
        "bandwidth_limit_kbps": 0,
        "per_download_bandwidth_kbps": 0,
        "auto_apply_stable_limits_on_startup": False,
        "connection_timeout_seconds": 30,
        "read_timeout_seconds": 60,
        "max_retries": 5,
        "retry_base_delay_seconds": 3,
        "retry_max_delay_seconds": 120,
        "user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        ),
        "proxy": {
            "enabled": False,
            "type": "http",
            "host": "",
            "port": 0,
            "username": "",
            "password": "",
            "use_for_all": True,
        },
        "ipv6_enabled": True,
        "verify_ssl": True,
    },
    "scheduler": {
        "enabled": False,
        "start_time": "02:00",
        "end_time": "06:00",
        "days": ["mon", "tue", "wed", "thu", "fri", "sat", "sun"],
        "action_after_complete": "none",
    },
    "categories": {
        "Video": [".mp4", ".mkv", ".avi", ".mov", ".wmv", ".flv", ".webm",
                  ".m4v", ".3gp", ".ts", ".m2ts"],
        "Audio": [".mp3", ".flac", ".wav", ".aac", ".ogg", ".wma", ".m4a",
                  ".opus", ".aiff"],
        "Image": [".jpg", ".jpeg", ".png", ".gif", ".bmp", ".svg", ".webp",
                  ".ico", ".tiff", ".heic", ".avif"],
        "Document": [".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt",
                     ".pptx", ".txt", ".csv", ".rtf", ".odt", ".epub"],
        "Software": [".exe", ".msi", ".dmg", ".deb", ".rpm", ".apk",
                     ".AppImage", ".snap"],
        "Archive": [".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz",
                    ".zst"],
        "Other": [],
    },
    "server": {
        "enabled": True,
        "host": "127.0.0.1",
        "port": 6800,
        "auth_token": "",
        "require_auth_token": True,
        "rate_limit": {
            "requests_per_second": 10.0,
            "burst_size": 20,
        },
        "cors_origins": [
            "http://localhost",
            "chrome-extension://*",
            "moz-extension://*",
        ],
    },
    "logging": {
        "console_level": "INFO",
        "file_level": "DEBUG",
    },
    "clipboard": {
        "monitor_enabled": False,
        "auto_capture_threshold_mb": 5,
        "supported_protocols": ["http", "https", "ftp", "magnet"],
        "exclude_patterns": [],
    },
    "file_conflicts": {
        "default_action": "rename",
        "rename_pattern": "{name} ({n}){ext}",
    },
    "advanced": {
        "dynamic_chunk_adjustment": True,
        "min_chunk_size_bytes": 262_144,
        "max_chunk_size_bytes": 52_428_800,
        "parallel_chunk_min_file_size_mb": 100,
        "speed_sample_interval_ms": 500,
        "history_retention_days": 90,
        "max_speed_history_points": 120,
        "chunk_buffer_size_bytes": 65_536,
        "chunk_prefetch_buffers": 2,
        "first_byte_timeout_seconds": 15,
        "hash_verify_on_complete": True,
        "hash_algorithm": "sha256",
        "temp_directory": "",
    },
}


def _copy_config_value(value: Any) -> Any:
    """Recursively copy config-compatible container values."""
    if isinstance(value, dict):
        return {key: _copy_config_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_copy_config_value(item) for item in value]
    return value


def get_default_config() -> dict[str, Any]:
    """
    Return the full default configuration dictionary.

    This is used as a fallback when config.json is missing keys (forward
    compatibility) or when the file does not exist at all.
    """
    return _copy_config_value(DEFAULT_CONFIG_TEMPLATE)


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """
    Recursively merge *override* into *base*.

    • Dict values are merged recursively.
    • All other types in *override* take precedence.
    • Keys in *base* not present in *override* are preserved.

    Returns:
        A new merged dictionary (inputs are not mutated).
    """
    result: dict[str, Any] = {}
    for key, value in base.items():
        if key in override:
            override_value = override[key]
            if isinstance(value, dict) and isinstance(override_value, dict):
                result[key] = deep_merge(value, override_value)
            else:
                result[key] = _copy_config_value(override_value)
        else:
            result[key] = _copy_config_value(value)

    for key, value in override.items():
        if key not in base:
            result[key] = _copy_config_value(value)
    return result


def _load_user_config(
    config_path: Path,
    defaults: dict[str, Any],
    log: logging.Logger,
) -> dict[str, Any]:
    """Load raw user config from disk or materialize defaults when absent."""
    if not config_path.exists():
        log.warning("Config not found at %s — writing defaults", config_path)
        save_config(config_path, defaults)
        return {}

    try:
        with open(config_path, "r", encoding="utf-8") as fh:
            loaded = json.load(fh)
    except (json.JSONDecodeError, OSError) as exc:
        log.error("Failed to parse config file: %s — using defaults", exc)
        return {}

    if isinstance(loaded, dict):
        return loaded

    log.error("Config root is not an object — using defaults")
    return {}



def load_config(config_path: Path) -> dict[str, Any]:
    defaults = get_default_config()
    raw = _load_user_config(config_path, defaults, logging.getLogger("idm.config"))
    return deep_merge(defaults, raw)


def get_theme_stylesheet(theme: str) -> str:
    background, text = ("#ffffff", "#1f2328") if theme == "light" else ("#0d1117", "#e6edf3")
    return (f"QWidget {{ background-color: {background}; color: {text}; }}"
            "QPushButton { padding: 6px 12px; border: 1px solid #57606a; border-radius: 6px; }"
            "QPushButton:hover { background-color: #0969da; color: #ffffff; }")


def save_config(config_path: Path, config: dict[str, Any]) -> None:
    """
    Atomically write *config* to *config_path*.

    Uses write-to-temp-then-rename to avoid corrupt files on crash.
    """
    log = logging.getLogger("idm.config")
    config_path.parent.mkdir(parents=True, exist_ok=True)

    tmp_fd, tmp_path = tempfile.mkstemp(
        dir=config_path.parent, suffix=".tmp", prefix=".config_"
    )
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8") as fh:
            json.dump(config, fh, indent=4, ensure_ascii=False)
        # On Windows, os.replace is atomic if same volume
        os.replace(tmp_path, config_path)
        log.debug("Configuration saved to %s", config_path)
    except OSError:
        log.exception("Failed to save config")
        # Clean up temp file if rename failed
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise


class BatchedConfigSaver:
    """Debounce repeated config writes and persist only the latest snapshot."""

    def __init__(
        self,
        config_path: Path,
        save_fn: Callable[[Path, dict[str, Any]], None] = save_config,
        debounce_seconds: float = 0.8,
    ) -> None:
        self._config_path = config_path
        self._save_fn = save_fn
        self._debounce_seconds = max(0.0, float(debounce_seconds))
        self._lock = threading.Lock()
        self._pending_snapshot: Optional[dict[str, Any]] = None
        self._timer: Optional[threading.Timer] = None
        self._log = logging.getLogger("idm.config")

    def schedule(self, config: dict[str, Any]) -> None:
        """Queue a debounced save using a safe snapshot of current config."""
        snapshot = _copy_config_value(config)
        with self._lock:
            self._pending_snapshot = snapshot
            if self._timer is not None:
                self._timer.cancel()

            self._timer = threading.Timer(self._debounce_seconds, self._flush_from_timer)
            self._timer.daemon = True
            self._timer.start()

    def flush(self) -> None:
        """Immediately persist any pending snapshot."""
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            snapshot = self._pending_snapshot
            self._pending_snapshot = None

        if snapshot is not None:
            self._save_fn(self._config_path, snapshot)

    def _flush_from_timer(self) -> None:
        with self._lock:
            snapshot = self._pending_snapshot
            self._pending_snapshot = None
            self._timer = None

        if snapshot is None:
            return

        try:
            self._save_fn(self._config_path, snapshot)
        except Exception:
            self._log.exception("Failed to persist debounced config snapshot")
