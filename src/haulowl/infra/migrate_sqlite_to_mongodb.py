"""Safe, idempotent migration utility transferring SQLite records into MongoDB Atlas."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from haulowl.infra.mongodb_client import MongoClientManager, sanitize_mongo_error
from haulowl.infra.mongodb_incident_store import MongoIncidentStore, _as_utc, _geo_point
from haulowl.infra.mongodb_lock_manager import MongoResourceLockManager
from haulowl.infra.mongodb_stores import MongoAccountStore, MongoAuditStore
from haulowl.schemas.profile import VehicleShipmentProfile

log = logging.getLogger(__name__)


@dataclass
class CollectionMigrationStats:
    """Per-collection migration outcome counters."""

    migrated: int = 0
    skipped: int = 0
    failed: int = 0


@dataclass
class MigrationReport:
    """Full summary returned by migrate_sqlite_to_mongodb."""

    dry_run: bool
    detected_files: dict[str, str]
    collections: dict[str, CollectionMigrationStats] = field(default_factory=dict)
    failures: list[dict[str, str]] = field(default_factory=list)

    def stats_for(self, name: str) -> CollectionMigrationStats:
        return self.collections.setdefault(name, CollectionMigrationStats())

    def to_dict(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "detected_files": dict(self.detected_files),
            "collections": {
                name: {
                    "migrated": st.migrated,
                    "skipped": st.skipped,
                    "failed": st.failed,
                }
                for name, st in self.collections.items()
            },
            "failures": list(self.failures),
        }


def discover_sqlite_files(
    *,
    base_dir: str | Path = ".",
    sqlite_path: Optional[str | Path] = None,
    audit_path: Optional[str | Path] = None,
    locks_path: Optional[str | Path] = None,
) -> dict[str, Path]:
    """Detect existing SQLite database files without modifying or deleting them."""
    root = Path(base_dir)
    candidates: dict[str, list[Path]] = {
        "main": (
            [Path(sqlite_path)]
            if sqlite_path is not None
            else [
                Path(os.getenv("HAULOWL_SQLITE_PATH", str(root / "haulowl.db"))),
                root / "haulowl.db",
                root / "haulowl_phase0.db",
            ]
        ),
        "audit": (
            [Path(audit_path)]
            if audit_path is not None
            else [
                Path(os.getenv("HAULOWL_AUDIT_PATH", str(root / "haulowl-audit.db"))),
                root / "haulowl-audit.db",
            ]
        ),
        "locks": (
            [Path(locks_path)]
            if locks_path is not None
            else [
                Path(os.getenv("HAULOWL_RESCUE_LOCK_PATH", str(root / "haulowl-rescue-locks.db"))),
                root / "haulowl-rescue-locks.db",
            ]
        ),
    }

    found: dict[str, Path] = {}
    for role, paths in candidates.items():
        for path in paths:
            if path.is_file():
                found[role] = path
                break
    return found


def _open_readonly(path: Path) -> sqlite3.Connection:
    uri = f"{path.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _tables_in(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {str(r["name"]) for r in rows}


def _is_duplicate_error(exc: Exception) -> bool:
    return getattr(exc, "code", None) == 11000 or type(exc).__name__ == "DuplicateKeyError"


def _parse_iso(value: Optional[str]) -> Optional[datetime]:
    if value is None:
        return None
    return _as_utc(datetime.fromisoformat(value))


def migrate_sqlite_to_mongodb(
    manager: MongoClientManager,
    *,
    base_dir: str | Path = ".",
    sqlite_path: Optional[str | Path] = None,
    audit_path: Optional[str | Path] = None,
    locks_path: Optional[str | Path] = None,
    node_id: Optional[str] = None,
    include_caches: bool = False,
    dry_run: bool = False,
    now: Optional[datetime] = None,
    ensure_indexes: bool = True,
) -> MigrationReport:
    """Idempotently migrate SQLite HaulOwl records to MongoDB Atlas."""
    current_time = _as_utc(now) if now is not None else datetime.now(timezone.utc)
    detected = discover_sqlite_files(
        base_dir=base_dir,
        sqlite_path=sqlite_path,
        audit_path=audit_path,
        locks_path=locks_path,
    )
    report = MigrationReport(
        dry_run=dry_run,
        detected_files={role: str(path) for role, path in detected.items()},
    )

    incident_store = MongoIncidentStore(manager, ensure_indexes=(ensure_indexes and not dry_run))
    lock_mgr = MongoResourceLockManager(manager, ensure_indexes=(ensure_indexes and not dry_run))
    account_store = MongoAccountStore(manager, ensure_indexes=(ensure_indexes and not dry_run))
    audit_store = MongoAuditStore(manager, ensure_indexes=(ensure_indexes and not dry_run))

    resolved_node_id = node_id or "sqlite-migrated"

    def _run_record(
        collection_name: str,
        record_id: str,
        fn: Callable[[], bool],
    ) -> None:
        stats = report.stats_for(collection_name)
        try:
            inserted = fn()
            if inserted:
                stats.migrated += 1
            else:
                stats.skipped += 1
        except Exception as exc:
            stats.failed += 1
            sanitized = sanitize_mongo_error(exc, manager.config.uri)
            log.warning(
                "migration_record_failed collection=%s record_id=%s error=%s",
                collection_name,
                record_id,
                sanitized,
            )
            report.failures.append(
                {
                    "collection": collection_name,
                    "record_id": record_id,
                    "error": sanitized,
                }
            )

    if "main" in detected:
        conn = _open_readonly(detected["main"])
        try:
            tables = _tables_in(conn)
            if "sync_meta" in tables and node_id is None:
                row = conn.execute("SELECT value FROM sync_meta WHERE key = 'node_id'").fetchone()
                if row is not None and row["value"]:
                    resolved_node_id = str(row["value"])

            if "vehicle_profiles" in tables:
                for row in conn.execute("SELECT * FROM vehicle_profiles"):
                    def _migrate_profile(r=row) -> bool:
                        profile = VehicleShipmentProfile.model_validate_json(r["profile_json"])
                        if dry_run:
                            return incident_store._profiles.find_one({"profile_id": profile.profile_id}) is None
                        if incident_store._profiles.find_one({"profile_id": profile.profile_id}) is not None:
                            return False
                        created_at = _parse_iso(r["created_at"]) or current_time
                        doc = {
                            "profile_id": profile.profile_id,
                            "vehicle_id": profile.vehicle_id,
                            "body_type": profile.body_type.value,
                            "powertrain": profile.powertrain.value,
                            "delivery_deadline": _as_utc(profile.delivery_deadline),
                            "profile": profile.model_dump(mode="json"),
                            "created_at": created_at,
                            "updated_at": created_at,
                        }
                        incident_store._profiles.insert_one(doc)
                        return True

                    _run_record("profiles", str(row["profile_id"]), _migrate_profile)

            if "incidents" in tables:
                for row in conn.execute("SELECT * FROM incidents ORDER BY opened_at ASC"):
                    def _migrate_incident(r=row) -> bool:
                        inc_id = str(r["incident_id"])
                        if incident_store._incidents.find_one({"incident_id": inc_id}) is not None:
                            return False
                        if dry_run:
                            return True
                        doc: dict[str, Any] = {
                            "incident_id": inc_id,
                            "vehicle_id": str(r["vehicle_id"]),
                            "incident_domain": str(r["incident_domain"]),
                            "status": str(r["status"]),
                            "is_open": str(r["status"]) != "CLOSED",
                            "summary": str(r["summary"]),
                            "latitude": r["latitude"],
                            "longitude": r["longitude"],
                            "driver_reports": json.loads(r["driver_reports_json"]),
                            "fault_codes": json.loads(r["fault_codes_json"]),
                            "latest_payload": json.loads(r["latest_payload_json"]),
                            "opened_at": _parse_iso(r["opened_at"]) or current_time,
                            "updated_at": _parse_iso(r["updated_at"]) or current_time,
                            "closed_at": _parse_iso(r["closed_at"]),
                        }
                        geo = _geo_point(doc["latitude"], doc["longitude"])
                        if geo is not None:
                            doc["location"] = geo
                        try:
                            incident_store._incidents.insert_one(doc)
                        except Exception as exc:
                            if _is_duplicate_error(exc):
                                return False
                            raise
                        return True

                    _run_record("incidents", str(row["incident_id"]), _migrate_incident)

            if "driver_trips" in tables:
                for row in conn.execute("SELECT * FROM driver_trips ORDER BY assigned_at ASC"):
                    def _migrate_trip(r=row) -> bool:
                        trip_id = str(r["trip_id"])
                        if incident_store._trips.find_one({"trip_id": trip_id}) is not None:
                            return False
                        if dry_run:
                            return True
                        trip = json.loads(r["trip_json"])
                        doc = {
                            "trip_id": trip_id,
                            "vehicle_id": str(r["vehicle_id"]),
                            "route_id": str(r["route_id"]),
                            "status": str(r["status"]),
                            "trip": trip,
                            "assigned_at": _parse_iso(r["assigned_at"]) or current_time,
                            "updated_at": _parse_iso(r["updated_at"]) or current_time,
                        }
                        incident_store._trips.insert_one(doc)
                        return True

                    _run_record("driver_trips", str(row["trip_id"]), _migrate_trip)

            if "driver_accounts" in tables:
                for row in conn.execute("SELECT * FROM driver_accounts"):
                    def _migrate_driver(r=row) -> bool:
                        uname = str(r["username"])
                        existing = account_store._drivers.find_one(
                            {"account_type": "driver", "role": "", "username": uname}
                        )
                        if existing is not None:
                            return False
                        if dry_run:
                            return True
                        doc: dict[str, Any] = {
                            "account_type": "driver",
                            "role": "",
                            "username": uname,
                            "name": str(r["name"]),
                            "salt": str(r["salt"]),
                            "password_hash": str(r["password_hash"]),
                            "vehicle_id": r["vehicle_id"],
                            "offer_json": r["offer_json"],
                            "updated_at": current_time,
                        }
                        if r["session_hash"] is not None:
                            doc["session_hash"] = str(r["session_hash"])
                        account_store._drivers.insert_one(doc)
                        return True

                    _run_record("drivers", f"driver:{row['username']}", _migrate_driver)

            if "driver_trip_access" in tables:
                for row in conn.execute("SELECT * FROM driver_trip_access"):
                    def _migrate_trip_secret(r=row) -> bool:
                        trip_id = str(r["trip_id"])
                        if account_store._drivers.find_one({"account_type": "trip_access", "trip_id": trip_id}) is not None:
                            return False
                        if dry_run:
                            return True
                        account_store._drivers.insert_one(
                            {
                                "account_type": "trip_access",
                                "trip_id": trip_id,
                                "secret": str(r["secret"]),
                                "created_at": current_time,
                            }
                        )
                        return True

                    _run_record("drivers", f"trip_access:{row['trip_id']}", _migrate_trip_secret)

            if "staff_accounts" in tables:
                for row in conn.execute("SELECT * FROM staff_accounts"):
                    def _migrate_staff(r=row) -> bool:
                        role, uname = str(r["role"]), str(r["username"])
                        if account_store._drivers.find_one({"account_type": "staff", "role": role, "username": uname}) is not None:
                            return False
                        if dry_run:
                            return True
                        return account_store.register_staff(
                            role, uname, str(r["name"]), str(r["salt"]), str(r["password_hash"])
                        ) == 1

                    _run_record("drivers", f"staff:{row['role']}:{row['username']}", _migrate_staff)

            if "staff_sessions" in tables:
                now_ts = int(current_time.timestamp())
                for row in conn.execute("SELECT * FROM staff_sessions WHERE expires_at > ?", (now_ts,)):
                    def _migrate_staff_session(r=row) -> bool:
                        shash = str(r["session_hash"])
                        if account_store._drivers.find_one({"account_type": "staff_session", "session_hash": shash}) is not None:
                            return False
                        if dry_run:
                            return True
                        account_store._drivers.insert_one(
                            {
                                "account_type": "staff_session",
                                "session_hash": shash,
                                "role": str(r["role"]),
                                "expires_at_ts": int(r["expires_at"]),
                                "expires_at": datetime.fromtimestamp(int(r["expires_at"]), tz=timezone.utc),
                            }
                        )
                        return True

                    _run_record("drivers", "staff_session:<redacted>", _migrate_staff_session)

            if include_caches and "vehicle_routes_cache" in tables:
                for row in conn.execute("SELECT * FROM vehicle_routes_cache"):
                    def _migrate_route_cache(r=row) -> bool:
                        vid = str(r["vehicle_id"])
                        if incident_store._route_cache.find_one({"vehicle_id": vid}) is not None:
                            return False
                        if dry_run:
                            return True
                        incident_store._route_cache.insert_one(
                            {
                                "vehicle_id": vid,
                                "route_json": str(r["route_json"]),
                                "updated_at": _parse_iso(r["updated_at"]) or current_time,
                            }
                        )
                        return True

                    _run_record("route_cache", str(row["vehicle_id"]), _migrate_route_cache)

            if include_caches and "vehicle_telemetry_cache" in tables:
                for row in conn.execute("SELECT * FROM vehicle_telemetry_cache"):
                    def _migrate_telemetry_cache(r=row) -> bool:
                        vid = str(r["vehicle_id"])
                        if incident_store._telemetry.find_one({"vehicle_id": vid}) is not None:
                            return False
                        if dry_run:
                            return True
                        incident_store.save_telemetry_cache(vid, str(r["telemetry_json"]))
                        return True

                    _run_record("telemetry", str(row["vehicle_id"]), _migrate_telemetry_cache)
        finally:
            conn.close()

    if "locks" in detected:
        conn = _open_readonly(detected["locks"])
        try:
            if "resource_locks" in _tables_in(conn):
                for row in conn.execute(
                    "SELECT * FROM resource_locks WHERE expires_at > ?",
                    (current_time.isoformat(),),
                ):
                    def _migrate_lock(r=row) -> bool:
                        lock_id = str(r["lock_id"])
                        if lock_mgr._collection.find_one({"lock_id": lock_id}) is not None:
                            return False
                        if dry_run:
                            return True
                        lock_mgr._collection.insert_one(
                            {
                                "lock_id": lock_id,
                                "provider_resource_id": str(r["provider_resource_id"]),
                                "incident_id": str(r["incident_id"]),
                                "owner_token": str(r["owner_token"]),
                                "window_start": _parse_iso(r["window_start"]),
                                "window_end": _parse_iso(r["window_end"]),
                                "expires_at": _parse_iso(r["expires_at"]),
                            }
                        )
                        return True

                    _run_record("resource_locks", str(row["lock_id"]), _migrate_lock)
        finally:
            conn.close()

    if "audit" in detected:
        conn = _open_readonly(detected["audit"])
        try:
            tables = _tables_in(conn)
            if "audit" in tables:
                for row in conn.execute("SELECT * FROM audit ORDER BY sequence ASC"):
                    def _migrate_audit(r=row) -> bool:
                        seq = int(r["sequence"])
                        digest = str(r["digest"])
                        if (
                            audit_store._audit.find_one({"node_id": resolved_node_id, "sequence": seq}) is not None
                            or audit_store._audit.find_one({"digest": digest}) is not None
                        ):
                            return False
                        if dry_run:
                            return True
                        audit_store.upsert_audit_record(
                            node_id=resolved_node_id,
                            sequence=seq,
                            previous=str(r["previous"]),
                            digest=digest,
                            entry=json.loads(r["entry"]),
                        )
                        return True

                    _run_record("audit_logs", f"{resolved_node_id}:{row['sequence']}", _migrate_audit)

            if "webhook_delivery" in tables:
                for row in conn.execute("SELECT * FROM webhook_delivery"):
                    def _migrate_webhook(r=row) -> bool:
                        bid, op = str(r["booking_id"]), str(r["operation"])
                        if audit_store._webhooks.find_one({"booking_id": bid, "operation": op}) is not None:
                            return False
                        if dry_run:
                            return True
                        audit_store.upsert_webhook_delivery(
                            booking_id=bid,
                            operation=op,
                            resource_id=str(r["resource_id"]),
                            attempts=int(r["attempts"]),
                            state=str(r["state"]),
                            last_error=r["last_error"],
                            updated_at=_parse_iso(r["updated_at"]) or current_time,
                        )
                        return True

                    _run_record("webhook_deliveries", f"{row['booking_id']}:{row['operation']}", _migrate_webhook)
        finally:
            conn.close()

    return report


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Safely migrate HaulOwl SQLite records to MongoDB Atlas (never deletes SQLite files).",
    )
    parser.add_argument("--base-dir", default=".", help="Directory to scan for SQLite databases")
    parser.add_argument("--sqlite-path", default=None, help="Explicit path to main haulowl.db")
    parser.add_argument("--audit-path", default=None, help="Explicit path to haulowl-audit.db")
    parser.add_argument("--locks-path", default=None, help="Explicit path to haulowl-rescue-locks.db")
    parser.add_argument("--node-id", default=None, help="Node ID tag for migrated audit chain entries")
    parser.add_argument("--include-caches", action="store_true", help="Also migrate route/telemetry caches")
    parser.add_argument("--dry-run", action="store_true", help="Inspect SQLite files without writing to Atlas")
    return parser


def main(argv: Optional[Iterable[str]] = None) -> int:
    args = _build_parser().parse_args(list(argv) if argv is not None else None)
    manager = MongoClientManager.from_env()
    try:
        if not args.dry_run:
            manager.verify_connectivity()
        report = migrate_sqlite_to_mongodb(
            manager,
            base_dir=args.base_dir,
            sqlite_path=args.sqlite_path,
            audit_path=args.audit_path,
            locks_path=args.locks_path,
            node_id=args.node_id,
            include_caches=args.include_caches,
            dry_run=args.dry_run,
        )
        print(json.dumps(report.to_dict(), indent=2))
        return 1 if report.failures else 0
    finally:
        manager.close()


if __name__ == "__main__":
    sys.exit(main())
