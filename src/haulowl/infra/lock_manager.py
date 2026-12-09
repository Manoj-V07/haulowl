"""Atomic provider resource reservation and lock manager."""

from __future__ import annotations

import asyncio
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional


from haulowl.infra.observed import observed

def _as_utc(timestamp: datetime) -> datetime:
    if timestamp.utcoffset() is None:
        return timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(timezone.utc)


class ResourceLockConflictError(RuntimeError):
    """Raised when an atomic provider reservation conflicts with an active lock."""


@dataclass(frozen=True)
class ResourceLockLease:
    """Active atomic reservation lease on a recovery resource."""

    lock_id: str
    provider_resource_id: str
    incident_id: str
    owner_token: str
    window_start: datetime
    window_end: datetime
    expires_at: datetime


class SQLiteResourceLockManager:
    """Transactional SQLite lock manager preventing concurrent double-booking."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._db_path = str(db_path)
        self._thread_lock = threading.Lock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._thread_lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS resource_locks (
                    lock_id TEXT PRIMARY KEY,
                    provider_resource_id TEXT NOT NULL,
                    incident_id TEXT NOT NULL,
                    owner_token TEXT NOT NULL,
                    window_start TEXT NOT NULL,
                    window_end TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_locks_resource
                    ON resource_locks (provider_resource_id, expires_at);
                """
            )
            self._conn.commit()

    def close(self) -> None:
        """Close underlying DB connection."""
        with self._thread_lock:
            self._conn.close()

    def acquire_sync(
        self,
        *,
        provider_resource_id: str,
        incident_id: str,
        window_start: datetime,
        window_end: datetime,
        ttl_seconds: int = 300,
        now: Optional[datetime] = None,
        owner_token: Optional[str] = None,
    ) -> ResourceLockLease:
        """Atomically reserve (provider_resource_id, window) or raise ResourceLockConflictError."""
        window_start, window_end = _as_utc(window_start), _as_utc(window_end)
        if window_end <= window_start:
            raise ValueError("window_end must be strictly after window_start")
        if ttl_seconds <= 0:
            raise ValueError("ttl_seconds must be positive")

        current_time = _as_utc(now) if now is not None else datetime.now(timezone.utc)
        expires_at = current_time + timedelta(seconds=ttl_seconds)

        with self._thread_lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                # Purge expired leases first so stale reservations never block rescue replanning.
                self._conn.execute(
                    "DELETE FROM resource_locks WHERE expires_at <= ?",
                    (current_time.isoformat(),),
                )

                conflicts = self._conn.execute(
                    """
                    SELECT lock_id, incident_id, window_start, window_end
                    FROM resource_locks
                    WHERE provider_resource_id = ?
                      AND window_start < ?
                      AND window_end > ?
                    """,
                    (
                        provider_resource_id,
                        window_end.isoformat(),
                        window_start.isoformat(),
                    ),
                ).fetchone()

                if conflicts is not None:
                    self._conn.rollback()
                    raise ResourceLockConflictError(
                        f"Resource '{provider_resource_id}' is already reserved by incident "
                        f"'{conflicts['incident_id']}' ({conflicts['window_start']}..{conflicts['window_end']})"
                    )

                lock_id = f"LCK-{uuid.uuid4().hex[:10].upper()}"
                owner_token = owner_token or uuid.uuid4().hex
                self._conn.execute(
                    """
                    INSERT INTO resource_locks (
                        lock_id, provider_resource_id, incident_id, owner_token,
                        window_start, window_end, expires_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        lock_id,
                        provider_resource_id,
                        incident_id,
                        owner_token,
                        window_start.isoformat(),
                        window_end.isoformat(),
                        expires_at.isoformat(),
                    ),
                )
                self._conn.commit()
                return ResourceLockLease(
                    lock_id=lock_id,
                    provider_resource_id=provider_resource_id,
                    incident_id=incident_id,
                    owner_token=owner_token,
                    window_start=window_start,
                    window_end=window_end,
                    expires_at=expires_at,
                )
            except Exception:
                if self._conn.in_transaction:
                    self._conn.rollback()
                raise

    @observed("lease.acquire", kind="lock")
    async def acquire(
        self,
        *,
        provider_resource_id: str,
        incident_id: str,
        window_start: datetime,
        window_end: datetime,
        ttl_seconds: int = 300,
        now: Optional[datetime] = None,
        owner_token: Optional[str] = None,
    ) -> ResourceLockLease:
        """Async wrapper around atomic lock acquisition."""
        return await asyncio.to_thread(
            self.acquire_sync,
            provider_resource_id=provider_resource_id,
            incident_id=incident_id,
            window_start=window_start,
            window_end=window_end,
            ttl_seconds=ttl_seconds,
            now=now,
            owner_token=owner_token,
        )

    def release_sync(self, lock_id: str, owner_token: str) -> bool:
        """Release a lock only if owner_token matches."""
        with self._thread_lock:
            cur = self._conn.execute(
                "DELETE FROM resource_locks WHERE lock_id = ? AND owner_token = ?",
                (lock_id, owner_token),
            )
            self._conn.commit()
            return cur.rowcount > 0

    @observed("lease.release", kind="lock")
    async def release(self, lock_id: str, owner_token: str) -> bool:
        """Async wrapper around owner-checked lock release."""
        return await asyncio.to_thread(self.release_sync, lock_id, owner_token)

    async def active(self, now: datetime) -> list[ResourceLockLease]:
        def read():
            with self._thread_lock:
                rows = self._conn.execute(
                    "SELECT * FROM resource_locks WHERE expires_at > ?", (_as_utc(now).isoformat(),),
                ).fetchall()
            return [
                ResourceLockLease(**{
                    **dict(row),
                    **{key: datetime.fromisoformat(row[key]) for key in ("window_start", "window_end", "expires_at")},
                })
                for row in rows
            ]

        return await asyncio.to_thread(read)
