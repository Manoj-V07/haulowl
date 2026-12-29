"""Unit tests for the SQLite-to-MongoDB Atlas migration utility."""

from __future__ import annotations

import copy
import json
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

from pymongo.errors import DuplicateKeyError

from haulowl.infra.driver_accounts import DriverAccounts
from haulowl.infra.incident_store import SQLiteIncidentStore
from haulowl.infra.lock_manager import SQLiteResourceLockManager
from haulowl.infra.migrate_sqlite_to_mongodb import migrate_sqlite_to_mongodb
from haulowl.infra.mongodb_client import MongoClientManager, MongoConfig
from haulowl.infra.staff_access import StaffAccess
from haulowl.phase5.journal import Journal
from haulowl.schemas.incident import IncidentDomain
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
        actual = doc.get(key)
        if isinstance(expected, dict):
            for op, val in expected.items():
                if op == "$ne" and actual == val:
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


class _FakeCollection:
    def __init__(self, name: str, fail_on_id: str | None = None, secret_uri: str = ""):
        self.name = name
        self.fail_on_id = fail_on_id
        self.secret_uri = secret_uri
        self._lock = threading.RLock()
        self._docs: list[dict[str, Any]] = []
        self._indexes: list[dict[str, Any]] = []

    def create_index(self, keys, **kwargs):
        self._indexes.append({"keys": list(keys), **kwargs})
        return kwargs.get("name", "idx")

    def find_one(self, query: dict[str, Any]):
        for doc in self._docs:
            if _matches(doc, query):
                return copy.deepcopy(doc)
        return None

    def find(self, query: dict[str, Any]):
        return _FakeCursor([copy.deepcopy(d) for d in self._docs if _matches(d, query)])

    def insert_one(self, doc: dict[str, Any]):
        if self.fail_on_id and (doc.get("profile_id") == self.fail_on_id or doc.get("incident_id") == self.fail_on_id):
            raise RuntimeError(f"Write rejected for {self.secret_uri}")
        for idx_def in self._indexes:
            if not idx_def.get("unique"):
                continue
            partial = idx_def.get("partialFilterExpression")
            if partial and not _matches(doc, partial):
                continue
            fields = [k for k, _ in idx_def["keys"]]
            vals = tuple(doc.get(f) for f in fields)
            if idx_def.get("sparse") and all(v is None for v in vals):
                continue
            for existing in self._docs:
                if partial and not _matches(existing, partial):
                    continue
                if tuple(existing.get(f) for f in fields) == vals:
                    raise DuplicateKeyError("E11000 duplicate")
        self._docs.append(copy.deepcopy(doc))

    def replace_one(self, query: dict[str, Any], replacement: dict[str, Any], upsert: bool = False):
        stored = copy.deepcopy(replacement)
        for pos, doc in enumerate(self._docs):
            if _matches(doc, query):
                self._docs[pos] = stored
                return
        if upsert:
            self._docs.append(stored)


class _FakeDatabase:
    def __init__(self, fail_on_id: str | None = None, secret_uri: str = ""):
        self._cols: dict[str, _FakeCollection] = {}
        self.fail_on_id = fail_on_id
        self.secret_uri = secret_uri

    def __getitem__(self, name: str) -> _FakeCollection:
        if name not in self._cols:
            self._cols[name] = _FakeCollection(name, fail_on_id=self.fail_on_id, secret_uri=self.secret_uri)
        return self._cols[name]


class _FakeClient:
    def __init__(self, fail_on_id: str | None = None, secret_uri: str = ""):
        self._db = _FakeDatabase(fail_on_id=fail_on_id, secret_uri=secret_uri)

    def __getitem__(self, name: str) -> _FakeDatabase:
        return self._db

    def close(self):
        pass


def _seed_sqlite_workspace(tmp_path, now: datetime) -> dict[str, Any]:
    main_db = tmp_path / "haulowl.db"
    audit_db = tmp_path / "haulowl-audit.db"
    locks_db = tmp_path / "haulowl-rescue-locks.db"

    incidents = SQLiteIncidentStore(main_db)
    prof = VehicleShipmentProfile(
        profile_id="PROF-MIG-1",
        vehicle_id="TN-57-DV-1042",
        body_type=BodyType.DRY_VAN,
        powertrain=Powertrain.DIESEL,
        cargo=CargoSpec(category=CargoCategory.GENERAL_DRY, payload_weight_kg=5000),
        dimensions_weight=DimensionsWeight(
            height_m=3.6, width_m=2.4, length_m=10.0, loaded_gvw_kg=12000, axle_count=2
        ),
        delivery_deadline=now + timedelta(hours=8),
    )
    incidents.save_profile(prof)
    inc1, _ = incidents.open_or_correlate_incident(
        vehicle_id="TN-57-DV-1042",
        incident_domain=IncidentDomain.MECHANICAL_BREAKDOWN,
        summary="Engine trouble",
        latitude=10.35,
        longitude=77.98,
        timestamp=now - timedelta(minutes=15),
        driver_report="Stopped on shoulder",
        fault_codes=["P0335"],
    )
    incidents.save_trip(
        {
            "trip_id": "TRP-MIG-1",
            "vehicle_id": "TN-57-DV-1042",
            "route_id": "RTE-MIG-1",
            "status": "IN_PROGRESS",
            "assigned_at": (now - timedelta(hours=1)).isoformat(),
        }
    )
    incidents.save_route_cache("TN-57-DV-1042", '{"route_id":"RTE-MIG-1"}')
    incidents.save_telemetry_cache("TN-57-DV-1042", '{"speed_kmh":55}')

    accounts = DriverAccounts(incidents)
    accounts.register("driver1", "Driver One", "pass12345", "drv-tok", "TN-57-DV-1042")
    accounts.ensure_trip_secret("TRP-MIG-1")
    staff = StaffAccess(accounts)
    staff.register  # ensure staff tables initialized via execute
    accounts.execute(
        "INSERT INTO staff_accounts (role, username, name, salt, password_hash) VALUES (?, ?, ?, ?, ?)",
        ("dispatcher", "disp1", "Disp One", "11" * 16, "hash-val"),
    )
    incidents.close()

    journal = Journal(audit_db)
    digest = journal.append({"op": "agent1.detect", "vehicle_id": "TN-57-DV-1042"})
    journal.webhook("BK-MIG-1", "book", "MECH-1", "delivered")
    journal.close()

    locks = SQLiteResourceLockManager(locks_db)
    lease = locks.acquire_sync(
        provider_resource_id="MECH-1",
        incident_id=inc1.incident_id,
        window_start=now,
        window_end=now + timedelta(hours=2),
        ttl_seconds=600,
        now=now,
    )
    # Also insert an expired lock that should be skipped automatically
    locks.acquire_sync(
        provider_resource_id="TOW-OLD",
        incident_id="INC-OLD",
        window_start=now - timedelta(hours=4),
        window_end=now - timedelta(hours=2),
        ttl_seconds=60,
        now=now - timedelta(hours=4),
    )
    locks.close()

    return {
        "main_db": main_db,
        "audit_db": audit_db,
        "locks_db": locks_db,
        "incident_id": inc1.incident_id,
        "digest": digest,
        "lease_id": lease.lock_id,
    }


def test_sqlite_to_mongodb_migration_dry_run_idempotency_and_caches(tmp_path) -> None:
    now = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
    seeded = _seed_sqlite_workspace(tmp_path, now)
    client = _FakeClient()
    cfg = MongoConfig(uri="mongodb+srv://user:pass@cluster0.example.mongodb.net/", database="haulowl")
    mgr = MongoClientManager(cfg, client_factory=lambda _: client)

    # 1. Dry-run previews counts without writing anything
    dry = migrate_sqlite_to_mongodb(mgr, base_dir=tmp_path, dry_run=True, now=now)
    assert set(dry.detected_files.keys()) == {"main", "audit", "locks"}
    assert dry.collections["profiles"].migrated == 1
    assert dry.collections["incidents"].migrated == 1
    assert dry.collections["driver_trips"].migrated == 1
    assert dry.collections["drivers"].migrated == 3  # driver + trip_access + staff
    assert dry.collections["resource_locks"].migrated == 1  # expired lock excluded
    assert dry.collections["audit_logs"].migrated == 1
    assert dry.collections["webhook_deliveries"].migrated == 1
    assert "route_cache" not in dry.collections
    assert "telemetry" not in dry.collections
    assert client["haulowl"]["profiles"]._docs == []

    # 2. Live migration preserves IDs, timestamps, and skips caches by default
    first = migrate_sqlite_to_mongodb(mgr, base_dir=tmp_path, node_id="legacy-node", dry_run=False, now=now)
    assert first.failures == []
    assert first.collections["incidents"].migrated == 1
    assert client["haulowl"]["incidents"].find_one({"incident_id": seeded["incident_id"]}) is not None
    assert client["haulowl"]["resource_locks"].find_one({"lock_id": seeded["lease_id"]}) is not None
    assert client["haulowl"]["audit_logs"].find_one({"digest": seeded["digest"]})["node_id"] == "legacy-node"
    assert client["haulowl"]["route_cache"]._docs == []

    # 3. Rerunning is 100% idempotent
    second = migrate_sqlite_to_mongodb(mgr, base_dir=tmp_path, node_id="legacy-node", dry_run=False, now=now)
    assert second.failures == []
    for stats in second.collections.values():
        assert stats.migrated == 0
        assert stats.skipped >= 1

    # 4. Opting into --include-caches migrates transient route/telemetry caches
    with_caches = migrate_sqlite_to_mongodb(
        mgr, base_dir=tmp_path, node_id="legacy-node", include_caches=True, now=now
    )
    assert with_caches.collections["route_cache"].migrated == 1
    assert with_caches.collections["telemetry"].migrated == 1

    # 5. Original SQLite files remain untouched and present
    assert seeded["main_db"].is_file()
    assert seeded["audit_db"].is_file()
    assert seeded["locks_db"].is_file()


def test_migration_failure_sanitizes_credentials(tmp_path) -> None:
    now = datetime(2026, 12, 12, 12, 0, tzinfo=timezone.utc)
    _seed_sqlite_workspace(tmp_path, now)
    secret_uri = "mongodb+srv://migrator:TopSecretMigration99@cluster0.example.mongodb.net/"
    client = _FakeClient(fail_on_id="PROF-MIG-1", secret_uri=secret_uri)
    mgr = MongoClientManager(MongoConfig(uri=secret_uri, database="haulowl"), client_factory=lambda _: client)

    report = migrate_sqlite_to_mongodb(mgr, base_dir=tmp_path, now=now)
    assert report.collections["profiles"].failed == 1
    assert len(report.failures) == 1
    serialized = json.dumps(report.to_dict())
    assert "TopSecretMigration99" not in serialized
    assert "migrator" not in serialized
    assert report.collections["incidents"].migrated == 1
