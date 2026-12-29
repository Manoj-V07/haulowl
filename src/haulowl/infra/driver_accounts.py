"""Persistence for driver accounts, dispatch offers, and trip access."""

import hashlib
import json
import secrets
from contextlib import contextmanager
from datetime import datetime, timezone

from haulowl.infra.incident_store import SQLiteIncidentStore
from haulowl.infra.postgres_incident_store import PostgresIncidentStore


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


class DriverAccounts:
    def __init__(self, incidents):
        from haulowl.infra.hybrid_store import HybridIncidentStore
        from haulowl.infra.mongodb_incident_store import MongoIncidentStore
        from haulowl.infra.mongodb_stores import MongoAccountStore

        self.hybrid = incidents if isinstance(incidents, HybridIncidentStore) else None
        self.mongo = None
        if isinstance(incidents, MongoIncidentStore):
            self.mongo = MongoAccountStore(incidents.manager)
            self.database = SQLiteIncidentStore()
        elif self.hybrid is not None:
            self.mongo = self.hybrid.coordinator.cloud_accounts
            self.database = self.hybrid.local
        elif isinstance(incidents, (SQLiteIncidentStore, PostgresIncidentStore)):
            self.database = incidents
        else:
            self.database = SQLiteIncidentStore()
        self.mongo_only = isinstance(incidents, MongoIncidentStore)
        self.postgres = isinstance(self.database, PostgresIncidentStore)
        self.initialized = False

    @contextmanager
    def transaction(self):
        if self.postgres:
            with self.database.connect() as conn:
                yield conn
        else:
            with self.database._lock, self.database._conn as conn:
                yield conn

    def execute(self, sql, params=(), *, rows=False):
        with self.transaction() as conn:
            if not self.initialized:
                if self.postgres:
                    conn.execute("SELECT pg_advisory_xact_lock(481276530)")
                conn.execute("""CREATE TABLE IF NOT EXISTS driver_accounts (
                    username TEXT PRIMARY KEY, name TEXT NOT NULL, salt TEXT NOT NULL,
                    password_hash TEXT NOT NULL, session_hash TEXT UNIQUE,
                    vehicle_id TEXT, offer_json TEXT
                )""")
                try:
                    conn.execute("ALTER TABLE driver_accounts ADD COLUMN vehicle_id TEXT")
                except Exception:
                    pass
                conn.execute("""CREATE TABLE IF NOT EXISTS driver_trip_access (
                    trip_id TEXT PRIMARY KEY, secret TEXT NOT NULL
                )""")
                conn.execute("""CREATE TABLE IF NOT EXISTS staff_sessions (
                    session_hash TEXT PRIMARY KEY, role TEXT NOT NULL, expires_at BIGINT NOT NULL
                )""")
                conn.execute("""CREATE TABLE IF NOT EXISTS staff_accounts (
                    role TEXT NOT NULL, username TEXT NOT NULL, name TEXT NOT NULL,
                    salt TEXT NOT NULL, password_hash TEXT NOT NULL,
                    PRIMARY KEY (role, username)
                )""")
            result = conn.execute(sql.replace("?", "%s") if self.postgres else sql, params)
            value = [dict(row) for row in result.fetchall()] if rows else result.rowcount
        self.initialized = True
        return value

    def register(self, username, name, password, token, vehicle_id=None):
        if self.mongo_only and self.mongo is not None:
            return self.mongo.register_driver(username, name, password, token, vehicle_id)
        salt = secrets.token_hex(16)
        hashed = password_hash(password, salt)
        sess_hash = token_hash(token)
        inserted = self.execute(
            """INSERT INTO driver_accounts (username, name, salt, password_hash, session_hash, vehicle_id)
               VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (username) DO NOTHING""",
            (username, name, salt, hashed, sess_hash, vehicle_id),
        )
        if inserted and self.hybrid is not None:
            self.hybrid.outbox.enqueue(
                entity_type="driver_account",
                entity_id=username,
                operation="register",
                payload={
                    "username": username,
                    "doc": {
                        "account_type": "driver",
                        "role": "",
                        "username": username,
                        "name": name,
                        "salt": salt,
                        "password_hash": hashed,
                        "session_hash": sess_hash,
                        "vehicle_id": vehicle_id,
                        "offer_json": None,
                        "updated_at": datetime.now(timezone.utc),
                    },
                },
            )
            self.hybrid.coordinator.try_sync_fast_path()
        return inserted

    def credentials(self, username):
        if self.mongo_only and self.mongo is not None:
            return self.mongo.driver_credentials(username)
        rows = self.execute(
            "SELECT salt, password_hash FROM driver_accounts WHERE username = ?", (username,), rows=True,
        )
        if rows:
            return rows[0]
        if self.hybrid is not None and self.mongo is not None:
            try:
                return self.mongo.driver_credentials(username)
            except Exception:
                return None
        return None

    def set_session(self, username, token):
        if self.mongo_only and self.mongo is not None:
            self.mongo.set_driver_session(username, token)
            return
        sess_hash = token_hash(token)
        self.execute("UPDATE driver_accounts SET session_hash = ? WHERE username = ?", (sess_hash, username))
        if self.hybrid is not None:
            self.hybrid.outbox.enqueue(
                entity_type="driver_account",
                entity_id=username,
                operation="set_session",
                payload={"username": username, "session_hash": sess_hash},
            )
            self.hybrid.coordinator.try_sync_fast_path()

    def revoke_session(self, token):
        if self.mongo_only and self.mongo is not None:
            self.mongo.revoke_driver_session(token)
            return
        sess_hash = token_hash(token)
        self.execute("UPDATE driver_accounts SET session_hash = NULL WHERE session_hash = ?", (sess_hash,))
        if self.hybrid is not None:
            self.hybrid.outbox.enqueue(
                entity_type="driver_account",
                entity_id=sess_hash,
                operation="revoke_session",
                payload={"session_hash": sess_hash},
            )
            self.hybrid.coordinator.try_sync_fast_path()

    def find(self, *, username=None, token=None):
        if self.mongo_only and self.mongo is not None:
            return self.mongo.find_driver(username=username, token=token)
        if username is not None:
            rows = self.execute("SELECT username, name, vehicle_id, offer_json FROM driver_accounts WHERE username = ?", (username,), rows=True)
        else:
            rows = self.execute("SELECT username, name, vehicle_id, offer_json FROM driver_accounts WHERE session_hash = ?", (token_hash(token),), rows=True)
        if rows:
            return self.decode(rows[0])
        if self.hybrid is not None and self.mongo is not None:
            try:
                return self.mongo.find_driver(username=username, token=token)
            except Exception:
                return None
        return None

    def find_by_vehicle(self, vehicle_id: str):
        if self.mongo_only and self.mongo is not None:
            return self.mongo.find_driver_by_vehicle(vehicle_id)
        rows = self.execute(
            "SELECT username, name, vehicle_id, offer_json FROM driver_accounts WHERE UPPER(vehicle_id) = UPPER(?) ORDER BY username LIMIT 1",
            (vehicle_id.strip(),),
            rows=True,
        )
        if rows:
            return self.decode(rows[0])
        if self.hybrid is not None and self.mongo is not None:
            try:
                return self.mongo.find_driver_by_vehicle(vehicle_id)
            except Exception:
                return None
        return None

    def list(self):
        if self.mongo_only and self.mongo is not None:
            return self.mongo.list_drivers()
        local_list = [self.decode(row) for row in self.execute(
            "SELECT username, name, vehicle_id, offer_json FROM driver_accounts ORDER BY name, username", rows=True,
        )]
        if local_list:
            return local_list
        if self.hybrid is not None and self.mongo is not None:
            try:
                return self.mongo.list_drivers()
            except Exception:
                return local_list
        return local_list

    def update_offer(self, username, previous, offer):
        if self.mongo_only and self.mongo is not None:
            return self.mongo.update_driver_offer(username, previous, offer)
        encoded = json.dumps(offer, sort_keys=True)
        updated = self.execute(
            """UPDATE driver_accounts SET offer_json = ? WHERE username = ?
               AND (offer_json = ? OR (offer_json IS NULL AND CAST(? AS TEXT) IS NULL))""",
            (encoded, username, previous, previous),
        )
        if updated and self.hybrid is not None:
            self.hybrid.outbox.enqueue(
                entity_type="driver_account",
                entity_id=username,
                operation="update_offer",
                payload={"username": username, "offer_json": encoded},
            )
            self.hybrid.coordinator.try_sync_fast_path()
        return updated

    def trip_secret(self, trip_id: str) -> str | None:
        if self.mongo_only and self.mongo is not None:
            return self.mongo.trip_secret(trip_id)
        rows = self.execute("SELECT secret FROM driver_trip_access WHERE trip_id = ?", (trip_id,), rows=True)
        if rows:
            return rows[0]["secret"]
        if self.hybrid is not None and self.mongo is not None:
            try:
                return self.mongo.trip_secret(trip_id)
            except Exception:
                return None
        return None

    def ensure_trip_secret(self, trip_id: str) -> str:
        if self.mongo_only and self.mongo is not None:
            return self.mongo.ensure_trip_secret(trip_id)
        generated = secrets.token_hex(32)
        inserted = self.execute(
            "INSERT INTO driver_trip_access (trip_id, secret) VALUES (?, ?) ON CONFLICT (trip_id) DO NOTHING",
            (trip_id, generated),
        )
        secret = self.trip_secret(trip_id)
        if secret is None:
            raise RuntimeError("Trip access secret could not be stored")
        if inserted and self.hybrid is not None:
            self.hybrid.outbox.enqueue(
                entity_type="trip_secret",
                entity_id=trip_id,
                operation="upsert",
                payload={"trip_id": trip_id, "secret": secret},
            )
            self.hybrid.coordinator.try_sync_fast_path()
        return secret

    @staticmethod
    def decode(row):
        row["offer"] = json.loads(row["offer_json"]) if row["offer_json"] else None
        return row
