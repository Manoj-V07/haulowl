"""Unit and concurrency tests for SQLiteIncidentStore and SQLiteResourceLockManager."""

import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from haulowl.infra import (
    ResourceLockConflictError,
    SQLiteIncidentStore,
    SQLiteResourceLockManager,
)
from haulowl.schemas import IncidentDomain, IncidentStatus


def test_incident_correlation_allows_concurrent_domains_on_same_vehicle() -> None:
    store = SQLiteIncidentStore(":memory:")
    t0 = datetime(2026, 12, 8, 12, 0, tzinfo=timezone.utc)
    vehicle_id = "TN-59-RF-8811"

    mech1, created1 = store.open_or_correlate_incident(
        vehicle_id=vehicle_id,
        incident_domain=IncidentDomain.MECHANICAL_BREAKDOWN,
        summary="Engine won't restart",
        latitude=10.35,
        longitude=77.98,
        timestamp=t0,
        driver_report="Engine won't restart",
        fault_codes=["P0335"],
    )
    assert created1 is True

    # Follow-up update in same domain must correlate onto mech1
    mech2, created2 = store.open_or_correlate_incident(
        vehicle_id=vehicle_id,
        incident_domain=IncidentDomain.MECHANICAL_BREAKDOWN,
        summary="Starter relay dead",
        latitude=10.35,
        longitude=77.98,
        timestamp=t0 + timedelta(minutes=2),
        driver_report="Battery voltage OK, starter silent",
        fault_codes=["P0335", "P0615"],
    )
    assert created2 is False
    assert mech2.incident_id == mech1.incident_id
    assert len(mech2.driver_reports) == 2
    assert mech2.fault_codes == ["P0335", "P0615"]

    # Separate cargo thermal fault on same truck must open a second independent incident
    cargo_inc, created3 = store.open_or_correlate_incident(
        vehicle_id=vehicle_id,
        incident_domain=IncidentDomain.CARGO_THERMAL_FAULT,
        summary="Reefer compartment warming",
        latitude=10.35,
        longitude=77.98,
        timestamp=t0 + timedelta(minutes=3),
        fault_codes=["RF_COMP_TRIP"],
        payload_patch={"cargo_temp_c": -17.0},
    )
    assert created3 is True
    assert cargo_inc.incident_id != mech1.incident_id

    # Separate security tamper alert on same truck must open a third independent incident
    sec_inc, created4 = store.open_or_correlate_incident(
        vehicle_id=vehicle_id,
        incident_domain=IncidentDomain.SECURITY_TAMPER,
        summary="Rear cargo door opened outside geofence",
        latitude=10.35,
        longitude=77.98,
        timestamp=t0 + timedelta(minutes=4),
    )
    assert created4 is True

    open_list = store.list_open_incidents(vehicle_id=vehicle_id)
    assert len(open_list) == 3
    assert {inc.incident_domain for inc in open_list} == {
        IncidentDomain.MECHANICAL_BREAKDOWN,
        IncidentDomain.CARGO_THERMAL_FAULT,
        IncidentDomain.SECURITY_TAMPER,
    }

    # Closing one incident allows a fresh one in that domain later
    closed = store.close_incident(mech1.incident_id, closed_at=t0 + timedelta(minutes=30))
    assert closed.status == IncidentStatus.CLOSED
    mech_new, created5 = store.open_or_correlate_incident(
        vehicle_id=vehicle_id,
        incident_domain=IncidentDomain.MECHANICAL_BREAKDOWN,
        summary="Subsequent breakdown",
        latitude=10.40,
        longitude=77.99,
        timestamp=t0 + timedelta(hours=2),
    )
    assert created5 is True
    assert mech_new.incident_id != mech1.incident_id
    store.close()


@pytest.mark.asyncio
async def test_atomic_lock_manager_prevents_concurrent_double_booking() -> None:
    lock_mgr = SQLiteResourceLockManager(":memory:")
    t0 = datetime(2026, 12, 8, 13, 0, tzinfo=timezone.utc)
    win_start = t0
    win_end = t0 + timedelta(hours=2)

    async def try_reserve(idx: int):
        return await lock_mgr.acquire(
            provider_resource_id="TOW-HEAVY-01",
            incident_id=f"INC-{idx}",
            window_start=win_start,
            window_end=win_end,
            ttl_seconds=120,
            now=t0,
        )

    results = await asyncio.gather(
        *(try_reserve(i) for i in range(10)),
        return_exceptions=True,
    )

    leases = [r for r in results if not isinstance(r, Exception)]
    conflicts = [r for r in results if isinstance(r, ResourceLockConflictError)]
    assert len(leases) == 1
    assert len(conflicts) == 9

    winner = leases[0]

    # Wrong owner token cannot release
    assert await lock_mgr.release(winner.lock_id, "wrong-token") is False

    # Non-overlapping window on same resource succeeds immediately
    later_lease = await lock_mgr.acquire(
        provider_resource_id="TOW-HEAVY-01",
        incident_id="INC-LATER",
        window_start=win_end,
        window_end=win_end + timedelta(hours=2),
        ttl_seconds=120,
        now=t0,
    )
    assert later_lease.incident_id == "INC-LATER"

    # Correct owner token releases winner lock so another incident can acquire same window
    assert await lock_mgr.release(winner.lock_id, winner.owner_token) is True
    reacquired = await lock_mgr.acquire(
        provider_resource_id="TOW-HEAVY-01",
        incident_id="INC-NEXT",
        window_start=win_start,
        window_end=win_end,
        ttl_seconds=10,
        now=t0,
    )
    assert reacquired.incident_id == "INC-NEXT"

    # Expired TTL lease does not block acquisition after expiry
    after_ttl = await lock_mgr.acquire(
        provider_resource_id="TOW-HEAVY-01",
        incident_id="INC-AFTER-TTL",
        window_start=win_start,
        window_end=win_end,
        ttl_seconds=60,
        now=t0 + timedelta(seconds=15),
    )
    assert after_ttl.incident_id == "INC-AFTER-TTL"
    lock_mgr.close()
