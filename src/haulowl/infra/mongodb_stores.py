"""MongoDB Atlas auxiliary stores: accounts, temperature readings, audit log, and webhooks."""

from __future__ import annotations

import json
import secrets
import threading
from datetime import datetime, timezone
from typing import Any, Optional

from haulowl.infra.driver_accounts import password_hash, token_hash
from haulowl.infra.mongodb_client import MongoClientManager
from haulowl.phase1.cargo_ttb_scorer import TemperatureSeries


def _as_utc(timestamp: datetime) -> datetime:
    if timestamp.utcoffset() is None:
        return timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(timezone.utc)


def _is_duplicate_key_error(exc: Exception) -> bool:
    try:
        from pymongo.errors import DuplicateKeyError

        if isinstance(exc, DuplicateKeyError):
            return True
    except ImportError:
        pass
    return getattr(exc, "code", None) == 11000


class MongoAccountStore:
    """MongoDB persistence for driver accounts, trip access codes, and staff accounts/sessions."""

    def __init__(self, manager: MongoClientManager, *, ensure_indexes: bool = True) -> None:
        self.manager = manager
        self._lock = threading.RLock()
        self._indexes_ready = False
        if ensure_indexes:
            self.ensure_indexes()

    @property
    def _drivers(self) -> Any:
        return self.manager.database["drivers"]

    def ensure_indexes(self) -> None:
        """Create uniqueness and session TTL indexes on the drivers collection."""
        with self._lock:
            if self._indexes_ready:
                return
            self._drivers.create_index(
                [("account_type", 1), ("role", 1), ("username", 1)],
                unique=True,
                partialFilterExpression={"username": {"$type": "string"}},
                name="uq_drivers_account_identity",
            )
            self._drivers.create_index(
                [("session_hash", 1)],
                unique=True,
                sparse=True,
                name="uq_drivers_session_hash",
            )
            self._drivers.create_index(
                [("trip_id", 1)],
                unique=True,
                sparse=True,
                name="uq_drivers_trip_id",
            )
            self._drivers.create_index(
                [("expires_at", 1)],
                expireAfterSeconds=0,
                partialFilterExpression={"account_type": "staff_session"},
                name="ttl_staff_sessions_expires_at",
            )
            self._indexes_ready = True

    def register_driver(
        self,
        username: str,
        name: str,
        password: str,
        token: str,
        vehicle_id: Optional[str] = None,
    ) -> int:
        salt = secrets.token_hex(16)
        doc = {
            "account_type": "driver",
            "role": "",
            "username": username,
            "name": name,
            "salt": salt,
            "password_hash": password_hash(password, salt),
            "session_hash": token_hash(token),
            "vehicle_id": vehicle_id,
            "offer_json": None,
            "updated_at": datetime.now(timezone.utc),
        }
        try:
            self._drivers.insert_one(doc)
            return 1
        except Exception as exc:
            if _is_duplicate_key_error(exc):
                return 0
            raise

    def driver_credentials(self, username: str) -> Optional[dict[str, Any]]:
        doc = self._drivers.find_one({"account_type": "driver", "role": "", "username": username})
        if doc is None:
            return None
        return {"salt": doc["salt"], "password_hash": doc["password_hash"]}

    def set_driver_session(self, username: str, token: str) -> None:
        self._drivers.update_one(
            {"account_type": "driver", "role": "", "username": username},
            {"$set": {"session_hash": token_hash(token), "updated_at": datetime.now(timezone.utc)}},
        )

    def revoke_driver_session(self, token: str) -> None:
        self._drivers.update_one(
            {"account_type": "driver", "session_hash": token_hash(token)},
            {"$unset": {"session_hash": ""}},
        )

    def find_driver(self, *, username: Optional[str] = None, token: Optional[str] = None) -> Optional[dict[str, Any]]:
        if username is not None:
            doc = self._drivers.find_one({"account_type": "driver", "role": "", "username": username})
        elif token is not None:
            doc = self._drivers.find_one({"account_type": "driver", "session_hash": token_hash(token)})
        else:
            return None
        return self._decode_driver(doc) if doc is not None else None

    def find_driver_by_vehicle(self, vehicle_id: str) -> Optional[dict[str, Any]]:
        normalized = vehicle_id.strip().upper()
        docs = sorted(
            self._drivers.find({"account_type": "driver"}),
            key=lambda d: d.get("username", ""),
        )
        for doc in docs:
            vid = doc.get("vehicle_id")
            if isinstance(vid, str) and vid.upper() == normalized:
                return self._decode_driver(doc)
        return None

    def list_drivers(self) -> list[dict[str, Any]]:
        docs = self._drivers.find({"account_type": "driver"}).sort([("name", 1), ("username", 1)])
        return [self._decode_driver(doc) for doc in docs]

    def update_driver_offer(
        self, username: str, previous: Optional[str], offer: Optional[dict[str, Any]]
    ) -> int:
        encoded = json.dumps(offer, sort_keys=True) if offer is not None else None
        query: dict[str, Any] = {"account_type": "driver", "role": "", "username": username}
        if previous is None:
            query["$or"] = [{"offer_json": None}, {"offer_json": {"$exists": False}}]
        else:
            query["offer_json"] = previous
        res = self._drivers.update_one(
            query,
            {"$set": {"offer_json": encoded, "updated_at": datetime.now(timezone.utc)}},
        )
        return int(getattr(res, "matched_count", 0))

    def trip_secret(self, trip_id: str) -> Optional[str]:
        doc = self._drivers.find_one({"account_type": "trip_access", "trip_id": trip_id})
        return doc["secret"] if doc is not None else None

    def ensure_trip_secret(self, trip_id: str) -> str:
        try:
            self._drivers.insert_one(
                {
                    "account_type": "trip_access",
                    "trip_id": trip_id,
                    "secret": secrets.token_hex(32),
                    "created_at": datetime.now(timezone.utc),
                }
            )
        except Exception as exc:
            if not _is_duplicate_key_error(exc):
                raise
        secret = self.trip_secret(trip_id)
        if secret is None:
            raise RuntimeError("Trip access secret could not be stored")
        return secret

    def register_staff(
        self, role: str, username: str, name: str, salt: str, hashed: str
    ) -> int:
        try:
            self._drivers.insert_one(
                {
                    "account_type": "staff",
                    "role": role,
                    "username": username,
                    "name": name,
                    "salt": salt,
                    "password_hash": hashed,
                    "created_at": datetime.now(timezone.utc),
                }
            )
            return 1
        except Exception as exc:
            if _is_duplicate_key_error(exc):
                return 0
            raise

    def find_staff(self, role: str, username: str) -> Optional[dict[str, Any]]:
        doc = self._drivers.find_one({"account_type": "staff", "role": role, "username": username})
        if doc is None:
            return None
        return {"salt": doc["salt"], "password_hash": doc["password_hash"]}

    def create_staff_session(self, session_hash: str, role: str, expires_at_ts: int) -> None:
        now_ts = int(datetime.now(timezone.utc).timestamp())
        self._drivers.delete_many(
            {"account_type": "staff_session", "expires_at_ts": {"$lte": now_ts}}
        )
        self._drivers.insert_one(
            {
                "account_type": "staff_session",
                "session_hash": session_hash,
                "role": role,
                "expires_at_ts": expires_at_ts,
                "expires_at": datetime.fromtimestamp(expires_at_ts, tz=timezone.utc),
            }
        )

    def staff_role_for(self, session_hash: str, now_ts: int) -> Optional[str]:
        doc = self._drivers.find_one(
            {
                "account_type": "staff_session",
                "session_hash": session_hash,
                "expires_at_ts": {"$gt": now_ts},
            }
        )
        return doc["role"] if doc is not None else None

    def delete_staff_session(self, session_hash: str) -> None:
        self._drivers.delete_one({"account_type": "staff_session", "session_hash": session_hash})

    @staticmethod
    def _decode_driver(doc: dict[str, Any]) -> dict[str, Any]:
        offer_json = doc.get("offer_json")
        return {
            "username": doc["username"],
            "name": doc["name"],
            "vehicle_id": doc.get("vehicle_id"),
            "offer_json": offer_json,
            "offer": json.loads(offer_json) if offer_json else None,
        }


class MongoTemperatureStore:
    """MongoDB Atlas implementation of the TemperatureStore protocol with 24h TTL."""

    def __init__(
        self,
        manager: MongoClientManager,
        *,
        ensure_indexes: bool = True,
        ttl_seconds: int = 86400,
    ) -> None:
        self.manager = manager
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._indexes_ready = False
        if ensure_indexes:
            self.ensure_indexes()

    @property
    def _collection(self) -> Any:
        return self.manager.database["temperature_readings"]

    def ensure_indexes(self) -> None:
        with self._lock:
            if self._indexes_ready:
                return
            self._collection.create_index(
                [("vehicle_id", 1), ("profile_id", 1), ("observed_at", 1)],
                unique=True,
                name="uq_temperature_reading",
            )
            self._collection.create_index(
                [("observed_at", 1)],
                expireAfterSeconds=self.ttl_seconds,
                name="ttl_temperature_observed_at",
            )
            self._indexes_ready = True

    async def append(self, vehicle: str, profile: str, time: datetime, temp: float) -> None:
        import asyncio

        observed_at = _as_utc(time)

        def write() -> None:
            try:
                self._collection.insert_one(
                    {
                        "vehicle_id": vehicle,
                        "profile_id": profile,
                        "observed_at": observed_at,
                        "temp_c": float(temp),
                    }
                )
            except Exception as exc:
                if not _is_duplicate_key_error(exc):
                    raise

        await asyncio.to_thread(write)

    async def recent(
        self, vehicle: str, profile: str, start: datetime, end: datetime
    ) -> TemperatureSeries:
        import asyncio

        start_utc, end_utc = _as_utc(start), _as_utc(end)

        def read() -> TemperatureSeries:
            docs = self._collection.find(
                {
                    "vehicle_id": vehicle,
                    "profile_id": profile,
                    "observed_at": {"$gte": start_utc, "$lte": end_utc},
                }
            ).sort([("observed_at", 1)])
            return [(_as_utc(doc["observed_at"]), float(doc["temp_c"])) for doc in docs]

        return await asyncio.to_thread(read)


class MongoAuditStore:
    """MongoDB Atlas persistence for replicated append-only audit logs and webhook deliveries."""

    def __init__(self, manager: MongoClientManager, *, ensure_indexes: bool = True) -> None:
        self.manager = manager
        self._lock = threading.Lock()
        self._indexes_ready = False
        if ensure_indexes:
            self.ensure_indexes()

    @property
    def _audit(self) -> Any:
        return self.manager.database["audit_logs"]

    @property
    def _webhooks(self) -> Any:
        return self.manager.database["webhook_deliveries"]

    def ensure_indexes(self) -> None:
        with self._lock:
            if self._indexes_ready:
                return
            self._audit.create_index([("node_id", 1), ("sequence", 1)], unique=True, name="uq_audit_node_seq")
            self._audit.create_index([("digest", 1)], unique=True, name="uq_audit_digest")
            self._webhooks.create_index(
                [("booking_id", 1), ("operation", 1)],
                unique=True,
                name="uq_webhook_booking_op",
            )
            self._webhooks.create_index([("state", 1), ("updated_at", -1)], name="idx_webhook_state_updated")
            self._indexes_ready = True

    def upsert_audit_record(
        self, *, node_id: str, sequence: int, previous: str, digest: str, entry: dict[str, Any]
    ) -> None:
        try:
            self._audit.insert_one(
                {
                    "node_id": node_id,
                    "sequence": int(sequence),
                    "previous": previous,
                    "digest": digest,
                    "entry": entry,
                    "synced_at": datetime.now(timezone.utc),
                }
            )
        except Exception as exc:
            if not _is_duplicate_key_error(exc):
                raise

    def list_audit_records(
        self, *, node_id: Optional[str] = None, limit: int = 100, offset: int = 0
    ) -> list[dict[str, Any]]:
        query = {"node_id": node_id} if node_id is not None else {}
        docs = list(self._audit.find(query).sort([("sequence", -1)]).skip(offset).limit(limit))
        return [
            {
                "node_id": doc["node_id"],
                "sequence": doc["sequence"],
                "previous": doc["previous"],
                "digest": doc["digest"],
                "entry": doc["entry"],
            }
            for doc in docs
        ]

    def upsert_webhook_delivery(
        self,
        *,
        booking_id: str,
        operation: str,
        resource_id: str,
        attempts: int,
        state: str,
        last_error: Optional[str],
        updated_at: datetime,
    ) -> None:
        ts_utc = _as_utc(updated_at)
        existing = self._webhooks.find_one({"booking_id": booking_id, "operation": operation})
        if existing is None:
            self._webhooks.replace_one(
                {"booking_id": booking_id, "operation": operation},
                {
                    "booking_id": booking_id,
                    "operation": operation,
                    "resource_id": resource_id,
                    "attempts": int(attempts),
                    "state": state,
                    "last_error": last_error,
                    "updated_at": ts_utc,
                },
                upsert=True,
            )
            return

        # Terminal delivery/reconciliation states take precedence over older retries.
        terminal = {"delivered", "reconciled"}
        if existing.get("state") in terminal and state not in terminal:
            return
        if _as_utc(existing["updated_at"]) > ts_utc and state not in terminal:
            return
        self._webhooks.update_one(
            {"booking_id": booking_id, "operation": operation},
            {
                "$set": {
                    "resource_id": resource_id,
                    "attempts": max(int(existing.get("attempts", 0)), int(attempts)),
                    "state": state,
                    "last_error": last_error,
                    "updated_at": ts_utc,
                }
            },
        )

    def dead_letters(self, limit: int = 100) -> list[dict[str, Any]]:
        docs = self._webhooks.find(
            {"state": {"$in": ["failed", "sending", "pending"]}}
        ).sort([("updated_at", -1)]).limit(limit)
        return [
            {
                "booking_id": doc["booking_id"],
                "operation": doc["operation"],
                "resource_id": doc["resource_id"],
                "attempts": doc["attempts"],
                "state": doc["state"],
                "last_error": doc.get("last_error"),
                "updated_at": _as_utc(doc["updated_at"]).isoformat(),
            }
            for doc in docs
        ]
