"""Unit tests for hybrid SQLite + MongoDB Atlas offline operation, backoff, idempotency, and conflicts."""

from __future__ import annotations

import copy
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from pymongo.errors import DuplicateKeyError

from haulowl.infra.hybrid_store import (
    HybridBackendCoordinator,
    HybridIncidentStore,
    HybridJournal,
    HybridResourceLockManager,
    HybridTemperatureStore,
)
from haulowl.infra.incident_store import SQLiteIncidentStore
from haulowl.infra.lock_manager import SQLiteResourceLockManager
from haulowl.infra.mongodb_client import MongoClientManager, MongoConfig
from haulowl.infra.sync_queue import SQLiteSyncOutbox, compute_backoff_seconds
from haulowl.phase5.journal import Journal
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
                elif op == "$exists" and (key in doc) != bool(val):
                    return False
                elif op == "$type" and val == "string" and not isinstance(actual, str):
                    return False
        elif actual != expected:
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


class _Result:
    def __init__(self, count: int):
        self.matched_count = count
        self.deleted_count = count


class _FakeCollection:
    def __init__(self, name: str, state: dict[str, bool]):
        self.name = name
        self._state = state
        self._lock = threading.RLock()
        self._docs: list[dict[str, Any]] = []
        self._indexes: list[dict[str, Any]] = []

    def _require_online(self) -> None:
        if not self._state["online"]:
            raise ConnectionError("Atlas unreachable (simulated offline)")

    def create_index(self, keys, **kwargs):
        self._require_online()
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
        self._require_online()
        with self._lock:
            for doc in self._docs:
                if _matches(doc, query):
                    return copy.deepcopy(doc)
        return None

    def find(self, query: dict[str, Any], **kwargs):
        self._require_online()
        with self._lock:
            matched = [copy.deepcopy(doc) for doc in self._docs if _matches(doc, query)]
        return _FakeCursor(matched)

    def insert_one(self, doc: dict[str, Any], **kwargs):
        self._require_online()
        with self._lock:
            stored = copy.deepcopy(doc)
            self._check_unique(stored)
            self._docs.append(stored)

    def replace_one(self, query: dict[str, Any], replacement: dict[str, Any], upsert: bool = False):
        self._require_online()
        with self._lock:
            stored = copy.deepcopy(replacement)
            for pos, doc in enumerate(self._docs):
                if _matches(doc, query):
                    self._check_unique(stored, ignore_idx=pos)
                    self._docs[pos] = stored
                    return _Result(1)
            if upsert:
                self._check_unique(stored)
                self._docs.append(stored)
            return _Result(0)

    def update_one(self, query: dict[str, Any], update: dict[str, Any]):
        self._require_online()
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
                    return _Result(1)
            return _Result(0)

    def delete_one(self, query: dict[str, Any]):
        self._require_online()
        with self._lock:
            for pos, doc in enumerate(self._docs):
                if _matches(doc, query):
                    self._docs.pop(pos)
                    return _Result(1)
            return _Result(0)

    def delete_many(self, query: dict[str, Any], **kwargs):
        self._require_online()
        with self._lock:
            before = len(self._docs)
            self._docs = [d for d in self._docs if not _matches(d, query)]
            return _Result(before - len(self._docs))


class _FakeDatabase:
    def __init__(self, state: dict[str, bool]):
        self._state = state
        self._cols: dict[str, _FakeCollection] = {}

    def __getitem__(self, name: str) -> _FakeCollection:
        return self._cols.setdefault(name, _FakeCollection(name, self._state))


class _ToggleAdmin:
    def __init__(self, state: dict[str, bool]):
        self.state = state

    def command(self, name: str):
        if name == "ping" and not self.state["online"]:
            raise ConnectionError("Atlas unreachable (simulated offline)")
        if name == "hello":
            return {"setName": "atlas-rs0"}
        return {"ok": 1}


class _ToggleClient:
    def __init__(self, online: bool = True):
        self.state = {"online": online}
        self.admin = _ToggleAdmin(self.state)
        self._dbs: dict[str, _FakeDatabase] = {}

    def __getitem__(self, name: str) -> _FakeDatabase:
        return self._dbs.setdefault(name, _FakeDatabase(self.state))

    def close(self):
        pass


class _ManualClock:
    def __init__(self, start: datetime):
        self.now = start

    def __call__(self) -> datetime:
        return self.now

    def advance(self, seconds: float) -> datetime:
        self.now = self.now + timedelta(seconds=seconds)
        return self.now


def _profile(profile_id: str, vehicle_id: str) -> VehicleShipmentProfile:
    return VehicleShipmentProfile(
        profile_id=profile_id,
        vehicle_id=vehicle_id,
        body_type=BodyType.DRY_VAN,
        powertrain=Powertrain.DIESEL,
        cargo=CargoSpec(category=CargoCategory.GENERAL_DRY, payload_weight_kg=6000),
        dimensions_weight=DimensionsWeight(
            height_m=3.6, width_m=2.4, length_m=10.0, loaded_gvw_kg=14000, axle_count=2
        ),
        delivery_deadline=datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc),
    )


def _setup_hybrid(tmp_path, *, online: bool = True, clock: _ManualClock | None = None, sync_on_write: bool = False):
    clock = clock or _ManualClock(datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc))
    client = _ToggleClient(online=online)
    cfg = MongoConfig(uri="mongodb+srv://user:secret@cluster0.example.mongodb.net/", database="haulowl_test")
    mgr = MongoClientManager(cfg, client_factory=lambda _: client)
    outbox = SQLiteSyncOutbox(tmp_path / "outbox.db", node_id="edge-node-1", clock=clock)
    coord = HybridBackendCoordinator(manager=mgr, outbox=outbox, clock=clock, ensure_indexes=False)
    local_incidents = SQLiteIncidentStore(tmp_path / "incidents.db")
    hybrid_incidents = HybridIncidentStore(local_incidents, coord, sync_on_write=sync_on_write)
    local_locks = SQLiteResourceLockManager(tmp_path / "locks.db")
    hybrid_locks = HybridResourceLockManager(local_locks, coord)
    local_journal = Journal(tmp_path / "audit.db")
    hybrid_journal = HybridJournal(local_journal, coord, sync_on_write=sync_on_write)
    return {
        "clock": clock,
        "client": client,
        "mgr": mgr,
        "outbox": outbox,
        "coord": coord,
        "incidents": hybrid_incidents,
        "locks": hybrid_locks,
        "journal": hybrid_journal,
    }


def test_offline_writes_backoff_and_reconnect_sync_with_idempotency(tmp_path) -> None:
    env = _setup_hybrid(tmp_path, online=False)
    clock: _ManualClock = env["clock"]
    store: HybridIncidentStore = env["incidents"]
    journal: HybridJournal = env["journal"]
    coord: HybridBackendCoordinator = env["coord"]

    # 1. Operate while Atlas is completely unreachable
    prof = _profile("PROF-OFF-1", "TN-57-DV-1042")
    store.save_profile(prof)
    inc, created = store.open_or_correlate_incident(
        vehicle_id="TN-57-DV-1042",
        incident_domain=IncidentDomain.MECHANICAL_BREAKDOWN,
        summary="Alternator failure offline",
        latitude=10.35,
        longitude=77.98,
        timestamp=clock(),
        driver_report="Dashboard battery light on",
        fault_codes=["P0562"],
    )
    assert created is True
    store.save_trip(
        {
            "trip_id": "TRP-OFF-1",
            "vehicle_id": "TN-57-DV-1042",
            "route_id": "RTE-OFF-1",
            "status": "IN_PROGRESS",
            "assigned_at": clock().isoformat(),
        }
    )
    store.save_route_cache("TN-57-DV-1042", '{"route_id":"RTE-OFF-1"}')
    store.save_telemetry_cache("TN-57-DV-1042", '{"speed_kmh":0}')
    digest = journal.append({"op": "agent1.detect", "vehicle_id": "TN-57-DV-1042"})
    journal.webhook("BK-OFF-1", "book", "MECH-1", "delivered")

    # Read-your-writes works locally while offline
    assert store.get_profile("TN-57-DV-1042") == prof
    assert store.get_incident(inc.incident_id) is not None
    assert store.get_active_trip("TN-57-DV-1042")["trip_id"] == "TRP-OFF-1"
    assert journal.verify() == (1, digest)

    summary = env["outbox"].status_summary()
    assert summary["pending_count"] == 7
    assert summary["synced_count"] == 0

    # 2. Failed sync attempts increment backoff & never discard events
    res1 = coord.worker.sync_pending(now=clock())
    assert res1["failed"] == 7
    assert env["outbox"].status_summary()["failed_count"] == 7
    assert env["outbox"].status_summary()["pending_count"] == 7
    assert compute_backoff_seconds(1) == 2.0
    assert compute_backoff_seconds(3) == 8.0

    # Too early before 2s backoff expires: nothing due yet
    clock.advance(1.0)
    assert env["outbox"].pending_due(clock()) == []

    # 3. Connectivity returns & backoff elapses -> drains cleanly
    env["client"].state["online"] = True
    clock.advance(2.0)
    res2 = coord.worker.sync_pending(now=clock())
    assert res2 == {"synced": 7, "failed": 0, "skipped_duplicates": 0, "conflicts": 0}

    status = coord.worker.status(check_atlas=True)
    assert status["atlas_connected"] is True
    assert status["pending_count"] == 0
    assert status["synced_count"] == 7
    assert status["last_successful_sync"] is not None

    # Verify Atlas received exact preserved IDs & records
    assert coord.cloud_incidents.get_profile("TN-57-DV-1042") == prof
    cloud_inc = coord.cloud_incidents.get_incident(inc.incident_id)
    assert cloud_inc is not None and cloud_inc.incident_id == inc.incident_id
    assert coord.cloud_incidents.get_active_trip("TN-57-DV-1042")["trip_id"] == "TRP-OFF-1"
    assert len(coord.cloud_audit.list_audit_records(node_id="edge-node-1")) == 1
    assert coord.cloud_audit.dead_letters() == []

    # 4. Re-enqueuing an identical event_id is skipped idempotently (no duplicate)
    dup_event = env["outbox"].enqueue(
        entity_type="audit",
        entity_id="dup",
        operation="append",
        payload={"node_id": "edge-node-1", "sequence": 1, "previous": "0" * 64, "digest": digest, "entry": {}},
        event_id=env["outbox"]._conn.execute("SELECT event_id FROM sync_events LIMIT 1").fetchone()["event_id"],
    )
    assert dup_event.status == "SYNCED"

    # Simulate an unacknowledged local duplicate of an already-applied cloud event_id
    env["outbox"].enqueue(
        entity_type="profile",
        entity_id="TN-57-DV-1042",
        operation="upsert",
        payload={"profile": prof.model_dump(mode="json")},
        event_id="EVT-DUP-CHECK",
    )
    coord.ledger.mark_applied(
        event_id="EVT-DUP-CHECK",
        entity_type="profile",
        entity_id="TN-57-DV-1042",
        operation="upsert",
        source_node="other-node",
    )
    res3 = coord.worker.sync_pending(now=clock())
    assert res3["skipped_duplicates"] == 1


@pytest.mark.asyncio
async def test_conflict_policies_for_closed_incident_merge_and_offline_lock(tmp_path) -> None:
    env = _setup_hybrid(tmp_path, online=True)
    clock: _ManualClock = env["clock"]
    coord: HybridBackendCoordinator = env["coord"]
    store: HybridIncidentStore = env["incidents"]
    locks: HybridResourceLockManager = env["locks"]

    # Cloud already has a CLOSED incident, an OPEN thermal incident, and an active lock
    cloud_closed, _ = coord.cloud_incidents.open_or_correlate_incident(
        vehicle_id="TN-59-RF-1000",
        incident_domain=IncidentDomain.MECHANICAL_BREAKDOWN,
        summary="Initial cloud breakdown",
        latitude=10.3,
        longitude=77.9,
        timestamp=clock(),
    )
    coord.cloud_incidents.close_incident(cloud_closed.incident_id, closed_at=clock() + timedelta(minutes=20))
    cloud_open, _ = coord.cloud_incidents.open_or_correlate_incident(
        vehicle_id="TN-59-RF-2000",
        incident_domain=IncidentDomain.CARGO_THERMAL_FAULT,
        summary="Cloud thermal alert",
        latitude=10.4,
        longitude=78.0,
        timestamp=clock(),
        fault_codes=["T1"],
    )
    win_start = clock()
    win_end = clock() + timedelta(hours=2)
    await coord.cloud_locks.acquire(
        provider_resource_id="TOW-01",
        incident_id="INC-CLOUD-OWNER",
        window_start=win_start,
        window_end=win_end,
        ttl_seconds=300,
        now=clock(),
    )

    # Now this edge node goes offline and creates conflicting local updates
    env["client"].state["online"] = False
    env["outbox"].enqueue(
        entity_type="incident",
        entity_id=cloud_closed.incident_id,
        operation="open_or_correlate",
        client_timestamp=clock() + timedelta(minutes=5),
        payload={
            "incident_id": cloud_closed.incident_id,
            "vehicle_id": "TN-59-RF-1000",
            "incident_domain": IncidentDomain.MECHANICAL_BREAKDOWN.value,
            "summary": "Stale offline update",
            "opened_at": clock().isoformat(),
            "updated_at": (clock() + timedelta(minutes=5)).isoformat(),
        },
    )
    store.open_or_correlate_incident(
        vehicle_id="TN-59-RF-2000",
        incident_domain=IncidentDomain.CARGO_THERMAL_FAULT,
        summary="Offline thermal alert",
        latitude=10.4,
        longitude=78.0,
        timestamp=clock() + timedelta(minutes=1),
        driver_report="Reefer alarm beeping",
        fault_codes=["T2"],
    )
    offline_lease = await locks.acquire(
        provider_resource_id="TOW-01",
        incident_id="INC-OFFLINE-NODE",
        window_start=win_start,
        window_end=win_end,
        ttl_seconds=300,
        now=clock(),
    )
    assert offline_lease.incident_id == "INC-OFFLINE-NODE"

    # Reconnect and drain: all 3 conflicts should be handled and recorded explicitly
    env["client"].state["online"] = True
    clock.advance(5)
    result = coord.worker.sync_pending(now=clock())
    assert result["synced"] == 3
    assert result["conflicts"] == 3

    # Verify cloud state integrity
    assert coord.cloud_incidents.get_incident(cloud_closed.incident_id).status == IncidentStatus.CLOSED
    merged_open = coord.cloud_incidents.get_incident(cloud_open.incident_id)
    assert merged_open.fault_codes == ["T1", "T2"]
    assert merged_open.driver_reports == ["Reefer alarm beeping"]

    resolutions = {c["resolution"] for c in env["outbox"].status_summary()["recent_conflicts"]}
    assert resolutions == {
        "cloud_closed_preserved",
        "merged_into_cloud_open_incident",
        "cloud_lock_authoritative_conflict",
    }


@pytest.mark.asyncio
async def test_hybrid_temperature_store_buffers_and_syncs(tmp_path) -> None:
    env = _setup_hybrid(tmp_path, online=False)
    temps = HybridTemperatureStore(env["coord"], sync_on_write=True)
    t0 = env["clock"]()
    await temps.append("TN-59-RF-8811", "PROF-1", t0, -19.5)
    await temps.append("TN-59-RF-8811", "PROF-1", t0 + timedelta(minutes=5), -18.0)

    local_series = await temps.recent("TN-59-RF-8811", "PROF-1", t0 - timedelta(minutes=1), t0 + timedelta(minutes=10))
    assert local_series == [(t0, -19.5), (t0 + timedelta(minutes=5), -18.0)]

    env["client"].state["online"] = True
    env["clock"].advance(5)
    res = env["coord"].worker.sync_pending(now=env["clock"]())
    assert res["synced"] == 2
    cloud_series = await env["coord"].cloud_temperatures.recent(
        "TN-59-RF-8811", "PROF-1", t0 - timedelta(minutes=1), t0 + timedelta(minutes=10)
    )
    assert cloud_series == [(t0, -19.5), (t0 + timedelta(minutes=5), -18.0)]


def test_sync_on_write_fast_path_and_graceful_offline_deferral(tmp_path) -> None:
    env = _setup_hybrid(tmp_path, online=True, sync_on_write=True)
    store: HybridIncidentStore = env["incidents"]
    prof = _profile("PROF-FAST-1", "TN-57-FAST-01")
    store.save_profile(prof)
    assert env["outbox"].status_summary()["pending_count"] == 0
    assert env["coord"].cloud_incidents.get_profile("TN-57-FAST-01") == prof

    # Drop connectivity mid-flight; write still succeeds locally and queues in backoff
    env["client"].state["online"] = False
    inc, created = store.open_or_correlate_incident(
        vehicle_id="TN-57-FAST-01",
        incident_domain=IncidentDomain.MECHANICAL_BREAKDOWN,
        summary="Transient outage incident",
        latitude=10.35,
        longitude=77.98,
        timestamp=env["clock"](),
    )
    assert created is True
    assert store.get_incident(inc.incident_id) is not None
    summary = env["outbox"].status_summary()
    assert summary["failed_count"] == 1
    assert summary["pending_count"] == 1


def test_fast_path_does_not_block_when_sync_lock_is_held(tmp_path) -> None:
    import threading
    import time

    env = _setup_hybrid(tmp_path, online=True, sync_on_write=True)
    worker = env["coord"].worker
    env["outbox"].enqueue(
        entity_type="staff_session",
        entity_id="sess-lock-test",
        operation="create",
        payload={"session_hash": "sess-lock-test", "role": "dispatcher", "expires_at_ts": 9999999999},
    )

    locked = threading.Event()
    release = threading.Event()

    def hold_lock() -> None:
        with worker._sync_lock:
            locked.set()
            release.wait(timeout=5.0)

    t = threading.Thread(target=hold_lock, daemon=True)
    t.start()
    assert locked.wait(timeout=2.0)
    try:
        start = time.monotonic()
        env["coord"].try_sync_fast_path()
        elapsed = time.monotonic() - start
        assert elapsed < 0.5, f"try_sync_fast_path blocked for {elapsed:.2f}s while sync lock was held"
        assert env["outbox"].status_summary()["pending_count"] == 1
    finally:
        release.set()
        t.join(timeout=2.0)

