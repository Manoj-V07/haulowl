"""Integration tests for Phase 1-5 FastAPI app startup and APIs with MongoDB/Hybrid storage."""

from __future__ import annotations

import copy
import json
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi.testclient import TestClient
from pymongo.errors import DuplicateKeyError

from haulowl.infra.mongodb_client import MongoClientManager, MongoConfig
from haulowl.phase5.api import create_app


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
            raise ConnectionError("Atlas unreachable")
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


def test_phase5_app_boots_offline_and_syncs_via_api(tmp_path, monkeypatch) -> None:
    secret_uri = "mongodb+srv://appuser:SuperSecretAppPass@cluster0.example.mongodb.net/"
    fake_client = _FakeClient(online=False)
    manager = MongoClientManager(
        MongoConfig(uri=secret_uri, database="haulowl_app"),
        client_factory=lambda _: fake_client,
    )

    monkeypatch.setenv("HAULOWL_STORAGE_BACKEND", "mongodb")
    monkeypatch.setenv("HAULOWL_LOCAL_SQLITE_PATH", str(tmp_path / "haulowl.db"))
    monkeypatch.setenv("HAULOWL_AUDIT_PATH", str(tmp_path / "haulowl-audit.db"))
    monkeypatch.setenv("HAULOWL_RESCUE_LOCK_PATH", str(tmp_path / "haulowl-locks.db"))
    monkeypatch.setenv("HAULOWL_RESCUE_CHECKPOINT_PATH", str(tmp_path / "haulowl-checkpoints.db"))
    monkeypatch.setenv("HAULOWL_DISPATCHER_TOKEN", "disp-secret-token")
    monkeypatch.setenv("HAULOWL_SYNC_ENABLED", "0")

    app = create_app(mongo_manager=manager)
    with TestClient(app) as client:
        # 1. Config endpoint confirms mongodb hybrid mode without leaking credentials
        cfg_res = client.get("/api/auth/config")
        assert cfg_res.status_code == 200
        cfg_body = cfg_res.json()
        assert cfg_body["storage_backend"] == "mongodb"
        assert cfg_body["hybrid_sync_enabled"] is True
        assert "SuperSecretAppPass" not in json.dumps(cfg_body)

        # 2. Staff signup & login work offline
        reg_res = client.post(
            "/api/auth/register",
            json={
                "role": "dispatcher",
                "name": "Dispatcher One",
                "username": "disp_one",
                "password": "password123",
            },
        )
        assert reg_res.status_code == 201
        staff_token = reg_res.json()["token"]
        headers = {"Authorization": f"Bearer {staff_token}"}

        # 3. Profile registration, driver signup, and driver report work offline
        deadline = (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat()
        prof_res = client.put(
            "/profiles/TN-57-DV-1042",
            json={
                "profile_id": "PROF-APP-1",
                "vehicle_id": "TN-57-DV-1042",
                "body_type": "DRY_VAN",
                "powertrain": "DIESEL",
                "cargo": {"category": "GENERAL_DRY", "payload_weight_kg": 5000},
                "dimensions_weight": {
                    "height_m": 3.6,
                    "width_m": 2.4,
                    "length_m": 10.0,
                    "loaded_gvw_kg": 12000,
                    "axle_count": 2,
                },
                "delivery_deadline": deadline,
            },
        )
        assert prof_res.status_code == 200

        drv_res = client.post(
            "/api/auth/drivers/register",
            json={
                "name": "Driver Kumar",
                "username": "kumar",
                "password": "password123",
                "vehicle_id": "TN-57-DV-1042",
            },
        )
        assert drv_res.status_code == 201

        rep_res = client.post(
            "/driver/text",
            json={
                "vehicle_id": "TN-57-DV-1042",
                "report_id": "REP-APP-1",
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "text": "Engine won't restart near Dindigul",
                "language": "en",
                "location": {"latitude": 10.35, "longitude": 77.98},
            },
        )
        assert rep_res.status_code == 200

        # 4. Storage status reports offline Atlas + pending outbox without credentials
        st_offline = client.get("/api/dispatcher/storage-status", headers=headers)
        assert st_offline.status_code == 200
        st_json = st_offline.json()
        assert st_json["atlas_connected"] is False
        assert st_json["sqlite_status"] == "ok"
        assert st_json["pending_count"] > 0
        assert "SuperSecretAppPass" not in json.dumps(st_json)

        # 5. Reconnect Atlas and trigger manual sync via dispatcher API
        fake_client.state["online"] = True
        app.state.hybrid_coordinator.outbox._conn.execute(
            "UPDATE sync_events SET next_retry_at = '2000-01-01T00:00:00+00:00'"
        )
        app.state.hybrid_coordinator.outbox._conn.commit()
        sync_res = client.post("/api/dispatcher/sync", headers=headers)
        assert sync_res.status_code == 200
        sync_body = sync_res.json()
        assert sync_body["sync_result"]["synced"] > 0
        assert sync_body["status"]["atlas_connected"] is True
        assert sync_body["status"]["pending_count"] == 0

        # 6. Verify Atlas collections now contain migrated profile, incident, driver, and audit logs
        cloud_db = fake_client["haulowl_app"]
        assert cloud_db["profiles"].find_one({"vehicle_id": "TN-57-DV-1042"}) is not None
        assert cloud_db["incidents"].find_one({"vehicle_id": "TN-57-DV-1042"}) is not None
        assert cloud_db["drivers"].find_one({"username": "kumar"}) is not None
        assert len(cloud_db["audit_logs"]._docs) > 0
