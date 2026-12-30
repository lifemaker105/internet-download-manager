"""Add v2 fields in place so v1 rowids, FTS triggers and child FKs survive."""
from datetime import datetime, timezone
from pathlib import Path

import aiosqlite

_FIELDS = {
    "path": "TEXT NOT NULL DEFAULT ''",
    "part_path": "TEXT NOT NULL DEFAULT ''",
    "final_url": "TEXT",
    "size": "INTEGER",
    "etag": "TEXT",
    "last_modified": "TEXT",
    "created_at": "TEXT NOT NULL DEFAULT ''",
    "updated_at": "TEXT NOT NULL DEFAULT ''",
    "error": "TEXT",
    "protocol": "TEXT NOT NULL DEFAULT 'http'",
    "max_connections": "INTEGER NOT NULL DEFAULT 4",
    "not_before": "REAL NOT NULL DEFAULT 0",
    "expected_sha256": "TEXT",
    "sha256": "TEXT",
    "overwrite": "INTEGER NOT NULL DEFAULT 0",
    "request_headers": "TEXT",
}

_TABLES = (
    """CREATE TABLE segments (
        id TEXT PRIMARY KEY, download_id TEXT NOT NULL REFERENCES downloads(id),
        segment_id INTEGER NOT NULL, start INTEGER NOT NULL, end_exclusive INTEGER NOT NULL,
        durable_end INTEGER NOT NULL, lease_epoch INTEGER NOT NULL,
        CHECK (0 <= start AND start <= durable_end AND durable_end <= end_exclusive),
        UNIQUE(download_id, start))""",
    """CREATE TABLE host_limits (
        host TEXT PRIMARY KEY, max_connections INTEGER NOT NULL CHECK(max_connections > 0),
        cooldown_until REAL NOT NULL, updated_at TEXT NOT NULL)""",
    "CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)",
    "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY)",
    "INSERT INTO schema_migrations(version) VALUES (2)",
)


async def _backup(db: aiosqlite.Connection, path: Path) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = path.with_name(f"{path.name}.{stamp}.bak")
    target.touch(mode=0o600, exist_ok=False)
    # SQLite's online backup includes committed WAL pages, unlike a file copy.
    async with aiosqlite.connect(target) as copy:
        await db.backup(copy)


async def _upgrade(db: aiosqlite.Connection) -> None:
    for name, definition in _FIELDS.items():
        await db.execute(f"ALTER TABLE downloads ADD COLUMN {name} {definition}")
    # v1 chunks are separate files, never proof of durable offsets in a v2 part.
    await db.execute("""
        UPDATE downloads SET
            path=save_path, part_path=save_path || '.part',
            size=CASE WHEN file_size >= 0 THEN file_size END,
            created_at=date_added, updated_at=COALESCE(date_completed, date_added),
            error=error_message,
            expected_sha256=CASE WHEN length(hash_expected)=64 THEN hash_expected END,
            sha256=CASE WHEN length(hash_actual)=64 THEN hash_actual END,
            status=CASE status WHEN 'merging' THEN 'downloading'
                               WHEN 'verifying' THEN 'downloading'
                               WHEN 'seeding' THEN 'completed' ELSE status END,
            protocol=CASE WHEN url LIKE 'ftp://%' THEN 'ftp'
                          WHEN url LIKE 'magnet:%' OR url LIKE '%.torrent' THEN 'torrent'
                          WHEN url LIKE '%.m3u8%' THEN 'hls' ELSE 'http' END
    """)


async def migrate(db: aiosqlite.Connection, path: Path) -> bool:
    """Return whether downloads still has v1's required insert columns."""
    columns = {r[1] for r in await db.execute_fetchall("PRAGMA table_info(downloads)")}
    legacy = "save_path" in columns
    if legacy and "part_path" not in columns:
        await _backup(db, path)

    await db.execute("PRAGMA journal_mode=WAL")
    await db.execute("PRAGMA synchronous=NORMAL")
    await db.execute("PRAGMA foreign_keys=ON")
    await db.execute("BEGIN IMMEDIATE")
    try:
        tables = {r[0] for r in await db.execute_fetchall(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        if "schema_migrations" in tables:
            versions = await db.execute_fetchall("SELECT MAX(version) FROM schema_migrations")
            if versions[0][0] == 2:
                await db.commit()
                return legacy
            if versions[0][0] not in (1, None):
                raise ValueError("Unsupported schema version")
        if legacy:
            await _upgrade(db)
        else:
            fields = ", ".join(f"{k} {v}" for k, v in _FIELDS.items())
            await db.execute(f"""CREATE TABLE downloads (
                id TEXT PRIMARY KEY, url TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'queued',
                priority INTEGER NOT NULL DEFAULT 0, category TEXT NOT NULL DEFAULT 'Other',
                {fields})""")
        # executescript would silently commit the DDL before the copy finished.
        for statement in _TABLES:
            await db.execute(statement)
        await db.commit()
    except BaseException:
        await db.rollback()
        raise
    return legacy
