"""MongoDB Atlas implementation of the HaulOwl IncidentStore, trip, and cache contracts."""

from __future__ import annotations

import json
import threading
import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from haulowl.infra.incident_store import ProfileOwnershipConflict
from haulowl.infra.mongodb_client import MongoClientManager
from haulowl.schemas.incident import IncidentDomain, IncidentRecord, IncidentStatus
from haulowl.schemas.profile import VehicleShipmentProfile


def _as_utc(timestamp: datetime) -> datetime:
    if timestamp.utcoffset() is None:
        return timestamp.replace(tzinfo=timezone.utc)
    return timestamp.astimezone(timezone.utc)


def _geo_point(latitude: float | None, longitude: float | None) -> Optional[dict[str, Any]]:
    if latitude is None or longitude is None:
        return None
    return {"type": "Point", "coordinates": [float(longitude), float(latitude)]}


def _is_duplicate_key_error(exc: Exception) -> bool:
    try:
        from pymongo.errors import DuplicateKeyError

        if isinstance(exc, DuplicateKeyError):
            return True
    except ImportError:
        pass
    return getattr(exc, "code", None) == 11000


class MongoIncidentStore:
    """MongoDB Atlas persistence store compatible with the SQLiteIncidentStore contract."""

    def __init__(
        self,
        manager: MongoClientManager,
        *,
        ensure_indexes: bool = True,
    ) -> None:
        self.manager = manager
        self._lock = threading.RLock()
        self._indexes_ready = False
        if ensure_indexes:
            self.ensure_indexes()

    @property
    def _db(self) -> Any:
        return self.manager.database

    @property
    def _profiles(self) -> Any:
        return self._db["profiles"]

    @property
    def _incidents(self) -> Any:
        return self._db["incidents"]

    @property
    def _trips(self) -> Any:
        return self._db["driver_trips"]

    @property
    def _route_cache(self) -> Any:
        return self._db["route_cache"]

    @property
    def _telemetry(self) -> Any:
        return self._db["telemetry"]

    def ensure_indexes(self) -> None:
        """Create required unique, partial unique, query, and geospatial indexes."""
        with self._lock:
            if self._indexes_ready:
                return
            self._profiles.create_index([("profile_id", 1)], unique=True, name="uq_profiles_profile_id")
            self._profiles.create_index([("vehicle_id", 1)], unique=True, name="uq_profiles_vehicle_id")

            self._incidents.create_index([("incident_id", 1)], unique=True, name="uq_incidents_incident_id")
            self._incidents.create_index(
                [("vehicle_id", 1), ("incident_domain", 1)],
                unique=True,
                partialFilterExpression={"is_open": True},
                name="uq_open_incident_vehicle_domain",
            )
            self._incidents.create_index([("status", 1), ("updated_at", -1)], name="idx_incidents_status_updated")
            self._incidents.create_index([("location", "2dsphere")], sparse=True, name="idx_incidents_location_geo")

            self._trips.create_index([("trip_id", 1)], unique=True, name="uq_driver_trips_trip_id")
            self._trips.create_index(
                [("vehicle_id", 1), ("status", 1), ("updated_at", -1)],
                name="idx_driver_trips_vehicle_status",
            )

            self._route_cache.create_index([("vehicle_id", 1)], unique=True, name="uq_route_cache_vehicle_id")
            self._telemetry.create_index([("vehicle_id", 1)], unique=True, name="uq_telemetry_vehicle_id")
            self._telemetry.create_index([("location", "2dsphere")], sparse=True, name="idx_telemetry_location_geo")
            self._indexes_ready = True

    def close(self) -> None:
        """Release store resources without closing a shared MongoClientManager unless desired."""
        # Client lifecycle is owned by MongoClientManager; kept for IncidentStore compatibility.
        return None

    def save_profile(self, profile: VehicleShipmentProfile) -> None:
        """Persist or replace the active profile for a vehicle."""
        now = datetime.now(timezone.utc)
        existing_by_id = self._profiles.find_one({"profile_id": profile.profile_id})
        if existing_by_id is not None and existing_by_id.get("vehicle_id") != profile.vehicle_id:
            raise ProfileOwnershipConflict("Profile ID already belongs to a different vehicle")

        created_at = existing_by_id.get("created_at", now) if existing_by_id else now
        doc = {
            "profile_id": profile.profile_id,
            "vehicle_id": profile.vehicle_id,
            "body_type": profile.body_type.value,
            "powertrain": profile.powertrain.value,
            "delivery_deadline": _as_utc(profile.delivery_deadline),
            "profile": profile.model_dump(mode="json"),
            "created_at": created_at,
            "updated_at": now,
        }
        try:
            self._profiles.replace_one({"vehicle_id": profile.vehicle_id}, doc, upsert=True)
        except Exception as exc:
            if _is_duplicate_key_error(exc):
                raise ProfileOwnershipConflict("Profile ID already belongs to a different vehicle") from exc
            raise

    def get_profile(self, vehicle_id: str) -> Optional[VehicleShipmentProfile]:
        """Fetch the active profile for a vehicle."""
        doc = self._profiles.find_one({"vehicle_id": vehicle_id})
        if doc is None:
            return None
        return VehicleShipmentProfile.model_validate(doc["profile"])

    def list_profiles(self) -> list[VehicleShipmentProfile]:
        """List all registered active vehicle shipment profiles."""
        cursor = self._profiles.find({}).sort([("created_at", -1), ("vehicle_id", 1)])
        return [VehicleShipmentProfile.model_validate(doc["profile"]) for doc in cursor]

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
        """Open a new incident or correlate onto an open one in the same (vehicle_id, domain)."""
        ts_utc = _as_utc(timestamp)
        for attempt in range(2):
            existing = self._incidents.find_one(
                {
                    "vehicle_id": vehicle_id,
                    "incident_domain": incident_domain.value,
                    "status": {"$ne": IncidentStatus.CLOSED.value},
                }
            )
            if existing is None:
                incident_id = f"INC-{uuid.uuid4().hex[:10].upper()}"
                reports = [driver_report] if driver_report else []
                codes = list(dict.fromkeys(fault_codes or []))
                payload = dict(payload_patch or {})
                doc: dict[str, Any] = {
                    "incident_id": incident_id,
                    "vehicle_id": vehicle_id,
                    "incident_domain": incident_domain.value,
                    "status": IncidentStatus.OPEN.value,
                    "is_open": True,
                    "summary": summary,
                    "latitude": latitude,
                    "longitude": longitude,
                    "driver_reports": reports,
                    "fault_codes": codes,
                    "latest_payload": payload,
                    "opened_at": ts_utc,
                    "updated_at": ts_utc,
                    "closed_at": None,
                }
                geo = _geo_point(latitude, longitude)
                if geo is not None:
                    doc["location"] = geo
                try:
                    self._incidents.insert_one(doc)
                except Exception as exc:
                    if _is_duplicate_key_error(exc) and attempt == 0:
                        continue
                    raise
                return self._doc_to_record(doc), True

            reports = list(existing.get("driver_reports", []))
            if driver_report and driver_report not in reports:
                reports.append(driver_report)

            codes = list(existing.get("fault_codes", []))
            for code in fault_codes or []:
                if code not in codes:
                    codes.append(code)

            old_stamp = _as_utc(existing["updated_at"])
            newer = ts_utc >= old_stamp
            payload = dict(existing.get("latest_payload", {}))
            if newer and payload_patch:
                payload.update(payload_patch)

            merged_summary = summary if newer and summary else existing["summary"]
            merged_lat = latitude if newer and latitude is not None else existing.get("latitude")
            merged_lon = longitude if newer and longitude is not None else existing.get("longitude")
            merged_ts = ts_utc if newer else old_stamp

            update_fields: dict[str, Any] = {
                "summary": merged_summary,
                "latitude": merged_lat,
                "longitude": merged_lon,
                "driver_reports": reports,
                "fault_codes": codes,
                "latest_payload": payload,
                "updated_at": merged_ts,
            }
            geo = _geo_point(merged_lat, merged_lon)
            if geo is not None:
                update_fields["location"] = geo

            self._incidents.update_one(
                {"incident_id": existing["incident_id"]},
                {"$set": update_fields},
            )
            updated = {**existing, **update_fields}
            return self._doc_to_record(updated), False

        raise RuntimeError("Failed to open or correlate incident after concurrent insert retry")

    def get_incident(self, incident_id: str) -> Optional[IncidentRecord]:
        """Retrieve a single incident by ID."""
        doc = self._incidents.find_one({"incident_id": incident_id})
        return self._doc_to_record(doc) if doc is not None else None

    def list_open_incidents(
        self, vehicle_id: Optional[str] = None
    ) -> list[IncidentRecord]:
        """List all non-closed incidents, optionally filtered by vehicle."""
        return self.list_incidents(vehicle_id=vehicle_id, include_closed=False)

    def list_incidents(
        self, vehicle_id: Optional[str] = None, include_closed: bool = True
    ) -> list[IncidentRecord]:
        """List incidents ordered by opened_at ascending, optionally including closed ones."""
        query: dict[str, Any] = {}
        if not include_closed:
            query["status"] = {"$ne": IncidentStatus.CLOSED.value}
        if vehicle_id is not None:
            query["vehicle_id"] = vehicle_id
        cursor = self._incidents.find(query).sort([("opened_at", 1)])
        return [self._doc_to_record(doc) for doc in cursor]

    def close_incident(
        self, incident_id: str, closed_at: Optional[datetime] = None
    ) -> IncidentRecord:
        """Mark an incident CLOSED and return the updated record."""
        close_dt = _as_utc(closed_at) if closed_at is not None else datetime.now(timezone.utc)
        existing = self._incidents.find_one({"incident_id": incident_id})
        if existing is None:
            raise KeyError(f"Unknown incident_id: {incident_id}")
        self._incidents.update_one(
            {"incident_id": incident_id},
            {
                "$set": {
                    "status": IncidentStatus.CLOSED.value,
                    "is_open": False,
                    "closed_at": close_dt,
                    "updated_at": close_dt,
                }
            },
        )
        updated = {
            **existing,
            "status": IncidentStatus.CLOSED.value,
            "is_open": False,
            "closed_at": close_dt,
            "updated_at": close_dt,
        }
        return self._doc_to_record(updated)

    def set_recovery_status(self, incident_id: str, status: IncidentStatus) -> None:
        """Update recovery status on a non-closed incident."""
        self._incidents.update_one(
            {"incident_id": incident_id, "status": {"$ne": IncidentStatus.CLOSED.value}},
            {"$set": {"status": status.value}},
        )

    def save_route_cache(self, vehicle_id: str, route_json: str) -> None:
        """Persist the latest snapped route JSON for a vehicle."""
        now = datetime.now(timezone.utc)
        self._route_cache.replace_one(
            {"vehicle_id": vehicle_id},
            {"vehicle_id": vehicle_id, "route_json": route_json, "updated_at": now},
            upsert=True,
        )

    def list_route_caches(self) -> dict[str, str]:
        """Return cached route JSON strings keyed by vehicle_id."""
        return {doc["vehicle_id"]: doc["route_json"] for doc in self._route_cache.find({})}

    def save_telemetry_cache(self, vehicle_id: str, telemetry_json: str) -> None:
        """Persist the latest telemetry snapshot for a vehicle."""
        now = datetime.now(timezone.utc)
        doc: dict[str, Any] = {
            "vehicle_id": vehicle_id,
            "telemetry_json": telemetry_json,
            "updated_at": now,
        }
        try:
            parsed = json.loads(telemetry_json)
            loc = parsed.get("location") if isinstance(parsed, dict) else None
            if isinstance(loc, dict):
                geo = _geo_point(loc.get("latitude"), loc.get("longitude"))
                if geo is not None:
                    doc["location"] = geo
        except (ValueError, TypeError):
            pass
        self._telemetry.replace_one({"vehicle_id": vehicle_id}, doc, upsert=True)

    def get_telemetry_cache(self, vehicle_id: str) -> Optional[str]:
        """Retrieve the latest telemetry JSON snapshot for a vehicle."""
        doc = self._telemetry.find_one({"vehicle_id": vehicle_id})
        return doc["telemetry_json"] if doc is not None else None

    def save_trip(self, trip: dict[str, Any]) -> dict[str, Any]:
        """Persist or update a driver trip record, cancelling prior active trips for the vehicle."""
        now = datetime.now(timezone.utc)
        now_iso = now.isoformat()
        trip_id = str(trip["trip_id"])
        vehicle_id = str(trip["vehicle_id"])
        route_id = str(trip["route_id"])
        status = str(trip["status"])
        assigned_at_raw = trip.get("assigned_at") or now_iso
        assigned_at = (
            _as_utc(datetime.fromisoformat(assigned_at_raw))
            if isinstance(assigned_at_raw, str)
            else _as_utc(assigned_at_raw)
        )

        with self._lock:
            if status in ("ASSIGNED", "IN_PROGRESS"):
                active_cursor = self._trips.find(
                    {
                        "vehicle_id": vehicle_id,
                        "trip_id": {"$ne": trip_id},
                        "status": {"$in": ["ASSIGNED", "IN_PROGRESS"]},
                    }
                )
                for row in list(active_cursor):
                    old_trip = dict(row["trip"])
                    old_trip["status"] = "CANCELLED"
                    old_trip["cancelled_at"] = now_iso
                    self._trips.update_one(
                        {"trip_id": row["trip_id"]},
                        {"$set": {"status": "CANCELLED", "trip": old_trip, "updated_at": now}},
                    )

            doc = {
                "trip_id": trip_id,
                "vehicle_id": vehicle_id,
                "route_id": route_id,
                "status": status,
                "trip": dict(trip),
                "assigned_at": assigned_at,
                "updated_at": now,
            }
            self._trips.replace_one({"trip_id": trip_id}, doc, upsert=True)
        return trip

    def get_active_trip(self, vehicle_id: str) -> Optional[dict[str, Any]]:
        """Return the active (ASSIGNED or IN_PROGRESS) trip for a vehicle, if any."""
        docs = list(
            self._trips.find(
                {"vehicle_id": vehicle_id, "status": {"$in": ["ASSIGNED", "IN_PROGRESS"]}}
            )
            .sort([("updated_at", -1), ("assigned_at", -1)])
            .limit(1)
        )
        return dict(docs[0]["trip"]) if docs else None

    def list_trips(
        self, vehicle_id: Optional[str] = None, limit: int = 20
    ) -> list[dict[str, Any]]:
        """List recent trips, optionally filtered by vehicle_id."""
        query = {"vehicle_id": vehicle_id} if vehicle_id is not None else {}
        docs = self._trips.find(query).sort([("assigned_at", -1), ("updated_at", -1)]).limit(limit)
        return [dict(doc["trip"]) for doc in docs]

    @staticmethod
    def _doc_to_record(doc: dict[str, Any]) -> IncidentRecord:
        return IncidentRecord(
            incident_id=doc["incident_id"],
            vehicle_id=doc["vehicle_id"],
            incident_domain=IncidentDomain(doc["incident_domain"]),
            status=IncidentStatus(doc["status"]),
            summary=doc["summary"],
            latitude=doc.get("latitude"),
            longitude=doc.get("longitude"),
            driver_reports=list(doc.get("driver_reports", [])),
            fault_codes=list(doc.get("fault_codes", [])),
            latest_payload=dict(doc.get("latest_payload", {})),
            opened_at=_as_utc(doc["opened_at"]) if isinstance(doc["opened_at"], datetime) else datetime.fromisoformat(doc["opened_at"]),
            updated_at=_as_utc(doc["updated_at"]) if isinstance(doc["updated_at"], datetime) else datetime.fromisoformat(doc["updated_at"]),
            closed_at=(
                _as_utc(doc["closed_at"])
                if isinstance(doc.get("closed_at"), datetime)
                else datetime.fromisoformat(doc["closed_at"])
                if doc.get("closed_at") is not None
                else None
            ),
        )
