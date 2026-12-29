"""Hybrid SQLite + MongoDB Atlas stores with offline continuity and conflict resolution."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from haulowl.infra.incident_store import ProfileOwnershipConflict, SQLiteIncidentStore
from haulowl.infra.lock_manager import ResourceLockConflictError, ResourceLockLease, SQLiteResourceLockManager
from haulowl.infra.mongodb_client import MongoClientManager, sanitize_mongo_error
from haulowl.infra.mongodb_incident_store import MongoIncidentStore, _as_utc, _geo_point
from haulowl.infra.mongodb_lock_manager import MongoResourceLockManager
from haulowl.infra.mongodb_stores import MongoAccountStore, MongoAuditStore, MongoTemperatureStore
from haulowl.infra.sync_queue import AtlasSyncLedger, SQLiteSyncOutbox, SyncEvent, SyncWorker
from haulowl.phase1.cargo_ttb_scorer import TemperatureSeries
from haulowl.phase1.temperature_store import MemoryTemperatureStore
from haulowl.phase5.journal import Journal
from haulowl.schemas.incident import IncidentDomain, IncidentRecord, IncidentStatus
from haulowl.schemas.profile import VehicleShipmentProfile

log = logging.getLogger(__name__)


class HybridBackendCoordinator:
    """Coordinates MongoDB Atlas stores, local SQLite outbox, and synchronization worker."""

    def __init__(
        self,
        *,
        manager: MongoClientManager,
        outbox: SQLiteSyncOutbox,
        clock: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        batch_size: int = 100,
        ensure_indexes: bool = False,
    ) -> None:
        self.manager = manager
        self.outbox = outbox
        self.clock = clock
        self.cloud_incidents = MongoIncidentStore(manager, ensure_indexes=ensure_indexes)
        self.cloud_locks = MongoResourceLockManager(manager, ensure_indexes=ensure_indexes)
        self.cloud_accounts = MongoAccountStore(manager, ensure_indexes=ensure_indexes)
        self.cloud_temperatures = MongoTemperatureStore(manager, ensure_indexes=ensure_indexes)
        self.cloud_audit = MongoAuditStore(manager, ensure_indexes=ensure_indexes)
        self.ledger = AtlasSyncLedger(manager, ensure_indexes=ensure_indexes)
        self.worker = SyncWorker(
            outbox=outbox,
            manager=manager,
            applier=self.apply_sync_event,
            ledger=self.ledger,
            clock=clock,
            batch_size=batch_size,
        )
        self._indexes_initialized = ensure_indexes
        self._index_lock = threading.Lock()

    def ensure_cloud_indexes(self) -> None:
        with self._index_lock:
            if self._indexes_initialized:
                return
            self.cloud_incidents.ensure_indexes()
            self.cloud_locks.ensure_indexes()
            self.cloud_accounts.ensure_indexes()
            self.cloud_temperatures.ensure_indexes()
            self.cloud_audit.ensure_indexes()
            self.ledger.ensure_indexes()
            self._indexes_initialized = True

    def try_sync_fast_path(self) -> None:
        """Attempt immediate sync of up to a few events without blocking on active syncs, large backlogs, or offline outages."""
        last = self.manager.last_health()
        if last is not None and not last.get("connected"):
            return
        try:
            self.worker.sync_pending(max_events=3, blocking=False)
        except Exception as exc:
            log.debug(
                "hybrid_fast_sync_deferred error=%s",
                sanitize_mongo_error(exc, self.manager.config.uri),
            )

    def apply_sync_event(self, event: SyncEvent) -> Optional[dict[str, Any]]:
        """Apply one local outbox event to MongoDB Atlas, returning conflict info if resolved."""
        self.ensure_cloud_indexes()
        et, op, payload = event.entity_type, event.operation, event.payload

        if et == "profile":
            profile = VehicleShipmentProfile.model_validate(payload["profile"])
            existing_by_id = self.cloud_incidents._profiles.find_one({"profile_id": profile.profile_id})
            if existing_by_id is not None and existing_by_id.get("vehicle_id") != profile.vehicle_id:
                return {
                    "resolution": "cloud_profile_ownership_preserved",
                    "local_snapshot": payload["profile"],
                    "cloud_snapshot": existing_by_id.get("profile", {}),
                }
            existing_by_vehicle = self.cloud_incidents._profiles.find_one({"vehicle_id": profile.vehicle_id})
            if existing_by_vehicle is not None:
                cloud_ts = _as_utc(existing_by_vehicle.get("updated_at") or existing_by_vehicle["created_at"])
                if cloud_ts > event.client_timestamp:
                    return {
                        "resolution": "cloud_newer_lww",
                        "local_snapshot": payload["profile"],
                        "cloud_snapshot": existing_by_vehicle.get("profile", {}),
                    }
            self.cloud_incidents.save_profile(profile)
            return None

        if et == "incident":
            return self._apply_incident_event(op, payload, event.client_timestamp)

        if et == "trip":
            trip = dict(payload["trip"])
            existing = self.cloud_incidents._trips.find_one({"trip_id": trip["trip_id"]})
            if existing is not None:
                cloud_ts = _as_utc(existing["updated_at"])
                if cloud_ts > event.client_timestamp and existing.get("status") != trip.get("status"):
                    return {
                        "resolution": "cloud_newer_lww",
                        "local_snapshot": trip,
                        "cloud_snapshot": existing.get("trip", {}),
                    }
            self.cloud_incidents.save_trip(trip)
            return None

        if et == "route_cache":
            existing = self.cloud_incidents._route_cache.find_one({"vehicle_id": payload["vehicle_id"]})
            if existing is not None and _as_utc(existing["updated_at"]) > event.client_timestamp:
                return {
                    "resolution": "cloud_newer_lww",
                    "local_snapshot": payload,
                    "cloud_snapshot": {"vehicle_id": existing["vehicle_id"], "updated_at": existing["updated_at"]},
                }
            self.cloud_incidents.save_route_cache(payload["vehicle_id"], payload["route_json"])
            return None

        if et == "telemetry_cache":
            existing = self.cloud_incidents._telemetry.find_one({"vehicle_id": payload["vehicle_id"]})
            if existing is not None and _as_utc(existing["updated_at"]) > event.client_timestamp:
                return {
                    "resolution": "cloud_newer_lww",
                    "local_snapshot": {"vehicle_id": payload["vehicle_id"]},
                    "cloud_snapshot": {"vehicle_id": existing["vehicle_id"], "updated_at": existing["updated_at"]},
                }
            self.cloud_incidents.save_telemetry_cache(payload["vehicle_id"], payload["telemetry_json"])
            return None

        if et == "temperature":
            observed_at = _as_utc(datetime.fromisoformat(payload["observed_at"]))
            try:
                self.cloud_temperatures._collection.insert_one(
                    {
                        "vehicle_id": payload["vehicle_id"],
                        "profile_id": payload["profile_id"],
                        "observed_at": observed_at,
                        "temp_c": float(payload["temp_c"]),
                    }
                )
            except Exception as exc:
                if getattr(exc, "code", None) != 11000 and type(exc).__name__ != "DuplicateKeyError":
                    raise
            return None

        if et == "audit":
            self.cloud_audit.upsert_audit_record(
                node_id=payload["node_id"],
                sequence=int(payload["sequence"]),
                previous=payload["previous"],
                digest=payload["digest"],
                entry=payload["entry"],
            )
            return None

        if et == "webhook":
            self.cloud_audit.upsert_webhook_delivery(
                booking_id=payload["booking_id"],
                operation=payload["operation"],
                resource_id=payload["resource_id"],
                attempts=int(payload["attempts"]),
                state=payload["state"],
                last_error=payload.get("last_error"),
                updated_at=_as_utc(datetime.fromisoformat(payload["updated_at"])),
            )
            return None

        if et == "resource_lock":
            return self._apply_lock_event(op, payload)

        if et == "driver_account":
            if op == "register":
                self.cloud_accounts._drivers.replace_one(
                    {"account_type": "driver", "role": "", "username": payload["username"]},
                    payload["doc"],
                    upsert=True,
                )
            elif op == "set_session":
                self.cloud_accounts._drivers.update_one(
                    {"account_type": "driver", "role": "", "username": payload["username"]},
                    {"$set": {"session_hash": payload["session_hash"], "updated_at": event.client_timestamp}},
                )
            elif op == "revoke_session":
                self.cloud_accounts._drivers.update_one(
                    {"account_type": "driver", "session_hash": payload["session_hash"]},
                    {"$unset": {"session_hash": ""}},
                )
            elif op == "update_offer":
                self.cloud_accounts._drivers.update_one(
                    {"account_type": "driver", "role": "", "username": payload["username"]},
                    {"$set": {"offer_json": payload["offer_json"], "updated_at": event.client_timestamp}},
                )
            return None

        if et == "trip_secret":
            self.cloud_accounts._drivers.replace_one(
                {"account_type": "trip_access", "trip_id": payload["trip_id"]},
                {
                    "account_type": "trip_access",
                    "trip_id": payload["trip_id"],
                    "secret": payload["secret"],
                    "created_at": event.client_timestamp,
                },
                upsert=True,
            )
            return None

        if et == "staff_account":
            self.cloud_accounts.register_staff(
                payload["role"],
                payload["username"],
                payload["name"],
                payload["salt"],
                payload["password_hash"],
            )
            return None

        if et == "staff_session":
            if op == "create":
                self.cloud_accounts.create_staff_session(
                    payload["session_hash"], payload["role"], int(payload["expires_at_ts"])
                )
            elif op == "delete":
                self.cloud_accounts.delete_staff_session(payload["session_hash"])
            return None

        raise ValueError(f"Unsupported sync entity type: {et}")

    def _apply_incident_event(
        self, op: str, payload: dict[str, Any], client_timestamp: datetime
    ) -> Optional[dict[str, Any]]:
        incidents_col = self.cloud_incidents._incidents
        if op == "open_or_correlate":
            inc_id = payload["incident_id"]
            vehicle_id = payload["vehicle_id"]
            domain = payload["incident_domain"]
            by_id = incidents_col.find_one({"incident_id": inc_id})
            if by_id is not None and by_id.get("status") == IncidentStatus.CLOSED.value:
                closed_at = _as_utc(by_id["closed_at"]) if by_id.get("closed_at") else _as_utc(by_id["updated_at"])
                if closed_at >= client_timestamp:
                    return {
                        "resolution": "cloud_closed_preserved",
                        "local_snapshot": payload,
                        "cloud_snapshot": {"incident_id": inc_id, "status": "CLOSED", "closed_at": closed_at},
                    }

            open_same_domain = incidents_col.find_one(
                {
                    "vehicle_id": vehicle_id,
                    "incident_domain": domain,
                    "status": {"$ne": IncidentStatus.CLOSED.value},
                }
            )
            if open_same_domain is None:
                opened_at = _as_utc(datetime.fromisoformat(payload["opened_at"]))
                updated_at = _as_utc(datetime.fromisoformat(payload["updated_at"]))
                doc: dict[str, Any] = {
                    "incident_id": inc_id,
                    "vehicle_id": vehicle_id,
                    "incident_domain": domain,
                    "status": payload.get("status", IncidentStatus.OPEN.value),
                    "is_open": payload.get("status", IncidentStatus.OPEN.value) != IncidentStatus.CLOSED.value,
                    "summary": payload["summary"],
                    "latitude": payload.get("latitude"),
                    "longitude": payload.get("longitude"),
                    "driver_reports": list(payload.get("driver_reports", [])),
                    "fault_codes": list(payload.get("fault_codes", [])),
                    "latest_payload": dict(payload.get("latest_payload", {})),
                    "opened_at": opened_at,
                    "updated_at": updated_at,
                    "closed_at": None,
                }
                geo = _geo_point(doc["latitude"], doc["longitude"])
                if geo is not None:
                    doc["location"] = geo
                incidents_col.insert_one(doc)
                return None

            # Correlate onto existing cloud open incident
            cloud_id = open_same_domain["incident_id"]
            reports = list(open_same_domain.get("driver_reports", []))
            for r in payload.get("driver_reports", []):
                if r and r not in reports:
                    reports.append(r)
            codes = list(open_same_domain.get("fault_codes", []))
            for c in payload.get("fault_codes", []):
                if c not in codes:
                    codes.append(c)
            local_updated = _as_utc(datetime.fromisoformat(payload["updated_at"]))
            cloud_updated = _as_utc(open_same_domain["updated_at"])
            newer = local_updated >= cloud_updated
            merged_payload = dict(open_same_domain.get("latest_payload", {}))
            if newer and payload.get("latest_payload"):
                merged_payload.update(payload["latest_payload"])
            update_fields = {
                "summary": payload["summary"] if newer and payload.get("summary") else open_same_domain["summary"],
                "latitude": payload.get("latitude") if newer and payload.get("latitude") is not None else open_same_domain.get("latitude"),
                "longitude": payload.get("longitude") if newer and payload.get("longitude") is not None else open_same_domain.get("longitude"),
                "driver_reports": reports,
                "fault_codes": codes,
                "latest_payload": merged_payload,
                "updated_at": local_updated if newer else cloud_updated,
            }
            geo = _geo_point(update_fields["latitude"], update_fields["longitude"])
            if geo is not None:
                update_fields["location"] = geo
            incidents_col.update_one({"incident_id": cloud_id}, {"$set": update_fields})
            if cloud_id != inc_id:
                return {
                    "resolution": "merged_into_cloud_open_incident",
                    "local_snapshot": {"incident_id": inc_id, "vehicle_id": vehicle_id, "domain": domain},
                    "cloud_snapshot": {"incident_id": cloud_id, "vehicle_id": vehicle_id, "domain": domain},
                }
            return None

        if op == "close":
            inc_id = payload["incident_id"]
            closed_at = _as_utc(datetime.fromisoformat(payload["closed_at"]))
            existing = incidents_col.find_one({"incident_id": inc_id})
            if existing is None:
                return None
            if existing.get("status") == IncidentStatus.CLOSED.value:
                return None
            self.cloud_incidents.close_incident(inc_id, closed_at=closed_at)
            return None

        if op == "status":
            inc_id = payload["incident_id"]
            status = IncidentStatus(payload["status"])
            existing = incidents_col.find_one({"incident_id": inc_id})
            if existing is not None and existing.get("status") == IncidentStatus.CLOSED.value:
                return {
                    "resolution": "cloud_closed_preserved",
                    "local_snapshot": payload,
                    "cloud_snapshot": {"incident_id": inc_id, "status": "CLOSED"},
                }
            self.cloud_incidents.set_recovery_status(inc_id, status)
            return None

        raise ValueError(f"Unsupported incident sync op: {op}")

    def _apply_lock_event(self, op: str, payload: dict[str, Any]) -> Optional[dict[str, Any]]:
        if op == "release":
            self.cloud_locks.release_sync(payload["lock_id"], payload["owner_token"])
            return None
        if op == "acquire":
            win_start = _as_utc(datetime.fromisoformat(payload["window_start"]))
            win_end = _as_utc(datetime.fromisoformat(payload["window_end"]))
            expires_at = _as_utc(datetime.fromisoformat(payload["expires_at"]))
            now = _as_utc(datetime.fromisoformat(payload["acquired_at"]))
            if expires_at <= self.clock():
                return None
            conflict = self.cloud_locks._collection.find_one(
                {
                    "provider_resource_id": payload["provider_resource_id"],
                    "window_start": {"$lt": win_end},
                    "window_end": {"$gt": win_start},
                    "expires_at": {"$gt": now},
                    "lock_id": {"$ne": payload["lock_id"]},
                }
            )
            if conflict is not None:
                return {
                    "resolution": "cloud_lock_authoritative_conflict",
                    "local_snapshot": payload,
                    "cloud_snapshot": {
                        "lock_id": conflict["lock_id"],
                        "incident_id": conflict["incident_id"],
                        "window_start": conflict["window_start"],
                        "window_end": conflict["window_end"],
                    },
                }
            self.cloud_locks._collection.replace_one(
                {"lock_id": payload["lock_id"]},
                {
                    "lock_id": payload["lock_id"],
                    "provider_resource_id": payload["provider_resource_id"],
                    "incident_id": payload["incident_id"],
                    "owner_token": payload["owner_token"],
                    "window_start": win_start,
                    "window_end": win_end,
                    "expires_at": expires_at,
                },
                upsert=True,
            )
            return None
        raise ValueError(f"Unsupported lock sync op: {op}")


class HybridIncidentStore:
    """Offline-first IncidentStore backed by local SQLite + outbox sync to MongoDB Atlas."""

    def __init__(
        self,
        local: SQLiteIncidentStore,
        coordinator: HybridBackendCoordinator,
        *,
        sync_on_write: bool = True,
    ) -> None:
        self.local = local
        self.coordinator = coordinator
        self.cloud = coordinator.cloud_incidents
        self.outbox = coordinator.outbox
        self.sync_on_write = sync_on_write

    def close(self) -> None:
        self.local.close()

    def _can_read_cloud(self, *, entity_type: Optional[str] = None, entity_id: Optional[str] = None) -> bool:
        if self.outbox.has_pending(entity_type=entity_type, entity_id=entity_id):
            return False
        health = self.coordinator.manager.last_health()
        return bool(health is None or health.get("connected"))

    def save_profile(self, profile: VehicleShipmentProfile) -> None:
        self.local.save_profile(profile)
        self.outbox.enqueue(
            entity_type="profile",
            entity_id=profile.vehicle_id,
            operation="upsert",
            payload={"profile": profile.model_dump(mode="json")},
        )
        if self.sync_on_write:
            self.coordinator.try_sync_fast_path()

    def get_profile(self, vehicle_id: str) -> Optional[VehicleShipmentProfile]:
        local_profile = self.local.get_profile(vehicle_id)
        if local_profile is not None or not self._can_read_cloud(entity_type="profile", entity_id=vehicle_id):
            return local_profile
        try:
            cloud_profile = self.cloud.get_profile(vehicle_id)
            if cloud_profile is not None:
                self.local.save_profile(cloud_profile)
            return cloud_profile
        except Exception:
            return local_profile

    def list_profiles(self) -> list[VehicleShipmentProfile]:
        if self._can_read_cloud(entity_type="profile"):
            try:
                profiles = self.cloud.list_profiles()
                for prof in profiles:
                    try:
                        self.local.save_profile(prof)
                    except ProfileOwnershipConflict:
                        pass
                if profiles:
                    return profiles
            except Exception:
                pass
        return self.local.list_profiles()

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
        record, created = self.local.open_or_correlate_incident(
            vehicle_id=vehicle_id,
            incident_domain=incident_domain,
            summary=summary,
            latitude=latitude,
            longitude=longitude,
            timestamp=timestamp,
            driver_report=driver_report,
            fault_codes=fault_codes,
            payload_patch=payload_patch,
        )
        self.outbox.enqueue(
            entity_type="incident",
            entity_id=record.incident_id,
            operation="open_or_correlate",
            client_timestamp=record.updated_at,
            payload={
                "incident_id": record.incident_id,
                "vehicle_id": record.vehicle_id,
                "incident_domain": record.incident_domain.value,
                "status": record.status.value,
                "summary": record.summary,
                "latitude": record.latitude,
                "longitude": record.longitude,
                "driver_reports": record.driver_reports,
                "fault_codes": record.fault_codes,
                "latest_payload": record.latest_payload,
                "opened_at": record.opened_at.isoformat(),
                "updated_at": record.updated_at.isoformat(),
            },
        )
        if self.sync_on_write:
            self.coordinator.try_sync_fast_path()
        return record, created

    def get_incident(self, incident_id: str) -> Optional[IncidentRecord]:
        local_inc = self.local.get_incident(incident_id)
        if local_inc is not None or not self._can_read_cloud(entity_type="incident", entity_id=incident_id):
            return local_inc
        try:
            return self.cloud.get_incident(incident_id)
        except Exception:
            return local_inc

    def list_open_incidents(self, vehicle_id: Optional[str] = None) -> list[IncidentRecord]:
        return self.list_incidents(vehicle_id=vehicle_id, include_closed=False)

    def list_incidents(
        self, vehicle_id: Optional[str] = None, include_closed: bool = True
    ) -> list[IncidentRecord]:
        if self._can_read_cloud(entity_type="incident"):
            try:
                cloud_list = self.cloud.list_incidents(vehicle_id=vehicle_id, include_closed=include_closed)
                if cloud_list:
                    return cloud_list
            except Exception:
                pass
        return self.local.list_incidents(vehicle_id=vehicle_id, include_closed=include_closed)

    def close_incident(
        self, incident_id: str, closed_at: Optional[datetime] = None
    ) -> IncidentRecord:
        record = self.local.close_incident(incident_id, closed_at=closed_at)
        assert record.closed_at is not None
        self.outbox.enqueue(
            entity_type="incident",
            entity_id=incident_id,
            operation="close",
            client_timestamp=record.closed_at,
            payload={"incident_id": incident_id, "closed_at": record.closed_at.isoformat()},
        )
        if self.sync_on_write:
            self.coordinator.try_sync_fast_path()
        return record

    def set_recovery_status(self, incident_id: str, status: IncidentStatus) -> None:
        self.local.set_recovery_status(incident_id, status)
        self.outbox.enqueue(
            entity_type="incident",
            entity_id=incident_id,
            operation="status",
            payload={"incident_id": incident_id, "status": status.value},
        )
        if self.sync_on_write:
            self.coordinator.try_sync_fast_path()

    def save_route_cache(self, vehicle_id: str, route_json: str) -> None:
        self.local.save_route_cache(vehicle_id, route_json)
        self.outbox.enqueue(
            entity_type="route_cache",
            entity_id=vehicle_id,
            operation="upsert",
            payload={"vehicle_id": vehicle_id, "route_json": route_json},
        )
        if self.sync_on_write:
            self.coordinator.try_sync_fast_path()

    def list_route_caches(self) -> dict[str, str]:
        local_routes = self.local.list_route_caches()
        if local_routes or not self._can_read_cloud(entity_type="route_cache"):
            return local_routes
        try:
            return self.cloud.list_route_caches()
        except Exception:
            return local_routes

    def save_telemetry_cache(self, vehicle_id: str, telemetry_json: str) -> None:
        self.local.save_telemetry_cache(vehicle_id, telemetry_json)
        self.outbox.enqueue(
            entity_type="telemetry_cache",
            entity_id=vehicle_id,
            operation="upsert",
            payload={"vehicle_id": vehicle_id, "telemetry_json": telemetry_json},
        )
        if self.sync_on_write:
            self.coordinator.try_sync_fast_path()

    def get_telemetry_cache(self, vehicle_id: str) -> Optional[str]:
        local_val = self.local.get_telemetry_cache(vehicle_id)
        if local_val is not None or not self._can_read_cloud(entity_type="telemetry_cache", entity_id=vehicle_id):
            return local_val
        try:
            return self.cloud.get_telemetry_cache(vehicle_id)
        except Exception:
            return local_val

    def save_trip(self, trip: dict[str, Any]) -> dict[str, Any]:
        saved = self.local.save_trip(trip)
        self.outbox.enqueue(
            entity_type="trip",
            entity_id=str(saved["trip_id"]),
            operation="upsert",
            payload={"trip": saved},
        )
        if self.sync_on_write:
            self.coordinator.try_sync_fast_path()
        return saved

    def get_active_trip(self, vehicle_id: str) -> Optional[dict[str, Any]]:
        local_trip = self.local.get_active_trip(vehicle_id)
        if local_trip is not None or not self._can_read_cloud(entity_type="trip"):
            return local_trip
        try:
            return self.cloud.get_active_trip(vehicle_id)
        except Exception:
            return local_trip

    def list_trips(
        self, vehicle_id: Optional[str] = None, limit: int = 20
    ) -> list[dict[str, Any]]:
        if self._can_read_cloud(entity_type="trip"):
            try:
                cloud_trips = self.cloud.list_trips(vehicle_id=vehicle_id, limit=limit)
                if cloud_trips:
                    return cloud_trips
            except Exception:
                pass
        return self.local.list_trips(vehicle_id=vehicle_id, limit=limit)


class HybridResourceLockManager:
    """Cloud-authoritative lock manager with offline SQLite fallback and reconnect conflict tracking."""

    def __init__(
        self,
        local: SQLiteResourceLockManager,
        coordinator: HybridBackendCoordinator,
    ) -> None:
        self.local = local
        self.coordinator = coordinator
        self.cloud = coordinator.cloud_locks
        self.outbox = coordinator.outbox

    def close(self) -> None:
        self.local.close()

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
        current_time = _as_utc(now) if now is not None else datetime.now(timezone.utc)
        try:
            self.coordinator.ensure_cloud_indexes()
            lease = await self.cloud.acquire(
                provider_resource_id=provider_resource_id,
                incident_id=incident_id,
                window_start=window_start,
                window_end=window_end,
                ttl_seconds=ttl_seconds,
                now=current_time,
                owner_token=owner_token,
            )
            return lease
        except ResourceLockConflictError:
            raise
        except Exception as exc:
            log.warning(
                "hybrid_lock_offline_fallback resource=%s error=%s",
                provider_resource_id,
                sanitize_mongo_error(exc, self.coordinator.manager.config.uri),
            )
            lease = await self.local.acquire(
                provider_resource_id=provider_resource_id,
                incident_id=incident_id,
                window_start=window_start,
                window_end=window_end,
                ttl_seconds=ttl_seconds,
                now=current_time,
                owner_token=owner_token,
            )
            self.outbox.enqueue(
                entity_type="resource_lock",
                entity_id=lease.lock_id,
                operation="acquire",
                client_timestamp=current_time,
                payload={
                    "lock_id": lease.lock_id,
                    "provider_resource_id": lease.provider_resource_id,
                    "incident_id": lease.incident_id,
                    "owner_token": lease.owner_token,
                    "window_start": lease.window_start.isoformat(),
                    "window_end": lease.window_end.isoformat(),
                    "expires_at": lease.expires_at.isoformat(),
                    "acquired_at": current_time.isoformat(),
                },
            )
            return lease

    async def release(self, lock_id: str, owner_token: str) -> bool:
        released_local = await self.local.release(lock_id, owner_token)
        try:
            released_cloud = await self.cloud.release(lock_id, owner_token)
            return released_cloud or released_local
        except Exception:
            if released_local:
                self.outbox.enqueue(
                    entity_type="resource_lock",
                    entity_id=lock_id,
                    operation="release",
                    payload={"lock_id": lock_id, "owner_token": owner_token},
                )
            return released_local

    async def active(self, now: datetime) -> list[ResourceLockLease]:
        local_leases = await self.local.active(now)
        try:
            cloud_leases = await self.cloud.active(now)
            seen = {lease.lock_id: lease for lease in cloud_leases}
            for lease in local_leases:
                seen.setdefault(lease.lock_id, lease)
            return list(seen.values())
        except Exception:
            return local_leases


class HybridJournal:
    """Preserves local append-only SQLite audit triggers while queueing cloud replication."""

    def __init__(
        self,
        local: Journal,
        coordinator: HybridBackendCoordinator,
        *,
        sync_on_write: bool = False,
    ) -> None:
        self.local = local
        self.coordinator = coordinator
        self.outbox = coordinator.outbox
        self.sync_on_write = sync_on_write

    def append(self, entry: dict[str, Any]) -> str:
        digest = self.local.append(entry)
        with self.local.lock:
            row = self.local.db.execute(
                "SELECT sequence, previous, digest, entry FROM audit WHERE digest = ?",
                (digest,),
            ).fetchone()
        if row is not None:
            self.outbox.enqueue(
                entity_type="audit",
                entity_id=f"{self.outbox.node_id}:{row['sequence']}",
                operation="append",
                payload={
                    "node_id": self.outbox.node_id,
                    "sequence": int(row["sequence"]),
                    "previous": row["previous"],
                    "digest": row["digest"],
                    "entry": json.loads(row["entry"]),
                },
            )
            if self.sync_on_write:
                self.coordinator.try_sync_fast_path()
        return digest

    def verify(self) -> tuple[int, str]:
        return self.local.verify()

    def webhook(
        self,
        booking_id: str,
        operation: str,
        resource: str,
        state: str,
        error: Optional[str] = None,
    ) -> None:
        self.local.webhook(booking_id, operation, resource, state, error=error)
        with self.local.lock:
            row = self.local.db.execute(
                "SELECT * FROM webhook_delivery WHERE booking_id = ? AND operation = ?",
                (booking_id, operation),
            ).fetchone()
        if row is not None:
            self.outbox.enqueue(
                entity_type="webhook",
                entity_id=f"{booking_id}:{operation}",
                operation="upsert",
                payload={
                    "booking_id": row["booking_id"],
                    "operation": row["operation"],
                    "resource_id": row["resource_id"],
                    "attempts": int(row["attempts"]),
                    "state": row["state"],
                    "last_error": row["last_error"],
                    "updated_at": row["updated_at"],
                },
            )
            if self.sync_on_write:
                self.coordinator.try_sync_fast_path()

    def dead_letters(self, limit: int = 100) -> list[dict[str, Any]]:
        return self.local.dead_letters(limit=limit)

    def list_entries(self, limit: int = 100, offset: int = 0) -> list[dict[str, Any]]:
        return self.local.list_entries(limit=limit, offset=offset)

    def delivery_state(self, booking_id: str, operation: str) -> Optional[str]:
        return self.local.delivery_state(booking_id, operation)

    def close(self) -> None:
        self.local.close()


class HybridTemperatureStore:
    """Local-first cargo temperature buffer synced to MongoDB Atlas."""

    def __init__(
        self,
        coordinator: HybridBackendCoordinator,
        *,
        local: Optional[MemoryTemperatureStore] = None,
        sync_on_write: bool = True,
    ) -> None:
        self.local = local or MemoryTemperatureStore()
        self.coordinator = coordinator
        self.cloud = coordinator.cloud_temperatures
        self.outbox = coordinator.outbox
        self.sync_on_write = sync_on_write

    async def append(self, vehicle: str, profile: str, time: datetime, temp: float) -> None:
        ts_utc = _as_utc(time)
        await self.local.append(vehicle, profile, ts_utc, temp)
        self.outbox.enqueue(
            entity_type="temperature",
            entity_id=f"{vehicle}:{profile}",
            operation="append",
            client_timestamp=ts_utc,
            payload={
                "vehicle_id": vehicle,
                "profile_id": profile,
                "observed_at": ts_utc.isoformat(),
                "temp_c": float(temp),
            },
        )
        if self.sync_on_write:
            await asyncio.to_thread(self.coordinator.try_sync_fast_path)

    async def recent(
        self, vehicle: str, profile: str, start: datetime, end: datetime
    ) -> TemperatureSeries:
        local_series = await self.local.recent(vehicle, profile, start, end)
        if local_series:
            return local_series
        try:
            return await self.cloud.recent(vehicle, profile, start, end)
        except Exception:
            return local_series
