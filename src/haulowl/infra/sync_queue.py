"""Offline SQLite synchronization outbox, conflict ledger, and exponential-backoff worker."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from haulowl.infra.mongodb_client import MongoClientManager, sanitize_mongo_error


def _as_utc(timestamp: datetime) -> datetime:
    if timestamp.utcoffset() is None:
        return timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(timezone.utc)


def compute_backoff_seconds(
    attempts: int, *, base_seconds: float = 2.0, max_seconds: float = 300.0
) -> float:
    """Compute bounded exponential backoff delay in seconds."""
    exponent = max(0, attempts - 1)
    return min(float(base_seconds) * (2 ** exponent), float(max_seconds))


@dataclass(frozen=True)
class SyncEvent:
    """Outbox record representing a local mutation awaiting MongoDB Atlas synchronization."""

    id: int
    event_id: str
    entity_type: str
    entity_id: str
    operation: str
    payload: dict[str, Any]
    client_timestamp: datetime
    status: str
    attempts: int
    next_retry_at: datetime
    last_error: Optional[str]
    created_at: datetime
    synced_at: Optional[datetime]


class SQLiteSyncOutbox:
    """Durable SQLite outbox for offline mutations, retry state, and conflict logs."""

    def __init__(
        self,
        db_path: str | Path = ":memory:",
        *,
        node_id: Optional[str] = None,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
    ) -> None:
        self._db_path = str(db_path)
        self._clock = clock
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema(node_id)

    def _init_schema(self, requested_node_id: Optional[str]) -> None:
        with self._lock:
            self._conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                PRAGMA synchronous=FULL;

                CREATE TABLE IF NOT EXISTS sync_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_id TEXT NOT NULL UNIQUE,
                    entity_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    client_timestamp TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    next_retry_at TEXT NOT NULL,
                    last_error TEXT,
                    created_at TEXT NOT NULL,
                    synced_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_sync_events_pending
                    ON sync_events (status, next_retry_at, id);

                CREATE TABLE IF NOT EXISTS sync_conflicts (
                    conflict_id TEXT PRIMARY KEY,
                    event_id TEXT NOT NULL,
                    entity_type TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    resolution TEXT NOT NULL,
                    local_snapshot_json TEXT NOT NULL,
                    cloud_snapshot_json TEXT NOT NULL,
                    detected_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_sync_conflicts_detected
                    ON sync_conflicts (detected_at DESC);

                CREATE TABLE IF NOT EXISTS sync_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            existing = self._conn.execute(
                "SELECT value FROM sync_meta WHERE key = 'node_id'"
            ).fetchone()
            if existing is None:
                resolved = requested_node_id or f"node-{uuid.uuid4().hex[:12]}"
                self._conn.execute(
                    "INSERT INTO sync_meta (key, value) VALUES ('node_id', ?)",
                    (resolved,),
                )
            elif requested_node_id and existing["value"] != requested_node_id:
                self._conn.execute(
                    "UPDATE sync_meta SET value = ? WHERE key = 'node_id'",
                    (requested_node_id,),
                )
            self._conn.commit()

    @property
    def node_id(self) -> str:
        with self._lock:
            row = self._conn.execute("SELECT value FROM sync_meta WHERE key = 'node_id'").fetchone()
            return str(row["value"]) if row else "node-default"

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def enqueue(
        self,
        *,
        entity_type: str,
        entity_id: str,
        operation: str,
        payload: dict[str, Any],
        client_timestamp: Optional[datetime] = None,
        event_id: Optional[str] = None,
    ) -> SyncEvent:
        """Persist a local mutation event for synchronization; idempotent on event_id."""
        now = _as_utc(self._clock())
        ts = _as_utc(client_timestamp) if client_timestamp is not None else now
        resolved_event_id = event_id or f"EVT-{uuid.uuid4().hex}"
        payload_json = json.dumps(payload, sort_keys=True, default=str)

        with self._lock, self._conn:
            existing = self._conn.execute(
                "SELECT * FROM sync_events WHERE event_id = ?", (resolved_event_id,)
            ).fetchone()
            if existing is not None:
                return self._row_to_event(existing)
            self._conn.execute(
                """
                INSERT INTO sync_events (
                    event_id, entity_type, entity_id, operation, payload_json,
                    client_timestamp, status, attempts, next_retry_at, last_error,
                    created_at, synced_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'PENDING', 0, ?, NULL, ?, NULL)
                """,
                (
                    resolved_event_id,
                    entity_type,
                    entity_id,
                    operation,
                    payload_json,
                    ts.isoformat(),
                    now.isoformat(),
                    now.isoformat(),
                ),
            )
            row = self._conn.execute(
                "SELECT * FROM sync_events WHERE event_id = ?", (resolved_event_id,)
            ).fetchone()
        assert row is not None
        return self._row_to_event(row)

    def pending_due(self, now: Optional[datetime] = None, *, limit: int = 100) -> list[SyncEvent]:
        """Return unsynced events whose retry deadline has arrived, in FIFO order."""
        cutoff = _as_utc(now if now is not None else self._clock()).isoformat()
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM sync_events
                WHERE status IN ('PENDING', 'FAILED') AND next_retry_at <= ?
                ORDER BY CASE WHEN entity_type = 'audit' THEN 1 ELSE 0 END, id ASC
                LIMIT ?
                """,
                (cutoff, limit),
            ).fetchall()
        return [self._row_to_event(r) for r in rows]

    def has_pending(self, *, entity_type: Optional[str] = None, entity_id: Optional[str] = None) -> bool:
        with self._lock:
            clauses = ["status IN ('PENDING', 'FAILED')"]
            params: list[Any] = []
            if entity_type is not None:
                clauses.append("entity_type = ?")
                params.append(entity_type)
            if entity_id is not None:
                clauses.append("entity_id = ?")
                params.append(entity_id)
            row = self._conn.execute(
                f"SELECT 1 FROM sync_events WHERE {' AND '.join(clauses)} LIMIT 1",
                params,
            ).fetchone()
        return row is not None

    def mark_synced(self, event_id: str, now: Optional[datetime] = None) -> None:
        stamp = _as_utc(now if now is not None else self._clock()).isoformat()
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE sync_events
                SET status = 'SYNCED', synced_at = ?, last_error = NULL
                WHERE event_id = ?
                """,
                (stamp, event_id),
            )
            self._conn.execute(
                """
                INSERT INTO sync_meta (key, value) VALUES ('last_successful_sync_at', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (stamp,),
            )

    def mark_failed(
        self,
        event_id: str,
        error: str,
        *,
        now: Optional[datetime] = None,
        base_backoff_seconds: float = 2.0,
        max_backoff_seconds: float = 300.0,
    ) -> int:
        current = _as_utc(now if now is not None else self._clock())
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT attempts FROM sync_events WHERE event_id = ?", (event_id,)
            ).fetchone()
            attempts = (int(row["attempts"]) if row else 0) + 1
            delay = compute_backoff_seconds(
                attempts, base_seconds=base_backoff_seconds, max_seconds=max_backoff_seconds
            )
            next_retry = (current + timedelta(seconds=delay)).isoformat()
            self._conn.execute(
                """
                UPDATE sync_events
                SET status = 'FAILED', attempts = ?, next_retry_at = ?, last_error = ?
                WHERE event_id = ?
                """,
                (attempts, next_retry, error[:500], event_id),
            )
        return attempts

    def record_conflict(
        self,
        *,
        event_id: str,
        entity_type: str,
        entity_id: str,
        resolution: str,
        local_snapshot: dict[str, Any],
        cloud_snapshot: dict[str, Any],
        now: Optional[datetime] = None,
    ) -> str:
        conflict_id = f"CNF-{uuid.uuid4().hex[:10].upper()}"
        detected = _as_utc(now if now is not None else self._clock()).isoformat()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO sync_conflicts (
                    conflict_id, event_id, entity_type, entity_id,
                    resolution, local_snapshot_json, cloud_snapshot_json, detected_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conflict_id,
                    event_id,
                    entity_type,
                    entity_id,
                    resolution,
                    json.dumps(local_snapshot, default=str),
                    json.dumps(cloud_snapshot, default=str),
                    detected,
                ),
            )
        return conflict_id

    def status_summary(self) -> dict[str, Any]:
        """Return non-sensitive synchronization counts, timestamps, and recent errors."""
        with self._lock:
            counts = {
                row["status"]: int(row["cnt"])
                for row in self._conn.execute(
                    "SELECT status, COUNT(*) AS cnt FROM sync_events GROUP BY status"
                ).fetchall()
            }
            conflict_row = self._conn.execute("SELECT COUNT(*) AS cnt FROM sync_conflicts").fetchone()
            meta_row = self._conn.execute(
                "SELECT value FROM sync_meta WHERE key = 'last_successful_sync_at'"
            ).fetchone()
            error_rows = self._conn.execute(
                """
                SELECT event_id, entity_type, entity_id, attempts, last_error, next_retry_at
                FROM sync_events
                WHERE status = 'FAILED' AND last_error IS NOT NULL
                ORDER BY id DESC
                LIMIT 10
                """
            ).fetchall()
            conflict_rows = self._conn.execute(
                """
                SELECT conflict_id, entity_type, entity_id, resolution, detected_at
                FROM sync_conflicts
                ORDER BY detected_at DESC
                LIMIT 10
                """
            ).fetchall()

        return {
            "node_id": self.node_id,
            "pending_count": counts.get("PENDING", 0) + counts.get("FAILED", 0),
            "queued_new_count": counts.get("PENDING", 0),
            "failed_count": counts.get("FAILED", 0),
            "synced_count": counts.get("SYNCED", 0),
            "conflict_count": int(conflict_row["cnt"]) if conflict_row else 0,
            "last_successful_sync": meta_row["value"] if meta_row else None,
            "recent_errors": [dict(r) for r in error_rows],
            "recent_conflicts": [dict(r) for r in conflict_rows],
        }

    @staticmethod
    def _row_to_event(row: sqlite3.Row) -> SyncEvent:
        return SyncEvent(
            id=int(row["id"]),
            event_id=row["event_id"],
            entity_type=row["entity_type"],
            entity_id=row["entity_id"],
            operation=row["operation"],
            payload=json.loads(row["payload_json"]),
            client_timestamp=_as_utc(datetime.fromisoformat(row["client_timestamp"])),
            status=row["status"],
            attempts=int(row["attempts"]),
            next_retry_at=_as_utc(datetime.fromisoformat(row["next_retry_at"])),
            last_error=row["last_error"],
            created_at=_as_utc(datetime.fromisoformat(row["created_at"])),
            synced_at=(
                _as_utc(datetime.fromisoformat(row["synced_at"]))
                if row["synced_at"] is not None
                else None
            ),
        )


class AtlasSyncLedger:
    """Cloud-side idempotency and conflict archive in MongoDB Atlas."""

    def __init__(self, manager: MongoClientManager, *, ensure_indexes: bool = True) -> None:
        self.manager = manager
        self._lock = threading.Lock()
        self._indexes_ready = False
        if ensure_indexes:
            self.ensure_indexes()

    @property
    def _events(self) -> Any:
        return self.manager.database["sync_events"]

    @property
    def _conflicts(self) -> Any:
        return self.manager.database["sync_conflicts"]

    def ensure_indexes(self) -> None:
        with self._lock:
            if self._indexes_ready:
                return
            self._events.create_index([("event_id", 1)], unique=True, name="uq_sync_events_event_id")
            self._events.create_index(
                [("applied_at", 1)],
                expireAfterSeconds=30 * 24 * 3600,
                name="ttl_sync_events_applied_at",
            )
            self._conflicts.create_index([("conflict_id", 1)], unique=True, name="uq_sync_conflicts_id")
            self._conflicts.create_index(
                [("entity_type", 1), ("detected_at", -1)],
                name="idx_sync_conflicts_entity_detected",
            )
            self._indexes_ready = True

    def is_applied(self, event_id: str) -> bool:
        return self._events.find_one({"event_id": event_id}) is not None

    def mark_applied(
        self,
        *,
        event_id: str,
        entity_type: str,
        entity_id: str,
        operation: str,
        source_node: str,
    ) -> None:
        try:
            self._events.insert_one(
                {
                    "event_id": event_id,
                    "entity_type": entity_type,
                    "entity_id": entity_id,
                    "operation": operation,
                    "source_node": source_node,
                    "applied_at": datetime.now(timezone.utc),
                }
            )
        except Exception as exc:
            if getattr(exc, "code", None) != 11000 and type(exc).__name__ != "DuplicateKeyError":
                raise

    def record_conflict(
        self,
        *,
        conflict_id: str,
        event_id: str,
        entity_type: str,
        entity_id: str,
        resolution: str,
        local_snapshot: dict[str, Any],
        cloud_snapshot: dict[str, Any],
    ) -> None:
        try:
            self._conflicts.insert_one(
                {
                    "conflict_id": conflict_id,
                    "event_id": event_id,
                    "entity_type": entity_type,
                    "entity_id": entity_id,
                    "resolution": resolution,
                    "local_snapshot": local_snapshot,
                    "cloud_snapshot": cloud_snapshot,
                    "detected_at": datetime.now(timezone.utc),
                }
            )
        except Exception as exc:
            if getattr(exc, "code", None) != 11000 and type(exc).__name__ != "DuplicateKeyError":
                raise


class SyncWorker:
    """Synchronizes pending SQLite outbox events to MongoDB Atlas with backoff and conflict handling."""

    def __init__(
        self,
        *,
        outbox: SQLiteSyncOutbox,
        manager: MongoClientManager,
        applier: Callable[[SyncEvent], Optional[dict[str, Any]]],
        ledger: Optional[AtlasSyncLedger] = None,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        batch_size: int = 100,
        base_backoff_seconds: float = 2.0,
        max_backoff_seconds: float = 300.0,
    ) -> None:
        self.outbox = outbox
        self.manager = manager
        self.applier = applier
        self.ledger = ledger or AtlasSyncLedger(manager)
        self.clock = clock
        self.batch_size = batch_size
        self.base_backoff_seconds = base_backoff_seconds
        self.max_backoff_seconds = max_backoff_seconds
        self._sync_lock = threading.RLock()
        self._last_atlas_connected: Optional[bool] = None

    def sync_pending(
        self,
        *,
        now: Optional[datetime] = None,
        max_events: Optional[int] = None,
        blocking: bool = True,
    ) -> dict[str, Any]:
        """Drain due outbox events to Atlas. Never discards events on failure."""
        if not self._sync_lock.acquire(blocking=blocking):
            return {"synced": 0, "failed": 0, "skipped_duplicates": 0, "conflicts": 0}
        try:
            current = _as_utc(now if now is not None else self.clock())
            fetch_limit = min(self.batch_size, max_events) if max_events is not None else self.batch_size
            due = self.outbox.pending_due(current, limit=fetch_limit)
            if not due:
                return {"synced": 0, "failed": 0, "skipped_duplicates": 0, "conflicts": 0}

            health = self.manager.ping()
            self._last_atlas_connected = bool(health.get("connected"))
            if not self._last_atlas_connected:
                err = str(health.get("error") or "Atlas unreachable")
                for event in due:
                    self.outbox.mark_failed(
                        event.event_id,
                        err,
                        now=current,
                        base_backoff_seconds=self.base_backoff_seconds,
                        max_backoff_seconds=self.max_backoff_seconds,
                    )
                return {"synced": 0, "failed": len(due), "skipped_duplicates": 0, "conflicts": 0}

            synced = 0
            failed = 0
            skipped_duplicates = 0
            conflicts = 0
            for event in due:
                try:
                    if self.ledger.is_applied(event.event_id):
                        self.outbox.mark_synced(event.event_id, now=current)
                        skipped_duplicates += 1
                        continue

                    conflict = self.applier(event)
                    if conflict is not None:
                        conflict_id = self.outbox.record_conflict(
                            event_id=event.event_id,
                            entity_type=event.entity_type,
                            entity_id=event.entity_id,
                            resolution=conflict["resolution"],
                            local_snapshot=conflict["local_snapshot"],
                            cloud_snapshot=conflict["cloud_snapshot"],
                            now=current,
                        )
                        self.ledger.record_conflict(
                            conflict_id=conflict_id,
                            event_id=event.event_id,
                            entity_type=event.entity_type,
                            entity_id=event.entity_id,
                            resolution=conflict["resolution"],
                            local_snapshot=conflict["local_snapshot"],
                            cloud_snapshot=conflict["cloud_snapshot"],
                        )
                        conflicts += 1

                    self.ledger.mark_applied(
                        event_id=event.event_id,
                        entity_type=event.entity_type,
                        entity_id=event.entity_id,
                        operation=event.operation,
                        source_node=self.outbox.node_id,
                    )
                    self.outbox.mark_synced(event.event_id, now=current)
                    synced += 1
                except Exception as exc:
                    sanitized = sanitize_mongo_error(exc, self.manager.config.uri)
                    self.outbox.mark_failed(
                        event.event_id,
                        sanitized,
                        now=current,
                        base_backoff_seconds=self.base_backoff_seconds,
                        max_backoff_seconds=self.max_backoff_seconds,
                    )
                    failed += 1
            return {
                "synced": synced,
                "failed": failed,
                "skipped_duplicates": skipped_duplicates,
                "conflicts": conflicts,
            }
        finally:
            self._sync_lock.release()

    async def sync_pending_async(self) -> dict[str, Any]:
        return await asyncio.to_thread(self.sync_pending)

    def status(self, *, check_atlas: bool = False) -> dict[str, Any]:
        """Return combined Atlas health and SQLite outbox status without credentials."""
        atlas_health = self.manager.ping() if check_atlas else self.manager.last_health()
        summary = self.outbox.status_summary()
        return {
            "atlas_connected": bool(atlas_health and atlas_health.get("connected")),
            "atlas_health": atlas_health,
            "sqlite_status": "ok",
            **summary,
        }
