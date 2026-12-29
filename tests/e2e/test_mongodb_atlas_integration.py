"""Optional live MongoDB Atlas connectivity and store tests (runs only when HAULOWL_TEST_MONGODB_URI is set)."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from haulowl.infra.lock_manager import ResourceLockConflictError
from haulowl.infra.mongodb_client import MongoClientManager, MongoConfig
from haulowl.infra.mongodb_incident_store import MongoIncidentStore
from haulowl.infra.mongodb_lock_manager import MongoResourceLockManager
from haulowl.schemas.incident import IncidentDomain
from haulowl.schemas.profile import (
    BodyType,
    CargoCategory,
    CargoSpec,
    DimensionsWeight,
    Powertrain,
    VehicleShipmentProfile,
)


@pytest.mark.skipif(
    not os.getenv("HAULOWL_TEST_MONGODB_URI"),
    reason="Set HAULOWL_TEST_MONGODB_URI to run live MongoDB Atlas integration tests.",
)
def test_live_atlas_connectivity_and_crud():
    pytest.importorskip("pymongo")
    config = MongoConfig(
        uri=os.environ["HAULOWL_TEST_MONGODB_URI"],
        database=os.getenv("HAULOWL_TEST_MONGODB_DATABASE", "haulowl_test"),
    )
    manager = MongoClientManager(config)
    suffix = uuid4().hex[:8]
    vehicle_id = f"TEST-ATLAS-{suffix}"
    profile_id = f"PROF-ATLAS-{suffix}"
    try:
        health = manager.verify_connectivity()
        assert health["connected"] is True
        assert health["supports_transactions"] is True

        store = MongoIncidentStore(manager)
        locks = MongoResourceLockManager(manager, use_transactions=True)
        now = datetime.now(timezone.utc)
        profile = VehicleShipmentProfile(
            profile_id=profile_id,
            vehicle_id=vehicle_id,
            body_type=BodyType.DRY_VAN,
            powertrain=Powertrain.DIESEL,
            cargo=CargoSpec(category=CargoCategory.GENERAL_DRY, payload_weight_kg=5000),
            dimensions_weight=DimensionsWeight(
                height_m=3.6, width_m=2.4, length_m=10.0, loaded_gvw_kg=12000, axle_count=2
            ),
            delivery_deadline=now + timedelta(hours=6),
        )
        store.save_profile(profile)
        assert store.get_profile(vehicle_id) is not None

        inc1, created1 = store.open_or_correlate_incident(
            vehicle_id=vehicle_id,
            incident_domain=IncidentDomain.MECHANICAL_BREAKDOWN,
            summary="Atlas integration smoke test",
            latitude=10.35,
            longitude=77.98,
            timestamp=now,
        )
        assert created1 is True
        inc2, created2 = store.open_or_correlate_incident(
            vehicle_id=vehicle_id,
            incident_domain=IncidentDomain.MECHANICAL_BREAKDOWN,
            summary="Follow-up",
            latitude=10.35,
            longitude=77.98,
            timestamp=now + timedelta(seconds=10),
        )
        assert created2 is False
        assert inc2.incident_id == inc1.incident_id
        store.close_incident(inc1.incident_id)

        lease = locks.acquire_sync(
            provider_resource_id=f"RES-{suffix}",
            incident_id=inc1.incident_id,
            window_start=now,
            window_end=now + timedelta(hours=1),
            ttl_seconds=60,
            now=now,
        )
        with pytest.raises(ResourceLockConflictError):
            locks.acquire_sync(
                provider_resource_id=f"RES-{suffix}",
                incident_id="INC-CONFLICT",
                window_start=now,
                window_end=now + timedelta(hours=1),
                ttl_seconds=60,
                now=now,
            )
        assert locks.release_sync(lease.lock_id, lease.owner_token) is True
    finally:
        manager.close()
