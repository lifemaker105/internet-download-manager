import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from core.models import DownloadSpec
from core.repository import Repository
from engine import RemoteIdentity, SegmentSnapshot


def legacy_database(path):
    db = sqlite3.connect(path, isolation_level=None)
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(Path(__file__).with_name("schema_v1.sql").read_text(encoding="utf-8"))
    db.execute("INSERT INTO schema_info VALUES('version','1')")
    db.executemany("""
        INSERT INTO downloads(id,url,filename,save_path,file_size,date_added,status,priority,
                              date_completed,error_message)
        VALUES(?, 'https://example.invalid/resource','history.bin','/out/history.bin',42,
               '2025-01-01',?, 'high', ?, ?)""",
        [("old", "completed", "2025-01-02", None), ("bad", "failed", None, "timeout")])
    db.execute("""INSERT INTO chunks(download_id,chunk_index,start_byte,end_byte)
                  VALUES('old',0,0,41)""")
    return db


async def test_migrates_live_wal_history_and_reopens_once(tmp_path):
    path = tmp_path / "v1.db"
    repo = Repository(path)
    with closing(legacy_database(path)) as db:
        await repo.open()
        try:
            backup, = tmp_path.glob("v1.db.*.bak")
            with closing(sqlite3.connect(backup)) as copy:
                assert copy.execute("SELECT count(*) FROM downloads").fetchone() == (2,)
                assert "part_path" not in {r[1] for r in copy.execute("PRAGMA table_info(downloads)")}
            old, bad = await repo.list()
            assert (old.id, old.path, old.part_path, old.size) == (
                "old", "/out/history.bin", "/out/history.bin.part", 42)
            assert (old.created_at, old.updated_at) == ("2025-01-01", "2025-01-02")
            assert (old.status, old.priority) == ("completed", 1)
            assert (bad.status, bad.error) == ("failed", "timeout")
            assert db.execute("SELECT download_id FROM chunks").fetchall() == [("old",)]
            assert db.execute("PRAGMA foreign_key_check").fetchall() == []
            assert db.execute("SELECT version FROM schema_migrations").fetchall() == [(2,)]
            assert db.execute("SELECT count(*) FROM downloads_fts WHERE downloads_fts MATCH 'history'").fetchone() == (2,)
            async with repo._connection() as conn:
                for pragma, value in [("journal_mode", "wal"), ("synchronous", 1), ("foreign_keys", 1)]:
                    assert (await conn.execute_fetchall(f"PRAGMA {pragma}"))[0][0] == value
            key = await repo.add(DownloadSpec("http://localhost/example", tmp_path / "new"))
        finally:
            await repo.close()
    await repo.open()
    try:
        assert (await repo.get(key)).status == "queued"
        assert list(tmp_path.glob("*.bak")) == [backup]
    finally:
        await repo.close()


async def test_migration_failure_rolls_back_ddl_and_data(tmp_path):
    path = tmp_path / "legacy.db"
    with closing(legacy_database(path)) as db:
        db.execute("CREATE TABLE host_limits(conflict TEXT)")
        with pytest.raises(sqlite3.OperationalError, match="already exists"):
            await Repository(path).open()
        assert "part_path" not in {r[1] for r in db.execute("PRAGMA table_info(downloads)")}
        assert db.execute("SELECT count(*) FROM downloads").fetchone() == (2,)
        assert not db.execute("PRAGMA table_info(segments)").fetchall()
        assert len(list(tmp_path.glob("*.bak"))) == 1


async def test_failed_checkpoint_preserves_previous_map_and_identity(tmp_path):
    repo = Repository(tmp_path / "jobs.db")
    await repo.open()
    try:
        key = await repo.add(DownloadSpec("http://localhost/file", tmp_path / "out"))
        await repo.transition(key, "downloading")
        old = RemoteIdentity("http://localhost/file", 20, '"safe"', None, True)
        await repo.checkpoint(key, [SegmentSnapshot(0, 0, 20, 4)], old)
        async with repo._connection() as db:
            await db.execute("""CREATE TRIGGER reject BEFORE INSERT ON segments
                              WHEN NEW.start > 0 BEGIN SELECT RAISE(ABORT, 'fault'); END""")
        with pytest.raises(sqlite3.IntegrityError):
            await repo.checkpoint(key, [SegmentSnapshot(0, 0, 10, 8),
                                        SegmentSnapshot(1, 10, 20, 10)], old)
        seg, = await repo.segments(key)
        assert (seg.durable_end, seg.end_exclusive) == (4, 20)
        assert (await repo.get(key)).etag == old.etag
    finally:
        await repo.close()
