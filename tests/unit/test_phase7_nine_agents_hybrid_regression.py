"""Phase 7 regression test verifying all 9 agents over the hybrid SQLite + MongoDB Atlas backend."""

from __future__ import annotations

import copy
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi.testclient import TestClient
from pymongo.errors import DuplicateKeyError

from haulowl.infra.mongodb_client import MongoClientManager, MongoConfig
from haulowl.phase4.models import SafetyBatch, SafetyHazard
from haulowl.phase5.api import create_app
from haulowl.schemas.events import GeoLocation
from haulowl.simulators.telemetry_simulator import TelemetrySimulator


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
            self._docs.sort(key=lambda d: (d.get(field) is None, d.get(field)), reverse=(direction < 0))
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
            raise ConnectionError("Atlas temporarily offline")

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


class _FakeAdmin:
    def __init__(self, state: dict[str, bool]):
        self._state = state

    def command(self, name: str):
        if name == "ping" and not self._state["online"]:
            raise ConnectionError("Atlas offline")
        if name == "hello":
            return {"setName": "atlas-rs0"}
        return {"ok": 1}


class _FakeClient:
    def __init__(self, online: bool = True):
        self.state = {"online": online}
        self.admin = _FakeAdmin(self.state)
        self._dbs: dict[str, _FakeDatabase] = {}

    def __getitem__(self, name: str) -> _FakeDatabase:
        return self._dbs.setdefault(name, _FakeDatabase(self.state))

    def close(self):
        pass


def test_all_nine_agents_operate_and_sync_in_hybrid_mongodb_mode(tmp_path, monkeypatch) -> None:
    now = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)
    fake_client = _FakeClient(online=True)
    manager = MongoClientManager(
        MongoConfig(uri="mongodb+srv://user:pass@cluster0.example.mongodb.net/", database="haulowl_reg"),
        client_factory=lambda _: fake_client,
    )

    monkeypatch.setenv("HAULOWL_STORAGE_BACKEND", "mongodb")
    monkeypatch.setenv("HAULOWL_LOCAL_SQLITE_PATH", str(tmp_path / "haulowl.db"))
    monkeypatch.setenv("HAULOWL_AUDIT_PATH", str(tmp_path / "haulowl-audit.db"))
    monkeypatch.setenv("HAULOWL_RESCUE_LOCK_PATH", str(tmp_path / "haulowl-locks.db"))
    monkeypatch.setenv("HAULOWL_RESCUE_CHECKPOINT_PATH", str(tmp_path / "haulowl-checkpoints.db"))
    monkeypatch.setenv("HAULOWL_DISPATCHER_TOKEN", "disp-tok")
    monkeypatch.setenv("HAULOWL_SAFETY_PROVIDER_TOKEN", "safety-tok")
    monkeypatch.setenv("HAULOWL_LOCAL_BOOKING_GATEWAY", "1")
    monkeypatch.setenv("HAULOWL_SYNC_ENABLED", "0")

    dry_sim = TelemetrySimulator.diesel_dry_van_dindigul(now)
    dry_vid = dry_sim.profile.vehicle_id
    loopb_vid = "TN-57-LOOPB-01"
    loopb_profile = dry_sim.profile.model_copy(update={"vehicle_id": loopb_vid, "profile_id": "PROF-LOOPB-01"})
    monkeypatch.setenv("HAULOWL_DRIVER_TOKENS", f'{{"{loopb_vid}":"drv-tok"}}')

    reefer_sim = TelemetrySimulator.reefer_cooling_loss_with_tamper(now)
    reefer_vid = reefer_sim.profile.vehicle_id
    current_now = now

    app = create_app(mongo_manager=manager, clock=lambda: current_now)
    disp_headers = {"Authorization": "Bearer disp-tok"}
    drv_headers = {"Authorization": "Bearer drv-tok"}
    safety_headers = {"Authorization": "Bearer safety-tok"}

    with TestClient(app) as client:
        # --- Loop A (Agents 1-5): Reefer thermal history + Dry-van breakdown -> OR-Tools -> Saga approval ---
        assert client.put(f"/profiles/{reefer_vid}", json=reefer_sim.profile.model_dump(mode="json")).status_code == 200
        for tick in reefer_sim.ticks:
            current_now = tick.timestamp + timedelta(seconds=1)
            assert client.post("/telemetry", json=tick.model_dump(mode="json")).status_code == 200

        assert client.put(f"/profiles/{dry_vid}", json=dry_sim.profile.model_dump(mode="json")).status_code == 200
        for tick in dry_sim.ticks:
            current_now = max(current_now, tick.timestamp + timedelta(seconds=1))
            assert client.post("/telemetry", json=tick.model_dump(mode="json")).status_code == 200
        for rep in dry_sim.driver_reports:
            current_now = max(current_now, rep.timestamp + timedelta(seconds=1))
            assert client.post("/driver/report", json=rep.model_dump(mode="json")).status_code == 200

        inc_res = client.get("/api/dispatcher/incidents", headers=disp_headers)
        assert inc_res.status_code == 200
        open_incidents = inc_res.json()
        assert len(open_incidents) >= 1
        mech_entry = next(
            (item for item in open_incidents if item["incident"]["incident_domain"] == "MECHANICAL_BREAKDOWN"),
            open_incidents[0],
        )
        target_inc_id = mech_entry["incident"]["incident_id"]

        plans_res = client.get(f"/incidents/{target_inc_id}/plans", headers=disp_headers)
        assert plans_res.status_code == 200
        plans_body = plans_res.json()
        planning = plans_body["planning"]
        chosen_plan = planning.get("recommendation") or (planning.get("alternatives") or [None])[0]
        assert chosen_plan is not None, f"Expected feasible plan for {target_inc_id}, got {plans_body}"

        approve_res = client.post(
            f"/incidents/{target_inc_id}/approve-plan",
            headers=disp_headers,
            json={"plan_id": chosen_plan["plan_id"], "approved_backup_plan_ids": []},
        )
        assert approve_res.status_code == 200
        assert approve_res.json()["state"] in ("AWAITING_ACCEPTANCE", "IN_PROGRESS", "BOOKING", "CLOSING", "CLOSED")

        # --- Loop B (Agents 6-9) while temporarily offline -> Fuel/Food stops + Guidance + Safety ---
        fake_client.state["online"] = False

        assert client.put(f"/profiles/{loopb_vid}", json=loopb_profile.model_dump(mode="json")).status_code == 200
        route_payload = {
            "route_id": "nh44-dindigul-madurai",
            "polyline": [
                {"latitude": 10.3673, "longitude": 77.9803, "heading_deg": 180.0, "speed_kmh": 50.0},
                {"latitude": 9.8600, "longitude": 77.9803, "heading_deg": 180.0, "speed_kmh": 50.0},
            ],
            "tank_capacity_liters": 200,
            "full_range_km": 600,
        }
        assert client.put(f"/driver/{loopb_vid}/route", json=route_payload, headers=drv_headers).status_code == 200

        tick_payload = {
            "vehicle_id": loopb_vid,
            "timestamp": current_now.isoformat(),
            "location": {"latitude": 10.365, "longitude": 77.9803, "heading_deg": 180.0, "speed_kmh": 48.0},
            "fuel_level_liters": 90.0,
            "estimated_range_km": 220.0,
            "remaining_transit_minutes": 90.0,
        }
        assert client.post("/telemetry", json=tick_payload).status_code == 200

        stop_res = client.post(
            f"/driver/{loopb_vid}/stops/text",
            json={"text": "need diesel and lunch", "language": "en"},
            headers=drv_headers,
        )
        assert stop_res.status_code == 200
        proposal_id = stop_res.json()["proposal_id"]

        confirm_res = client.post(
            f"/driver/{loopb_vid}/stops/{proposal_id}/confirmation",
            json={"accepted": True},
            headers=drv_headers,
        )
        assert confirm_res.status_code == 200, confirm_res.text
        assert confirm_res.json()["status"] == "confirmed"

        hazard_batch = SafetyBatch(
            hazards=[
                SafetyHazard(
                    hazard_id="HAZ-REG-1",
                    kind="theft",
                    severity=4,
                    observed_at=current_now,
                    expires_at=current_now + timedelta(hours=6),
                    point=GeoLocation(latitude=9.9625, longitude=77.9803),
                )
            ]
        )
        saf_res = client.post(
            "/navigation/safety-feed",
            json=hazard_batch.model_dump(mode="json"),
            headers=safety_headers,
        )
        assert saf_res.status_code == 202

        nav_res = client.get(f"/driver/{loopb_vid}/navigation", headers=drv_headers)
        assert nav_res.status_code == 200
        offline_nav_res = client.get(f"/driver/{loopb_vid}/navigation/offline", headers=drv_headers)
        assert offline_nav_res.status_code == 200

        # Reconnect Atlas and drain all queued offline mutations
        fake_client.state["online"] = True
        app.state.hybrid_coordinator.outbox._conn.execute(
            "UPDATE sync_events SET next_retry_at = '2000-01-01T00:00:00+00:00'"
        )
        app.state.hybrid_coordinator.outbox._conn.commit()
        sync_res = client.post("/api/dispatcher/sync", headers=disp_headers)
        assert sync_res.status_code == 200
        sync_body = sync_res.json()
        assert sync_body["status"]["atlas_connected"] is True
        assert sync_body["status"]["pending_count"] == 0

        # Drain the audit record emitted by the /api/dispatcher/sync HTTP middleware itself
        app.state.hybrid_coordinator.worker.sync_pending()
        records, _ = app.state.journal.verify()
        assert records > 0
        cloud_db = fake_client["haulowl_reg"]
        assert cloud_db["profiles"].find_one({"vehicle_id": reefer_vid}) is not None
        assert cloud_db["profiles"].find_one({"vehicle_id": dry_vid}) is not None
        assert cloud_db["profiles"].find_one({"vehicle_id": loopb_vid}) is not None
        assert cloud_db["incidents"].find_one({"incident_id": target_inc_id}) is not None
        assert len(cloud_db["temperature_readings"]._docs) > 0
        assert len(cloud_db["audit_logs"]._docs) == records
