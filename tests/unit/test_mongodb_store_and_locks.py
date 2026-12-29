"""Unit and concurrency tests for MongoIncidentStore, MongoResourceLockManager, and auxiliary stores."""

from __future__ import annotations

import asyncio
import copy
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from pymongo.errors import DuplicateKeyError

from haulowl.infra.incident_store import ProfileOwnershipConflict
from haulowl.infra.lock_manager import ResourceLockConflictError
from haulowl.infra.mongodb_client import MongoClientManager, MongoConfig
from haulowl.infra.mongodb_incident_store import MongoIncidentStore
from haulowl.infra.mongodb_lock_manager import MongoResourceLockManager
from haulowl.infra.mongodb_stores import (
    MongoAccountStore,
    MongoAuditStore,
    MongoTemperatureStore,
)
from haulowl.schemas.incident import IncidentDomain, IncidentStatus
from haulowl.schemas.profile import (
    BodyType,
    CargoCategory,
    CargoSpec,
    DimensionsWeight,
    Powertrain,
    VehicleShipmentProfile,
)


def _matches(doc: dict[str, Any], query: dict[str, Any]) -> bool:
    for key, expected in query.items():
        if key == "$or":
            if not any(_matches(doc, branch) for branch in expected):
                return False
            continue
        actual = doc.get(key)
        if isinstance(expected, dict):
            for op, val in expected.items():
                if op == "$ne" and actual == val:
                    return False
                elif op == "$in" and actual not in val:
                    return False
                elif op == "$lt" and not (actual is not None and actual < val):
                    return False
                elif op == "$gt" and not (actual is not None and actual > val):
                    return False
                elif op == "$lte" and not (actual is not None and actual <= val):
                    return False
                elif op == "$gte" and not (actual is not None and actual >= val):
                    return False
                elif op == "$exists":
                    exists = key in doc
                    if exists != bool(val):
                        return False
                elif op == "$type" and val == "string":
                    if not isinstance(actual, str):
                        return False
        else:
            if actual != expected:
                return False
    return True


class _FakeCursor:
    def __init__(self, docs: list[dict[str, Any]]):
        self._docs = list(docs)

    def sort(self, keys: list[tuple[str, int]]):
        for field, direction in reversed(keys):
            self._docs.sort(
                key=lambda d: (d.get(field) is None, d.get(field)),
                reverse=(direction < 0),
            )
        return self

    def skip(self, count: int):
        self._docs = self._docs[count:]
        return self

    def limit(self, count: int):
        self._docs = self._docs[:count]
        return self

    def __iter__(self):
        return iter(copy.deepcopy(self._docs))


class _DeleteResult:
    def __init__(self, deleted_count: int):
        self.deleted_count = deleted_count


class _UpdateResult:
    def __init__(self, matched_count: int):
        self.matched_count = matched_count


class _FakeCollection:
    def __init__(self, name: str):
        self.name = name
        self._lock = threading.RLock()
        self._docs: list[dict[str, Any]] = []
        self._indexes: list[dict[str, Any]] = []

    def create_index(self, keys, **kwargs):
        with self._lock:
            self._indexes.append({"keys": list(keys), **kwargs})
            return kwargs.get("name", "idx")

    def _check_unique(self, candidate: dict[str, Any], *, ignore_idx: int | None = None) -> None:
        for idx_def in self._indexes:
            if not idx_def.get("unique"):
                continue
            partial = idx_def.get("partialFilterExpression")
            if partial and not _matches(candidate, partial):
                continue
            fields = [k for k, _ in idx_def["keys"]]
            cand_vals = tuple(candidate.get(f) for f in fields)
            if idx_def.get("sparse") and all(v is None for v in cand_vals):
                continue
            for pos, existing in enumerate(self._docs):
                if pos == ignore_idx:
                    continue
                if partial and not _matches(existing, partial):
                    continue
                if tuple(existing.get(f) for f in fields) == cand_vals:
                    raise DuplicateKeyError(f"E11000 duplicate key on {self.name}: {fields}")

    def find_one(self, query: dict[str, Any], **kwargs):
        with self._lock:
            for doc in self._docs:
                if _matches(doc, query):
                    return copy.deepcopy(doc)
        return None

    def find(self, query: dict[str, Any], **kwargs):
        with self._lock:
            matched = [copy.deepcopy(doc) for doc in self._docs if _matches(doc, query)]
        return _FakeCursor(matched)

    def insert_one(self, doc: dict[str, Any], **kwargs):
        with self._lock:
            stored = copy.deepcopy(doc)
            self._check_unique(stored)
            self._docs.append(stored)

    def replace_one(self, query: dict[str, Any], replacement: dict[str, Any], upsert: bool = False):
        with self._lock:
            stored = copy.deepcopy(replacement)
            for pos, doc in enumerate(self._docs):
                if _matches(doc, query):
                    self._check_unique(stored, ignore_idx=pos)
                    self._docs[pos] = stored
                    return _UpdateResult(1)
            if upsert:
                self._check_unique(stored)
                self._docs.append(stored)
            return _UpdateResult(0)

    def update_one(self, query: dict[str, Any], update: dict[str, Any]):
        with self._lock:
            for pos, doc in enumerate(self._docs):
                if _matches(doc, query):
                    updated = copy.deepcopy(doc)
                    if "$set" in update:
                        updated.update(copy.deepcopy(update["$set"]))
                    if "$unset" in update:
                        for field in update["$unset"]:
                            updated.pop(field, None)
                    self._check_unique(updated, ignore_idx=pos)
                    self._docs[pos] = updated
                    return _UpdateResult(1)
            return _UpdateResult(0)

    def delete_one(self, query: dict[str, Any]):
        with self._lock:
            for pos, doc in enumerate(self._docs):
                if _matches(doc, query):
                    self._docs.pop(pos)
                    return _DeleteResult(1)
            return _DeleteResult(0)

    def delete_many(self, query: dict[str, Any], **kwargs):
        with self._lock:
            before = len(self._docs)
            self._docs = [d for d in self._docs if not _matches(d, query)]
            return _DeleteResult(before - len(self._docs))


class _FakeDatabase:
    def __init__(self):
        self._cols: dict[str, _FakeCollection] = {}
        self._lock = threading.Lock()

    def __getitem__(self, name: str) -> _FakeCollection:
        with self._lock:
            if name not in self._cols:
                self._cols[name] = _FakeCollection(name)
            return self._cols[name]


class _FakeClient:
    def __init__(self):
        self._dbs: dict[str, _FakeDatabase] = {}

    def __getitem__(self, name: str) -> _FakeDatabase:
        return self._dbs.setdefault(name, _FakeDatabase())

    def close(self):
        pass


def _make_manager() -> MongoClientManager:
    cfg = MongoConfig(uri="mongodb+srv://user:pass@cluster0.example.mongodb.net/", database="haulowl_test")
    client = _FakeClient()
    return MongoClientManager(cfg, client_factory=lambda _: client)


def _sample_profile(profile_id: str, vehicle_id: str) -> VehicleShipmentProfile:
    return VehicleShipmentProfile(
        profile_id=profile_id,
        vehicle_id=vehicle_id,
        body_type=BodyType.REEFER,
        powertrain=Powertrain.DIESEL,
        cargo=CargoSpec(
            category=CargoCategory.FROZEN_FOOD,
            description="Frozen shrimp",
            payload_weight_kg=8000,
            min_temp_c=-25.0,
            max_temp_c=-15.0,
            max_exposure_minutes=60,
        ),
        dimensions_weight=DimensionsWeight(
            height_m=4.0,
            width_m=2.5,
            length_m=12.0,
            loaded_gvw_kg=18000,
            axle_count=3,
        ),
        delivery_deadline=datetime(2026, 12, 13, 18, 0, tzinfo=timezone.utc),
        has_cargo_sensors=True,
    )


def test_mongo_incident_store_profiles_incidents_trips_and_caches() -> None:
    mgr = _make_manager()
    store = MongoIncidentStore(mgr)

    p1 = _sample_profile("PROF-1", "TN-59-RF-8811")
    store.save_profile(p1)
    assert store.get_profile("TN-59-RF-8811") == p1
    assert len(store.list_profiles()) == 1

    with pytest.raises(ProfileOwnershipConflict):
        store.save_profile(_sample_profile("PROF-1", "TN-59-OTHER"))

    t0 = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)
    inc1, created1 = store.open_or_correlate_incident(
        vehicle_id="TN-59-RF-8811",
        incident_domain=IncidentDomain.MECHANICAL_BREAKDOWN,
        summary="Engine won't restart",
        latitude=10.35,
        longitude=77.98,
        timestamp=t0,
        driver_report="Engine won't restart",
        fault_codes=["P0335"],
    )
    assert created1 is True

    inc2, created2 = store.open_or_correlate_incident(
        vehicle_id="TN-59-RF-8811",
        incident_domain=IncidentDomain.MECHANICAL_BREAKDOWN,
        summary="Starter relay dead",
        latitude=10.36,
        longitude=77.99,
        timestamp=t0 + timedelta(minutes=2),
        driver_report="Starter silent",
        fault_codes=["P0335", "P0615"],
    )
    assert created2 is False
    assert inc2.incident_id == inc1.incident_id
    assert inc2.driver_reports == ["Engine won't restart", "Starter silent"]
    assert inc2.fault_codes == ["P0335", "P0615"]

    cargo_inc, created3 = store.open_or_correlate_incident(
        vehicle_id="TN-59-RF-8811",
        incident_domain=IncidentDomain.CARGO_THERMAL_FAULT,
        summary="Reefer warming",
        latitude=10.36,
        longitude=77.99,
        timestamp=t0 + timedelta(minutes=3),
        payload_patch={"cargo_temp_c": -17.0},
    )
    assert created3 is True
    assert cargo_inc.incident_id != inc1.incident_id
    assert len(store.list_open_incidents("TN-59-RF-8811")) == 2

    closed = store.close_incident(inc1.incident_id, closed_at=t0 + timedelta(minutes=20))
    assert closed.status == IncidentStatus.CLOSED
    inc3, created4 = store.open_or_correlate_incident(
        vehicle_id="TN-59-RF-8811",
        incident_domain=IncidentDomain.MECHANICAL_BREAKDOWN,
        summary="Second breakdown",
        latitude=10.4,
        longitude=78.0,
        timestamp=t0 + timedelta(hours=1),
    )
    assert created4 is True
    assert inc3.incident_id != inc1.incident_id

    # Trips & active trip cancellation
    trip1 = {
        "trip_id": "TRP-1",
        "vehicle_id": "TN-59-RF-8811",
        "route_id": "RTE-1",
        "status": "ASSIGNED",
        "assigned_at": t0.isoformat(),
    }
    trip2 = {
        "trip_id": "TRP-2",
        "vehicle_id": "TN-59-RF-8811",
        "route_id": "RTE-2",
        "status": "IN_PROGRESS",
        "assigned_at": (t0 + timedelta(minutes=5)).isoformat(),
    }
    store.save_trip(trip1)
    store.save_trip(trip2)
    active = store.get_active_trip("TN-59-RF-8811")
    assert active is not None and active["trip_id"] == "TRP-2"
    trips = store.list_trips("TN-59-RF-8811")
    assert [t["status"] for t in trips] == ["IN_PROGRESS", "CANCELLED"]

    # Route & telemetry caches
    store.save_route_cache("TN-59-RF-8811", '{"route_id":"RTE-2"}')
    assert store.list_route_caches() == {"TN-59-RF-8811": '{"route_id":"RTE-2"}'}
    store.save_telemetry_cache(
        "TN-59-RF-8811",
        '{"location":{"latitude":10.35,"longitude":77.98},"speed_kmh":62}',
    )
    assert store.get_telemetry_cache("TN-59-RF-8811") is not None


@pytest.mark.asyncio
async def test_mongo_resource_lock_manager_prevents_concurrent_double_booking() -> None:
    mgr = _make_manager()
    lock_mgr = MongoResourceLockManager(mgr, use_transactions=False)
    t0 = datetime(2026, 12, 12, 13, 0, tzinfo=timezone.utc)
    win_start, win_end = t0, t0 + timedelta(hours=2)

    async def try_reserve(idx: int):
        return await lock_mgr.acquire(
            provider_resource_id="TOW-HEAVY-01",
            incident_id=f"INC-{idx}",
            window_start=win_start,
            window_end=win_end,
            ttl_seconds=120,
            now=t0,
        )

    results = await asyncio.gather(*(try_reserve(i) for i in range(10)), return_exceptions=True)
    leases = [r for r in results if not isinstance(r, Exception)]
    conflicts = [r for r in results if isinstance(r, ResourceLockConflictError)]
    assert len(leases) == 1
    assert len(conflicts) == 9

    winner = leases[0]
    assert await lock_mgr.release(winner.lock_id, "wrong-owner") is False
    assert len(await lock_mgr.active(t0 + timedelta(seconds=10))) == 1
    assert await lock_mgr.release(winner.lock_id, winner.owner_token) is True
    assert len(await lock_mgr.active(t0 + timedelta(seconds=10))) == 0

    # Expired lock is automatically replaced
    _ = await lock_mgr.acquire(
        provider_resource_id="TOW-HEAVY-01",
        incident_id="INC-EXPIRED",
        window_start=win_start,
        window_end=win_end,
        ttl_seconds=30,
        now=t0,
    )
    renewed = await lock_mgr.acquire(
        provider_resource_id="TOW-HEAVY-01",
        incident_id="INC-NEW",
        window_start=win_start,
        window_end=win_end,
        ttl_seconds=60,
        now=t0 + timedelta(seconds=45),
    )
    assert renewed.incident_id == "INC-NEW"


@pytest.mark.asyncio
async def test_mongo_auxiliary_stores_accounts_temperature_and_audit() -> None:
    mgr = _make_manager()

    accounts = MongoAccountStore(mgr)
    assert accounts.register_driver("ravi", "Ravi Kumar", "secret1234", "tok-1", "TN-57-DV-1042") == 1
    assert accounts.register_driver("ravi", "Ravi Kumar", "secret1234", "tok-2", "TN-57-DV-1042") == 0
    assert accounts.find_driver(token="tok-1")["username"] == "ravi"
    assert accounts.find_driver_by_vehicle("tn-57-dv-1042")["username"] == "ravi"
    assert accounts.update_driver_offer("ravi", None, {"trip_id": "TRP-9", "status": "PENDING"}) == 1
    assert accounts.find_driver(username="ravi")["offer"]["trip_id"] == "TRP-9"
    secret = accounts.ensure_trip_secret("TRP-9")
    assert accounts.trip_secret("TRP-9") == secret

    assert accounts.register_staff("dispatcher", "disp1", "Disp One", "00" * 16, "hash1") == 1
    assert accounts.register_staff("dispatcher", "disp1", "Disp One", "00" * 16, "hash1") == 0
    now_ts = int(datetime.now(timezone.utc).timestamp())
    accounts.create_staff_session("sess-hash", "dispatcher", now_ts + 3600)
    assert accounts.staff_role_for("sess-hash", now_ts) == "dispatcher"
    accounts.delete_staff_session("sess-hash")
    assert accounts.staff_role_for("sess-hash", now_ts) is None

    temps = MongoTemperatureStore(mgr)
    t0 = datetime(2026, 12, 12, 14, 0, tzinfo=timezone.utc)
    await temps.append("TN-59-RF-8811", "PROF-1", t0, -19.0)
    await temps.append("TN-59-RF-8811", "PROF-1", t0, -10.0)  # Duplicate timestamp ignored
    await temps.append("TN-59-RF-8811", "PROF-1", t0 + timedelta(minutes=10), -17.0)
    series = await temps.recent("TN-59-RF-8811", "PROF-1", t0 - timedelta(minutes=5), t0 + timedelta(minutes=15))
    assert series == [(t0, -19.0), (t0 + timedelta(minutes=10), -17.0)]

    audit = MongoAuditStore(mgr)
    audit.upsert_audit_record(node_id="node-a", sequence=1, previous="0" * 64, digest="d1", entry={"op": "init"})
    audit.upsert_audit_record(node_id="node-a", sequence=1, previous="0" * 64, digest="d1", entry={"op": "init"})
    assert len(audit.list_audit_records(node_id="node-a")) == 1

    audit.upsert_webhook_delivery(
        booking_id="BK-1",
        operation="book",
        resource_id="TOW-1",
        attempts=1,
        state="failed",
        last_error="TimeoutError",
        updated_at=t0,
    )
    assert len(audit.dead_letters()) == 1
    audit.upsert_webhook_delivery(
        booking_id="BK-1",
        operation="book",
        resource_id="TOW-1",
        attempts=2,
        state="delivered",
        last_error=None,
        updated_at=t0 + timedelta(seconds=5),
    )
    assert audit.dead_letters() == []
