"""Append-only audit chain and durable webhook delivery state."""

import hashlib
import json
import sqlite3
import threading
from datetime import datetime, timezone


class Journal:
    def __init__(self, path):
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA synchronous=FULL;
            CREATE TABLE IF NOT EXISTS audit (
                sequence INTEGER PRIMARY KEY,
                previous TEXT NOT NULL,
                digest TEXT NOT NULL UNIQUE,
                entry TEXT NOT NULL
            );
            CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
                BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
            CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
                BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
            CREATE TRIGGER IF NOT EXISTS audit_no_replace BEFORE INSERT ON audit
                WHEN EXISTS (SELECT 1 FROM audit WHERE sequence=NEW.sequence OR digest=NEW.digest)
                BEGIN SELECT RAISE(ABORT, 'audit is append-only'); END;
            CREATE TABLE IF NOT EXISTS webhook_delivery (
                booking_id TEXT NOT NULL,
                operation TEXT NOT NULL,
                resource_id TEXT NOT NULL,
                attempts INTEGER NOT NULL,
                state TEXT NOT NULL,
                last_error TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (booking_id, operation)
            );
            CREATE INDEX IF NOT EXISTS webhook_delivery_state ON webhook_delivery(state, updated_at);
        """)

    @staticmethod
    def digest(previous, entry):
        return hashlib.sha256((previous + entry).encode()).hexdigest()

    def append(self, entry):
        data = json.dumps(entry, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        with self.lock, self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute("SELECT digest FROM audit ORDER BY sequence DESC LIMIT 1").fetchone()
            previous = row["digest"] if row else "0" * 64
            digest = self.digest(previous, data)
            self.db.execute("INSERT INTO audit(previous, digest, entry) VALUES (?, ?, ?)", (previous, digest, data))
        return digest

    def verify(self):
        with self.lock:
            previous, count = "0" * 64, 0
            for row in self.db.execute("SELECT * FROM audit ORDER BY sequence"):
                count += 1
                if (row["sequence"] != count or row["previous"] != previous
                        or self.digest(previous, row["entry"]) != row["digest"]):
                    raise ValueError(f"Audit chain is invalid at record {row['sequence']}")
                previous = row["digest"]
            return count, previous

    def webhook(self, booking_id, operation, resource, state, error=None):
        with self.lock, self.db:
            self.db.execute("""
                INSERT INTO webhook_delivery(booking_id,operation,resource_id,attempts,state,last_error,updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(booking_id,operation) DO UPDATE SET
                    attempts=webhook_delivery.attempts + excluded.attempts,
                    state=excluded.state, last_error=excluded.last_error, updated_at=excluded.updated_at
                """, (booking_id, operation, resource, int(state == "sending"), state, error,
                      datetime.now(timezone.utc).isoformat()))

    def dead_letters(self, limit=100):
        with self.lock:
            return [dict(row) for row in self.db.execute("""
                SELECT * FROM webhook_delivery WHERE state IN ('failed', 'sending', 'pending')
                ORDER BY updated_at DESC LIMIT ?
                """, (limit,)).fetchall()]

    def list_entries(self, limit=100, offset=0):
        with self.lock:
            rows = self.db.execute(
                "SELECT sequence, previous, digest, entry FROM audit ORDER BY sequence DESC LIMIT ? OFFSET ?",
                (limit, offset),
            ).fetchall()
        items = []
        for row in rows:
            items.append({
                "sequence": row["sequence"],
                "previous": row["previous"],
                "digest": row["digest"],
                "entry": json.loads(row["entry"]),
            })
        return items

    def delivery_state(self, booking_id, operation):
        with self.lock:
            row = self.db.execute(
                "SELECT state FROM webhook_delivery WHERE booking_id=? AND operation=?", (booking_id, operation),
            ).fetchone()
        return row[0] if row else None

    def close(self):
        with self.lock:
            self.db.close()
