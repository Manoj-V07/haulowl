"""Incident and profile persistence store with (vehicle_id, incident_domain) correlation."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Protocol

from haulowl.schemas.incident import IncidentDomain, IncidentRecord, IncidentStatus
from haulowl.schemas.profile import VehicleShipmentProfile


class ProfileOwnershipConflict(ValueError):
    """A profile identifier is already registered for a different vehicle."""


class IncidentStore(Protocol):
    """Storage protocol for vehicle profiles and domain-correlated incidents."""

    def save_profile(self, profile: VehicleShipmentProfile) -> None: ...
    def get_profile(self, vehicle_id: str) -> Optional[VehicleShipmentProfile]: ...
    def list_profiles(self) -> list[VehicleShipmentProfile]: ...
    def open_or_correlate_incident(
        self,
        *,
        vehicle_id: str,
        incident_domain: IncidentDomain,
        summary: str,
        latitude: float | None,
        longitude: float | None,
        timestamp: datetime,
        driver_report: Optional[str] = None,
        fault_codes: Optional[list[str]] = None,
        payload_patch: Optional[dict[str, Any]] = None,
    ) -> tuple[IncidentRecord, bool]: ...
    def get_incident(self, incident_id: str) -> Optional[IncidentRecord]: ...
    def list_open_incidents(
        self, vehicle_id: Optional[str] = None
    ) -> list[IncidentRecord]: ...
    def list_incidents(
        self, vehicle_id: Optional[str] = None, include_closed: bool = True
    ) -> list[IncidentRecord]: ...
    def close_incident(
        self, incident_id: str, closed_at: Optional[datetime] = None
    ) -> IncidentRecord: ...
    def set_recovery_status(self, incident_id: str, status: IncidentStatus) -> None: ...


class SQLiteIncidentStore:
    """Transactional SQLite incident store enforcing composite open-incident uniqueness."""

    def __init__(self, db_path: str | Path = ":memory:") -> None:
        self._db_path = str(db_path)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            location_is_required = any(
                row["name"] == "latitude" and row["notnull"]
                for row in self._conn.execute("PRAGMA table_info(incidents)")
            )
            self._conn.executescript(
                "PRAGMA journal_mode=WAL;"
            )
            migration = (
                "DROP INDEX IF EXISTS uq_open_incident_vehicle_domain;"
                "ALTER TABLE incidents RENAME TO incidents_phase0;"
                if location_is_required else ""
            )
            copy_existing = (
                "INSERT INTO incidents SELECT * FROM incidents_phase0; DROP TABLE incidents_phase0;"
                if location_is_required else ""
            )
            self._conn.executescript(
                "BEGIN IMMEDIATE;" + migration + """
                CREATE TABLE IF NOT EXISTS vehicle_profiles (
                    profile_id TEXT PRIMARY KEY,
                    vehicle_id TEXT NOT NULL UNIQUE,
                    profile_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS incidents (
                    incident_id TEXT PRIMARY KEY,
                    vehicle_id TEXT NOT NULL,
                    incident_domain TEXT NOT NULL,
                    status TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    latitude REAL,
                    longitude REAL,
                    driver_reports_json TEXT NOT NULL,
                    fault_codes_json TEXT NOT NULL,
                    latest_payload_json TEXT NOT NULL,
                    opened_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    closed_at TEXT
                );

                CREATE UNIQUE INDEX IF NOT EXISTS uq_open_incident_vehicle_domain
                    ON incidents (vehicle_id, incident_domain)
                    WHERE status <> 'CLOSED';

                CREATE TABLE IF NOT EXISTS vehicle_routes_cache (
                    vehicle_id TEXT PRIMARY KEY,
                    route_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS vehicle_telemetry_cache (
                    vehicle_id TEXT PRIMARY KEY,
                    telemetry_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS driver_trips (
                    trip_id TEXT PRIMARY KEY,
                    vehicle_id TEXT NOT NULL,
                    route_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    trip_json TEXT NOT NULL,
                    assigned_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_driver_trips_vehicle_updated
                    ON driver_trips (vehicle_id, updated_at DESC);
                """ + copy_existing + "COMMIT;"
            )
            self._conn.commit()

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            self._conn.close()

    def save_profile(self, profile: VehicleShipmentProfile) -> None:
        """Persist or replace the active profile for a vehicle."""
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            result = self._conn.execute(
                """
                INSERT INTO vehicle_profiles (profile_id, vehicle_id, profile_json, created_at)
                SELECT ?, ?, ?, ?
                WHERE NOT EXISTS (
                    SELECT 1 FROM vehicle_profiles WHERE profile_id = ? AND vehicle_id <> ?
                )
                ON CONFLICT(vehicle_id) DO UPDATE SET
                    profile_id = excluded.profile_id,
                    profile_json = excluded.profile_json
                """,
                (
                    profile.profile_id,
                    profile.vehicle_id,
                    profile.model_dump_json(),
                    now_iso,
                    profile.profile_id,
                    profile.vehicle_id,
                ),
            )
            if result.rowcount == 0:
                raise ProfileOwnershipConflict("Profile ID already belongs to a different vehicle")

    def get_profile(self, vehicle_id: str) -> Optional[VehicleShipmentProfile]:
        """Fetch the active profile for a vehicle."""
        with self._lock:
            row = self._conn.execute(
                "SELECT profile_json FROM vehicle_profiles WHERE vehicle_id = ?",
                (vehicle_id,),
            ).fetchone()
        if row is None:
            return None
        return VehicleShipmentProfile.model_validate_json(row["profile_json"])

    def list_profiles(self) -> list[VehicleShipmentProfile]:
        """List all registered active vehicle shipment profiles."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT profile_json FROM vehicle_profiles ORDER BY created_at DESC, vehicle_id ASC"
            ).fetchall()
        return [VehicleShipmentProfile.model_validate_json(r["profile_json"]) for r in rows]

    def open_or_correlate_incident(
        self,
        *,
        vehicle_id: str,
        incident_domain: IncidentDomain,
        summary: str,
        latitude: float | None,
        longitude: float | None,
        timestamp: datetime,
        driver_report: Optional[str] = None,
        fault_codes: Optional[list[str]] = None,
        payload_patch: Optional[dict[str, Any]] = None,
    ) -> tuple[IncidentRecord, bool]:
        """Open a new incident or correlate onto an open one in the same (vehicle_id, domain).

        Returns (IncidentRecord, created_new).
        """
        ts_iso = timestamp.isoformat()
        with self._lock:
            self._conn.execute("BEGIN IMMEDIATE")
            try:
                existing = self._conn.execute(
                    """
                    SELECT * FROM incidents
                    WHERE vehicle_id = ? AND incident_domain = ? AND status <> 'CLOSED'
                    """,
                    (vehicle_id, incident_domain.value),
                ).fetchone()

                if existing is None:
                    incident_id = f"INC-{uuid.uuid4().hex[:10].upper()}"
                    reports = [driver_report] if driver_report else []
                    codes = list(dict.fromkeys(fault_codes or []))
                    payload = dict(payload_patch or {})
                    self._conn.execute(
                        """
                        INSERT INTO incidents (
                            incident_id, vehicle_id, incident_domain, status, summary,
                            latitude, longitude, driver_reports_json, fault_codes_json,
                            latest_payload_json, opened_at, updated_at, closed_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                        """,
                        (
                            incident_id,
                            vehicle_id,
                            incident_domain.value,
                            IncidentStatus.OPEN.value,
                            summary,
                            latitude,
                            longitude,
                            json.dumps(reports),
                            json.dumps(codes),
                            json.dumps(payload),
                            ts_iso,
                            ts_iso,
                        ),
                    )
                    self._conn.commit()
                    return (
                        IncidentRecord(
                            incident_id=incident_id,
                            vehicle_id=vehicle_id,
                            incident_domain=incident_domain,
                            status=IncidentStatus.OPEN,
                            summary=summary,
                            latitude=latitude,
                            longitude=longitude,
                            driver_reports=reports,
                            fault_codes=codes,
                            latest_payload=payload,
                            opened_at=timestamp,
                            updated_at=timestamp,
                            closed_at=None,
                        ),
                        True,
                    )

                reports = json.loads(existing["driver_reports_json"])
                if driver_report and driver_report not in reports:
                    reports.append(driver_report)

                codes = json.loads(existing["fault_codes_json"])
                for code in fault_codes or []:
                    if code not in codes:
                        codes.append(code)

                updated_at = datetime.fromisoformat(existing["updated_at"])
                new_stamp = timestamp if timestamp.utcoffset() is not None else timestamp.replace(tzinfo=timezone.utc)
                old_stamp = updated_at if updated_at.utcoffset() is not None else updated_at.replace(tzinfo=timezone.utc)
                newer = new_stamp >= old_stamp
                payload = json.loads(existing["latest_payload_json"])
                if newer and payload_patch:
                    payload.update(payload_patch)

                merged_summary = summary if newer and summary else existing["summary"]
                latitude = latitude if newer and latitude is not None else existing["latitude"]
                longitude = longitude if newer and longitude is not None else existing["longitude"]
                timestamp = timestamp if newer else updated_at
                ts_iso = timestamp.isoformat()
                self._conn.execute(
                    """
                    UPDATE incidents
                    SET summary = ?,
                        latitude = ?,
                        longitude = ?,
                        driver_reports_json = ?,
                        fault_codes_json = ?,
                        latest_payload_json = ?,
                        updated_at = ?
                    WHERE incident_id = ?
                    """,
                    (
                        merged_summary,
                        latitude,
                        longitude,
                        json.dumps(reports),
                        json.dumps(codes),
                        json.dumps(payload),
                        ts_iso,
                        existing["incident_id"],
                    ),
                )
                self._conn.commit()
                return (
                    IncidentRecord(
                        incident_id=existing["incident_id"],
                        vehicle_id=vehicle_id,
                        incident_domain=incident_domain,
                        status=IncidentStatus(existing["status"]),
                        summary=merged_summary,
                        latitude=latitude,
                        longitude=longitude,
                        driver_reports=reports,
                        fault_codes=codes,
                        latest_payload=payload,
                        opened_at=datetime.fromisoformat(existing["opened_at"]),
                        updated_at=timestamp,
                        closed_at=None,
                    ),
                    False,
                )
            except Exception:
                self._conn.rollback()
                raise

    def get_incident(self, incident_id: str) -> Optional[IncidentRecord]:
        """Retrieve a single incident by ID."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM incidents WHERE incident_id = ?",
                (incident_id,),
            ).fetchone()
        return self._row_to_record(row) if row is not None else None

    def list_open_incidents(
        self, vehicle_id: Optional[str] = None
    ) -> list[IncidentRecord]:
        """List all non-closed incidents, optionally filtered by vehicle."""
        return self.list_incidents(vehicle_id=vehicle_id, include_closed=False)

    def list_incidents(
        self, vehicle_id: Optional[str] = None, include_closed: bool = True
    ) -> list[IncidentRecord]:
        """List incidents ordered by opened_at, optionally including closed ones."""
        with self._lock:
            clauses = []
            params: list[Any] = []
            if not include_closed:
                clauses.append("status <> 'CLOSED'")
            if vehicle_id is not None:
                clauses.append("vehicle_id = ?")
                params.append(vehicle_id)
            where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
            rows = self._conn.execute(
                f"SELECT * FROM incidents {where} ORDER BY opened_at ASC",
                params,
            ).fetchall()
        return [self._row_to_record(r) for r in rows]

    def close_incident(
        self, incident_id: str, closed_at: Optional[datetime] = None
    ) -> IncidentRecord:
        """Mark an incident CLOSED and return the updated record."""
        close_dt = closed_at or datetime.now(timezone.utc)
        close_iso = close_dt.isoformat()
        with self._lock:
            cur = self._conn.execute(
                """
                UPDATE incidents
                SET status = 'CLOSED', closed_at = ?, updated_at = ?
                WHERE incident_id = ?
                """,
                (close_iso, close_iso, incident_id),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Unknown incident_id: {incident_id}")
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM incidents WHERE incident_id = ?", (incident_id,)
            ).fetchone()
        assert row is not None
        return self._row_to_record(row)

    def set_recovery_status(self, incident_id: str, status: IncidentStatus) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE incidents SET status = ? WHERE incident_id = ? AND status <> 'CLOSED'",
                (status.value, incident_id),
            )

    def save_route_cache(self, vehicle_id: str, route_json: str) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO vehicle_routes_cache (vehicle_id, route_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(vehicle_id) DO UPDATE SET
                    route_json = excluded.route_json,
                    updated_at = excluded.updated_at
                """,
                (vehicle_id, route_json, now_iso),
            )

    def list_route_caches(self) -> dict[str, str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT vehicle_id, route_json FROM vehicle_routes_cache"
            ).fetchall()
        return {r["vehicle_id"]: r["route_json"] for r in rows}

    def save_telemetry_cache(self, vehicle_id: str, telemetry_json: str) -> None:
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO vehicle_telemetry_cache (vehicle_id, telemetry_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(vehicle_id) DO UPDATE SET
                    telemetry_json = excluded.telemetry_json,
                    updated_at = excluded.updated_at
                """,
                (vehicle_id, telemetry_json, now_iso),
            )

    def get_telemetry_cache(self, vehicle_id: str) -> Optional[str]:
        with self._lock:
            row = self._conn.execute(
                "SELECT telemetry_json FROM vehicle_telemetry_cache WHERE vehicle_id = ?",
                (vehicle_id,),
            ).fetchone()
        return row["telemetry_json"] if row else None

    def save_trip(self, trip: dict[str, Any]) -> dict[str, Any]:
        """Persist or update a driver trip record."""
        now_iso = datetime.now(timezone.utc).isoformat()
        trip_id = str(trip["trip_id"])
        vehicle_id = str(trip["vehicle_id"])
        route_id = str(trip["route_id"])
        status = str(trip["status"])
        assigned_at = str(trip.get("assigned_at") or now_iso)
        payload = json.dumps(trip)
        with self._lock, self._conn:
            if status in ("ASSIGNED", "IN_PROGRESS"):
                existing_active = self._conn.execute(
                    """
                    SELECT trip_id, trip_json FROM driver_trips
                    WHERE vehicle_id = ? AND trip_id <> ? AND status IN ('ASSIGNED', 'IN_PROGRESS')
                    """,
                    (vehicle_id, trip_id),
                ).fetchall()
                for row in existing_active:
                    old = json.loads(row["trip_json"])
                    old["status"] = "CANCELLED"
                    old["cancelled_at"] = now_iso
                    self._conn.execute(
                        """
                        UPDATE driver_trips
                        SET status = 'CANCELLED', trip_json = ?, updated_at = ?
                        WHERE trip_id = ?
                        """,
                        (json.dumps(old), now_iso, row["trip_id"]),
                    )
            self._conn.execute(
                """
                INSERT INTO driver_trips (trip_id, vehicle_id, route_id, status, trip_json, assigned_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(trip_id) DO UPDATE SET
                    route_id = excluded.route_id,
                    status = excluded.status,
                    trip_json = excluded.trip_json,
                    updated_at = excluded.updated_at
                """,
                (trip_id, vehicle_id, route_id, status, payload, assigned_at, now_iso),
            )
        return trip

    def get_active_trip(self, vehicle_id: str) -> Optional[dict[str, Any]]:
        """Return the active (ASSIGNED or IN_PROGRESS) trip for a vehicle, if any."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT trip_json FROM driver_trips
                WHERE vehicle_id = ? AND status IN ('ASSIGNED', 'IN_PROGRESS')
                ORDER BY updated_at DESC, rowid DESC
                LIMIT 1
                """,
                (vehicle_id,),
            ).fetchone()
        return json.loads(row["trip_json"]) if row else None

    def list_trips(
        self, vehicle_id: Optional[str] = None, limit: int = 20
    ) -> list[dict[str, Any]]:
        """List recent trips, optionally filtered by vehicle_id."""
        with self._lock:
            if vehicle_id is not None:
                rows = self._conn.execute(
                    """
                    SELECT trip_json FROM driver_trips
                    WHERE vehicle_id = ?
                    ORDER BY assigned_at DESC, rowid DESC
                    LIMIT ?
                    """,
                    (vehicle_id, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT trip_json FROM driver_trips
                    ORDER BY assigned_at DESC, rowid DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
        return [json.loads(r["trip_json"]) for r in rows]

    @staticmethod
    def _row_to_record(row: sqlite3.Row) -> IncidentRecord:
        return IncidentRecord(
            incident_id=row["incident_id"],
            vehicle_id=row["vehicle_id"],
            incident_domain=IncidentDomain(row["incident_domain"]),
            status=IncidentStatus(row["status"]),
            summary=row["summary"],
            latitude=row["latitude"],
            longitude=row["longitude"],
            driver_reports=json.loads(row["driver_reports_json"]),
            fault_codes=json.loads(row["fault_codes_json"]),
            latest_payload=json.loads(row["latest_payload_json"]),
            opened_at=datetime.fromisoformat(row["opened_at"]),
            updated_at=datetime.fromisoformat(row["updated_at"]),
            closed_at=(
                datetime.fromisoformat(row["closed_at"])
                if row["closed_at"] is not None
                else None
            ),
        )
