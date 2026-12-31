-- ╔══════════════════════════════════════════════════════════════════════╗
-- ║  Schema v1 — Initial                                               ║
-- ╚══════════════════════════════════════════════════════════════════════╝

-- Metadata table for tracking schema version
CREATE TABLE IF NOT EXISTS schema_info (
    key     TEXT PRIMARY KEY,
    value   TEXT NOT NULL
);

-- ── Downloads ──────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS downloads (
    id                TEXT    PRIMARY KEY,
    url               TEXT    NOT NULL,
    filename          TEXT    NOT NULL,
    save_path         TEXT    NOT NULL,
    file_size         INTEGER NOT NULL DEFAULT -1,
    downloaded_bytes  INTEGER NOT NULL DEFAULT 0,
    status            TEXT    NOT NULL DEFAULT 'queued',
    priority          TEXT    NOT NULL DEFAULT 'normal',
    category          TEXT    NOT NULL DEFAULT 'Other',
    chunks_count      INTEGER NOT NULL DEFAULT 0,
    date_added        TEXT    NOT NULL,
    date_completed    TEXT,
    average_speed     REAL    NOT NULL DEFAULT 0.0,
    hash_expected     TEXT,
    hash_actual       TEXT,
    hash_verified     INTEGER NOT NULL DEFAULT 0,
    referer           TEXT,
    cookies           TEXT,
    user_agent        TEXT,
    proxy_config      TEXT,
    error_message     TEXT,
    retry_count       INTEGER NOT NULL DEFAULT 0,
    resume_supported  INTEGER NOT NULL DEFAULT 0,
    metadata_json     TEXT
);

-- Indexes for common query patterns
CREATE INDEX IF NOT EXISTS idx_downloads_status
    ON downloads(status);
CREATE INDEX IF NOT EXISTS idx_downloads_priority
    ON downloads(priority);
CREATE INDEX IF NOT EXISTS idx_downloads_date_added
    ON downloads(date_added);
CREATE INDEX IF NOT EXISTS idx_downloads_category
    ON downloads(category);

-- Full-text index for scalable history search.
CREATE VIRTUAL TABLE IF NOT EXISTS downloads_fts USING fts5(
    filename,
    url,
    category,
    content='downloads',
    content_rowid='rowid'
);

CREATE TRIGGER IF NOT EXISTS downloads_ai AFTER INSERT ON downloads BEGIN
    INSERT INTO downloads_fts(rowid, filename, url, category)
    VALUES (new.rowid, new.filename, new.url, new.category);
END;

CREATE TRIGGER IF NOT EXISTS downloads_ad AFTER DELETE ON downloads BEGIN
    INSERT INTO downloads_fts(downloads_fts, rowid, filename, url, category)
    VALUES('delete', old.rowid, old.filename, old.url, old.category);
END;

CREATE TRIGGER IF NOT EXISTS downloads_au AFTER UPDATE ON downloads BEGIN
    INSERT INTO downloads_fts(downloads_fts, rowid, filename, url, category)
    VALUES('delete', old.rowid, old.filename, old.url, old.category);
    INSERT INTO downloads_fts(rowid, filename, url, category)
    VALUES (new.rowid, new.filename, new.url, new.category);
END;

-- ── Chunks ─────────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS chunks (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    download_id      TEXT    NOT NULL REFERENCES downloads(id) ON DELETE CASCADE,
    chunk_index      INTEGER NOT NULL,
    start_byte       INTEGER NOT NULL,
    end_byte         INTEGER NOT NULL,
    downloaded_bytes INTEGER NOT NULL DEFAULT 0,
    status           TEXT    NOT NULL DEFAULT 'pending',
    temp_file        TEXT    NOT NULL DEFAULT '',
    error_message    TEXT,
    UNIQUE(download_id, chunk_index)
);

CREATE INDEX IF NOT EXISTS idx_chunks_download_id
    ON chunks(download_id);

-- ── Speed History ──────────────────────────────────────────────────────
-- Stores periodic speed samples for the real-time graph.
-- Old entries are pruned automatically by the manager.
CREATE TABLE IF NOT EXISTS speed_history (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    download_id           TEXT    NOT NULL REFERENCES downloads(id) ON DELETE CASCADE,
    timestamp             TEXT    NOT NULL,
    speed_bytes_per_sec   REAL    NOT NULL DEFAULT 0.0,
    downloaded_bytes      INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_speed_history_download_id
    ON speed_history(download_id);
CREATE INDEX IF NOT EXISTS idx_speed_history_timestamp
    ON speed_history(timestamp);

-- ── Daily Statistics ───────────────────────────────────────────────────
-- Aggregated per-day totals used by the statistics dashboard.
CREATE TABLE IF NOT EXISTS daily_stats (
    date             TEXT    PRIMARY KEY,
    total_bytes      INTEGER NOT NULL DEFAULT 0,
    total_downloads  INTEGER NOT NULL DEFAULT 0,
    average_speed    REAL    NOT NULL DEFAULT 0.0
);
