"""One serialized SQLite connection. Commands and whole checkpoint maps commit atomically."""
from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, fields
from pathlib import Path
from uuid import uuid4

import aiosqlite

from engine import HostPolicy, RemoteIdentity, SegmentPool, SegmentSnapshot
from utils.credentials import decrypt_secret, encrypt_secret

from .migrations import migrate
from .models import DownloadRecord, DownloadSpec, SegmentRecord, timestamp
from .settings import Settings
from .state import Status, validate_transition

_COLUMNS = ", ".join(f.name for f in fields(DownloadRecord))
_PRIORITY = {"high": 1, "normal": 0, "low": -1}


def _record(row: aiosqlite.Row) -> DownloadRecord:
    values = dict(row)
    priority = values["priority"]
    values["priority"] = int(_PRIORITY.get(priority, priority))
    values["overwrite"] = bool(values["overwrite"])
    return DownloadRecord(**values)


def _encrypt(headers: Mapping[str, str]) -> str | None:
    if not headers:
        return None
    token = encrypt_secret(json.dumps(dict(headers)))
    if not token:
        raise RuntimeError("Cannot securely store request headers")
    return token


class Repository:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._db: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    async def open(self) -> None:
        async with self._lock:
            if self._db is not None:
                return
            self.path.parent.mkdir(parents=True, exist_ok=True)
            db = await aiosqlite.connect(self.path, isolation_level=None)
            db.row_factory = aiosqlite.Row
            try:
                self._legacy = await migrate(db, self.path)
            except BaseException:
                await db.close()
                raise
            self._db = db

    async def close(self) -> None:
        async with self._lock:
            if self._db:
                await self._db.close()
                self._db = None

    @asynccontextmanager
    async def _connection(self, *, write=False):
        async with self._lock:
            db = self._db
            if db is None:
                raise RuntimeError("Repository is closed")
            if not write:
                yield db
                return
            try:
                await db.execute("BEGIN IMMEDIATE")
                yield db
                await db.commit()
            except BaseException:
                await db.rollback()
                raise

    async def add(self, spec: DownloadSpec) -> str:
        mode = spec.mode()
        path = str(Path(spec.path).absolute())
        identifier, now = uuid4().hex, timestamp()
        data = dict(id=identifier, url=spec.url, path=path, part_path=path + ".part",
                    priority=spec.priority, category=spec.category, protocol=mode,
                    max_connections=spec.max_connections, not_before=spec.not_before,
                    expected_sha256=spec.expected_sha256, overwrite=spec.overwrite,
                    created_at=now, updated_at=now)
        async with self._connection(write=True) as db:
            if self._legacy:
                data.update(filename=Path(path).name, save_path=path, date_added=now)
            data["request_headers"] = await asyncio.to_thread(_encrypt, spec.headers)
            # Two jobs must never write or resume from each other's checkpoint file.
            if await db.execute_fetchall("""
                SELECT 1 FROM downloads WHERE status NOT IN ('completed','cancelled')
                AND (path IN (?,?) OR part_path IN (?,?))""", (path, path + ".part") * 2):
                raise ValueError("Destination already in use")
            columns = ", ".join(data)
            values = ", ".join("?" for _ in data)
            await db.execute(f"INSERT INTO downloads ({columns}) VALUES ({values})",
                             tuple(data.values()))
        return identifier

    async def list(self, status: Status | None = None) -> list[DownloadRecord]:
        query = f"SELECT {_COLUMNS} FROM downloads"
        if status is not None:
            query += " WHERE status=?"
        async with self._connection() as db:
            rows = await db.execute_fetchall(query + " ORDER BY created_at, rowid",
                                             (status,) if status is not None else ())
        return [_record(row) for row in rows]

    @staticmethod
    async def _get(db: aiosqlite.Connection, job_id: str) -> DownloadRecord:
        rows = await db.execute_fetchall(f"SELECT {_COLUMNS} FROM downloads WHERE id=?", (job_id,))
        if not rows:
            raise KeyError(job_id)
        return _record(rows[0])

    async def get(self, job_id: str) -> DownloadRecord:
        async with self._connection() as db:
            return await self._get(db, job_id)

    async def headers(self, job_id: str) -> dict[str, str]:
        async with self._connection() as db:
            rows = await db.execute_fetchall(
                "SELECT request_headers FROM downloads WHERE id=?", (job_id,))
            if not rows[0][0]:
                return {}
            raw = await asyncio.to_thread(decrypt_secret, rows[0][0])
            if not raw:
                raise RuntimeError("Cannot decrypt request headers")
            return json.loads(raw)

    async def transition(self, job_id: str, status: Status, *, error: str | None = None,
                         new_url: str | None = None, headers: Mapping[str, str] | None = None,
                         size: int | None = None) -> DownloadRecord:
        async with self._connection(write=True) as db:
            old = await self._get(db, job_id)
            validate_transition(old.status, status)
            if new_url is not None:
                if old.error != "url_expired" or status != "queued":
                    raise ValueError("Only an expired URL can be refreshed")
                await db.execute("UPDATE downloads SET url=?,final_url=NULL WHERE id=?",
                                 (new_url, job_id))
                if headers is not None:
                    token = await asyncio.to_thread(_encrypt, headers)
                    await db.execute("UPDATE downloads SET request_headers=? WHERE id=?",
                                     (token, job_id))
            await db.execute("""
                UPDATE downloads SET status=?,error=?,updated_at=?,size=COALESCE(?,size),
                    sha256=CASE WHEN ?='downloading' THEN NULL ELSE sha256 END WHERE id=?""",
                (status, error, timestamp(), size, status, job_id))
            return await self._get(db, job_id)

    async def verified(self, job_id: str, digest: str) -> None:
        """Record the verified bytes before the filesystem publication point."""
        async with self._connection(write=True) as db:
            cursor = await db.execute("""
                UPDATE downloads SET sha256=?,updated_at=? WHERE id=? AND status='verifying'
            """, (digest, timestamp(), job_id))
            if not cursor.rowcount:
                raise ValueError("Job is not verifying")

    async def recover(self) -> list[DownloadRecord]:
        async with self._connection(write=True) as db:
            rows = await db.execute_fetchall(
                f"SELECT {_COLUMNS} FROM downloads WHERE status IN ('downloading','verifying')")
            jobs = [_record(row) for row in rows]
            for job in jobs:
                validate_transition(job.status, "queued", recovery=True)
            await db.execute("""UPDATE downloads SET status='queued',updated_at=?,error=NULL
                                WHERE status IN ('downloading','verifying')""", (timestamp(),))
            return jobs

    async def segments(self, job_id: str) -> list[SegmentRecord]:
        async with self._connection() as db:
            rows = await db.execute_fetchall("""
                SELECT segment_id AS id, download_id, start, end_exclusive, durable_end, lease_epoch
                FROM segments WHERE download_id=? ORDER BY start""", (job_id,))
        return [SegmentRecord(**row) for row in rows]

    async def checkpoint(self, job_id: str, snapshots: Sequence[SegmentSnapshot],
                         identity: RemoteIdentity | None) -> None:
        if snapshots:
            SegmentPool(list(snapshots))  # Validate map coverage, cursor bounds and unique IDs.
            if identity is None or max(s.end_exclusive for s in snapshots) != identity.size:
                raise ValueError("Invalid checkpoint size")
        async with self._connection(write=True) as db:
            if (await self._get(db, job_id)).status != "downloading":
                raise ValueError("Checkpoint outside active download")
            epochs = await db.execute_fetchall(
                "SELECT COALESCE(MAX(lease_epoch),0)+1 FROM segments WHERE download_id=?", (job_id,))
            await db.execute("DELETE FROM segments WHERE download_id=?", (job_id,))
            await db.executemany("""
                INSERT INTO segments(id,download_id,segment_id,start,end_exclusive,durable_end,lease_epoch)
                VALUES(?,?,?,?,?,?,?)""", [
                    (f"{job_id}:{s.id}", job_id, s.id, s.start, s.end_exclusive,
                     s.durable_end, epochs[0][0]) for s in snapshots])
            await db.execute("""
                UPDATE downloads SET final_url=?,size=?,etag=?,last_modified=?,updated_at=?
                WHERE id=?""", (identity.url if identity else None, identity.size if identity else None,
                                identity.etag if identity else None,
                                identity.last_modified if identity else None, timestamp(), job_id))

    async def host_policies(self) -> list[HostPolicy]:
        async with self._connection() as db:
            rows = await db.execute_fetchall(
                "SELECT host,max_connections,cooldown_until FROM host_limits")
        return [HostPolicy(*r) for r in rows]

    async def save_host_policy(self, policy: HostPolicy) -> None:
        async with self._connection(write=True) as db:
            await db.execute("""
                INSERT INTO host_limits(host,max_connections,cooldown_until,updated_at)
                VALUES(?,?,?,?) ON CONFLICT(host) DO UPDATE SET
                max_connections=excluded.max_connections, cooldown_until=excluded.cooldown_until,
                updated_at=excluded.updated_at""",
                (policy.host, policy.max_connections, policy.cooldown_until, timestamp()))

    async def load_settings(self, defaults: Settings) -> Settings:
        async with self._connection() as db:
            rows = await db.execute_fetchall("""
                SELECT value FROM settings WHERE key IN ('spoolix.v2', 'prism.v2')
                ORDER BY key='spoolix.v2' DESC LIMIT 1""")
        return Settings(**json.loads(rows[0][0])) if rows else defaults

    async def save_settings(self, settings: Settings) -> None:
        async with self._connection(write=True) as db:
            await db.execute("""
                INSERT INTO settings(key,value) VALUES('spoolix.v2',?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                (json.dumps(asdict(settings)),))

    async def durable_bytes(self) -> dict[str, int]:
        async with self._connection() as db:
            rows = await db.execute_fetchall("""
                SELECT download_id, SUM(durable_end-start) FROM segments GROUP BY download_id""")
        return dict(rows)
