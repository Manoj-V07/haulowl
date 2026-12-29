"""MongoDB Atlas atomic provider resource reservation and lock manager."""

from __future__ import annotations

import asyncio
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from haulowl.infra.lock_manager import ResourceLockConflictError, ResourceLockLease
from haulowl.infra.mongodb_client import MongoClientManager
from haulowl.infra.observed import observed


def _as_utc(timestamp: datetime) -> datetime:
    if timestamp.utcoffset() is None:
        return timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(timezone.utc)


def _is_transient_txn_error(exc: Exception) -> bool:
    has_label = getattr(exc, "has_error_label", None)
    if callable(has_label):
        return bool(has_label("TransientTransactionError") or has_label("UnknownTransactionCommitResult"))
    return False


class MongoResourceLockManager:
    """Atomic MongoDB lock manager preventing overlapping provider double-booking."""

    def __init__(
        self,
        manager: MongoClientManager,
        *,
        ensure_indexes: bool = True,
        use_transactions: Optional[bool] = None,
    ) -> None:
        self.manager = manager
        self._use_transactions = use_transactions
        self._guard_lock = threading.Lock()
        self._resource_locks: dict[str, threading.Lock] = {}
        self._indexes_ready = False
        if ensure_indexes:
            self.ensure_indexes()

    @property
    def _collection(self) -> Any:
        return self.manager.database["resource_locks"]

    def _lock_for(self, resource_id: str) -> threading.Lock:
        with self._guard_lock:
            lock = self._resource_locks.get(resource_id)
            if lock is None:
                lock = threading.Lock()
                self._resource_locks[resource_id] = lock
            return lock

    def ensure_indexes(self) -> None:
        """Create lookup, uniqueness, and TTL indexes on resource_locks."""
        with self._guard_lock:
            if self._indexes_ready:
                return
            self._collection.create_index([("lock_id", 1)], unique=True, name="uq_resource_locks_lock_id")
            self._collection.create_index(
                [("provider_resource_id", 1), ("window_start", 1), ("window_end", 1), ("expires_at", 1)],
                name="idx_resource_locks_lookup",
            )
            self._collection.create_index(
                [("expires_at", 1)],
                expireAfterSeconds=0,
                name="ttl_resource_locks_expires_at",
            )
            self._indexes_ready = True

    def close(self) -> None:
        """No-op close; client lifecycle is managed by MongoClientManager."""
        return None

    def _should_use_transactions(self) -> bool:
        if self._use_transactions is not None:
            return self._use_transactions
        last = self.manager.last_health()
        if last is not None:
            return bool(last.get("supports_transactions"))
        return False

    def _reserve_body(
        self,
        *,
        provider_resource_id: str,
        incident_id: str,
        window_start: datetime,
        window_end: datetime,
        current_time: datetime,
        expires_at: datetime,
        owner_token: str,
        session: Any = None,
    ) -> ResourceLockLease:
        kwargs = {"session": session} if session is not None else {}
        self._collection.delete_many(
            {"provider_resource_id": provider_resource_id, "expires_at": {"$lte": current_time}},
            **kwargs,
        )
        conflict = self._collection.find_one(
            {
                "provider_resource_id": provider_resource_id,
                "window_start": {"$lt": window_end},
                "window_end": {"$gt": window_start},
                "expires_at": {"$gt": current_time},
            },
            **kwargs,
        )
        if conflict is not None:
            raise ResourceLockConflictError(
                f"Resource '{provider_resource_id}' is already reserved by incident "
                f"'{conflict['incident_id']}' ({conflict['window_start']}..{conflict['window_end']})"
            )

        lock_id = f"LCK-{uuid.uuid4().hex[:10].upper()}"
        doc = {
            "lock_id": lock_id,
            "provider_resource_id": provider_resource_id,
            "incident_id": incident_id,
            "owner_token": owner_token,
            "window_start": window_start,
            "window_end": window_end,
            "expires_at": expires_at,
        }
        self._collection.insert_one(doc, **kwargs)
        return ResourceLockLease(
            lock_id=lock_id,
            provider_resource_id=provider_resource_id,
            incident_id=incident_id,
            owner_token=owner_token,
            window_start=window_start,
            window_end=window_end,
            expires_at=expires_at,
        )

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
        resolved_owner = owner_token or uuid.uuid4().hex

        with self._lock_for(provider_resource_id):
            if self._should_use_transactions() and hasattr(self.manager.client, "start_session"):
                with self.manager.client.start_session() as session:
                    for attempt in range(3):
                        try:
                            with session.start_transaction():
                                return self._reserve_body(
                                    provider_resource_id=provider_resource_id,
                                    incident_id=incident_id,
                                    window_start=window_start,
                                    window_end=window_end,
                                    current_time=current_time,
                                    expires_at=expires_at,
                                    owner_token=resolved_owner,
                                    session=session,
                                )
                        except ResourceLockConflictError:
                            raise
                        except Exception as exc:
                            if attempt < 2 and _is_transient_txn_error(exc):
                                continue
                            raise
            return self._reserve_body(
                provider_resource_id=provider_resource_id,
                incident_id=incident_id,
                window_start=window_start,
                window_end=window_end,
                current_time=current_time,
                expires_at=expires_at,
                owner_token=resolved_owner,
            )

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
        res = self._collection.delete_one({"lock_id": lock_id, "owner_token": owner_token})
        return getattr(res, "deleted_count", 0) == 1

    @observed("lease.release", kind="lock")
    async def release(self, lock_id: str, owner_token: str) -> bool:
        """Async wrapper around owner-checked lock release."""
        return await asyncio.to_thread(self.release_sync, lock_id, owner_token)

    async def active(self, now: datetime) -> list[ResourceLockLease]:
        """List all unexpired reservation leases."""
        cutoff = _as_utc(now)

        def read() -> list[ResourceLockLease]:
            docs = self._collection.find({"expires_at": {"$gt": cutoff}})
            return [
                ResourceLockLease(
                    lock_id=doc["lock_id"],
                    provider_resource_id=doc["provider_resource_id"],
                    incident_id=doc["incident_id"],
                    owner_token=doc["owner_token"],
                    window_start=_as_utc(doc["window_start"]),
                    window_end=_as_utc(doc["window_end"]),
                    expires_at=_as_utc(doc["expires_at"]),
                )
                for doc in docs
            ]

        return await asyncio.to_thread(read)
