"""Persistence for driver accounts, dispatch offers, and trip access."""

import hashlib
import json
import secrets
from contextlib import contextmanager

from haulowl.infra.incident_store import SQLiteIncidentStore
from haulowl.infra.postgres_incident_store import PostgresIncidentStore


def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1).hex()


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


class DriverAccounts:
    def __init__(self, incidents):
        self.database = incidents if isinstance(incidents, (SQLiteIncidentStore, PostgresIncidentStore)) else SQLiteIncidentStore()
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
        salt = secrets.token_hex(16)
        return self.execute(
            """INSERT INTO driver_accounts (username, name, salt, password_hash, session_hash, vehicle_id)
               VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (username) DO NOTHING""",
            (username, name, salt, password_hash(password, salt), token_hash(token), vehicle_id),
        )

    def credentials(self, username):
        rows = self.execute(
            "SELECT salt, password_hash FROM driver_accounts WHERE username = ?", (username,), rows=True,
        )
        return rows[0] if rows else None

    def set_session(self, username, token):
        self.execute("UPDATE driver_accounts SET session_hash = ? WHERE username = ?", (token_hash(token), username))

    def revoke_session(self, token):
        self.execute("UPDATE driver_accounts SET session_hash = NULL WHERE session_hash = ?", (token_hash(token),))

    def find(self, *, username=None, token=None):
        if username is not None:
            rows = self.execute("SELECT username, name, vehicle_id, offer_json FROM driver_accounts WHERE username = ?", (username,), rows=True)
        else:
            rows = self.execute("SELECT username, name, vehicle_id, offer_json FROM driver_accounts WHERE session_hash = ?", (token_hash(token),), rows=True)
        return self.decode(rows[0]) if rows else None

    def find_by_vehicle(self, vehicle_id: str):
        rows = self.execute(
            "SELECT username, name, vehicle_id, offer_json FROM driver_accounts WHERE UPPER(vehicle_id) = UPPER(?) ORDER BY username LIMIT 1",
            (vehicle_id.strip(),),
            rows=True,
        )
        return self.decode(rows[0]) if rows else None

    def list(self):
        return [self.decode(row) for row in self.execute(
            "SELECT username, name, vehicle_id, offer_json FROM driver_accounts ORDER BY name, username", rows=True,
        )]

    def update_offer(self, username, previous, offer):
        return self.execute(
            """UPDATE driver_accounts SET offer_json = ? WHERE username = ?
               AND (offer_json = ? OR (offer_json IS NULL AND CAST(? AS TEXT) IS NULL))""",
            (json.dumps(offer, sort_keys=True), username, previous, previous),
        )

    def trip_secret(self, trip_id: str) -> str | None:
        rows = self.execute("SELECT secret FROM driver_trip_access WHERE trip_id = ?", (trip_id,), rows=True)
        return rows[0]["secret"] if rows else None

    def ensure_trip_secret(self, trip_id: str) -> str:
        self.execute(
            "INSERT INTO driver_trip_access (trip_id, secret) VALUES (?, ?) ON CONFLICT (trip_id) DO NOTHING",
            (trip_id, secrets.token_hex(32)),
        )
        secret = self.trip_secret(trip_id)
        if secret is None:
            raise RuntimeError("Trip access secret could not be stored")
        return secret

    @staticmethod
    def decode(row):
        row["offer"] = json.loads(row["offer_json"]) if row["offer_json"] else None
        return row
