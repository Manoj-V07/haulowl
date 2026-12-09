"""Optional real PostgreSQL reservations and PostGIS registry integration."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.memory import InMemorySaver

pytest.importorskip("ortools")

from haulowl.infra.lock_manager import ResourceLockConflictError
from haulowl.infra.postgres_incident_store import PostgresIncidentStore
from haulowl.infra.postgres_lock_manager import PostgresResourceLockManager
from haulowl.phase2.api import create_app
from haulowl.phase2.discovery import PostGISRegistry
from haulowl.phase2.seed import seed_postgis
from haulowl.simulators.telemetry_simulator import TelemetrySimulator

MIGRATIONS = Path(__file__).resolve().parents[2] / "src/haulowl/infra/migrations"
NOW = datetime(2026, 12, 9, 9, tzinfo=timezone.utc)


@pytest.fixture
def postgis():
    dsn = os.getenv("HAULOWL_TEST_POSTGIS_DSN")
    if not dsn:
        pytest.skip("HAULOWL_TEST_POSTGIS_DSN is unset")
    from psycopg import connect, sql
    from psycopg.conninfo import make_conninfo

    schema_id = "phase2_test_" + uuid4().hex
    with connect(dsn, autocommit=True) as admin:
        admin.execute("CREATE EXTENSION IF NOT EXISTS postgis WITH SCHEMA public")
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema_id)))
        try:
            schema_dsn = make_conninfo(dsn, options=f"-csearch_path={schema_id},public")
            with PostgresIncidentStore(schema_dsn).connect() as conn:
                for migration in sorted(MIGRATIONS.glob("*.sql")):
                    conn.execute(migration.read_text(encoding="utf8"))
            yield schema_dsn
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema_id)))


async def test_postgis_seed_and_recovery_api(postgis):
    seed_postgis(postgis)
    seed_postgis(postgis)
    registry = PostGISRegistry(postgis)
    start = await registry.nearby(10.3673, 77.9803, 3)
    assert len({item.resource_id for item in start}) == len(start)
    assert "dindigul-diesel" in {item.resource_id for item in start}
    assert "madurai-ev" not in {item.resource_id for item in start}

    class RecordingGateway:
        def __init__(self):
            self.bookings = []

        async def book(self, booking_id, resource_id, plan):
            self.bookings.append(resource_id)

        async def cancel(self, booking_id, resource_id):
            return True

    gateway = RecordingGateway()
    incident_store = PostgresIncidentStore(postgis)
    locks = PostgresResourceLockManager(postgis)
    app = create_app(
        incidents=incident_store, registry=registry, locks=locks, gateway=gateway,
        clock=lambda: NOW, checkpointer=InMemorySaver(), dispatcher_token="dispatcher",
    )
    scenario = TelemetrySimulator.diesel_dry_van_dindigul(NOW)
    tick = scenario.ticks[1].model_copy(update={"timestamp": NOW})
    headers = {"Authorization": "Bearer dispatcher"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        assert (await http.put(
            f"/profiles/{scenario.profile.vehicle_id}", json=scenario.profile.model_dump(mode="json"),
        )).status_code == 200
        conflicting = scenario.profile.model_copy(update={"vehicle_id": "conflicting-vehicle"})
        assert (await http.put(
            f"/profiles/{conflicting.vehicle_id}", json=conflicting.model_dump(mode="json"),
        )).status_code == 409
        assert incident_store.get_profile(scenario.profile.vehicle_id) == scenario.profile
        assert (await http.post("/telemetry", json=tick.model_dump(mode="json", exclude_unset=True))).status_code == 200
        incident, = incident_store.list_open_incidents()
        assert incident.status.value == "PLANNING"
        info = await http.get(f"/incidents/{incident.incident_id}/plans", headers=headers)
        plan = info.json()["planning"]["recommendation"]
        assert plan["assigned_resource_ids"] == ["dindigul-diesel"]
        response = await http.post(
            f"/incidents/{incident.incident_id}/approve-plan", headers=headers, json={"plan_id": plan["plan_id"]},
        )
        assert response.status_code == 200, response.text
        assert incident_store.get_incident(incident.incident_id).status.value == "EXECUTING"
        assert gateway.bookings == ["dindigul-diesel"]
        assert len(await locks.active(NOW)) == 1


async def test_phase3_postgis_polyline_buffer_and_inventory_refresh(postgis):
    from haulowl.phase3.corridor import PostGISCorridor
    from haulowl.phase3.models import TripRoute
    from haulowl.phase3.seed import corridor_pois

    registry = PostGISCorridor(postgis)
    pois = corridor_pois(NOW)
    origin = {"latitude": 10.3673, "longitude": 77.9803}
    route = TripRoute(route_id="corridor", polyline=[origin, origin | {"latitude": 9.9}])
    remote = pois[0].model_copy(update={
        "poi_id": "off-corridor",
        "location": pois[0].location.model_copy(update={"longitude": 78.1}),
    })
    registry.load([*pois, remote])
    registry.load(pois)
    scoped = await registry.along(route, 4)
    assert {poi.poi_id for poi in scoped} == {poi.poi_id for poi in pois}
    registry.load([pois[0].model_copy(update={"available": False})], replace=True)
    refreshed = {poi.poi_id: poi for poi in await registry.along(route, 4)}
    assert not refreshed["bunk-1"].available

    from haulowl.phase3.api import create_app as create_driver_app

    profile = TelemetrySimulator.diesel_dry_van_dindigul(NOW).profile
    headers = {"Authorization": "Bearer driver"}
    app = create_driver_app(
        incidents=PostgresIncidentStore(postgis), checkpointer=InMemorySaver(),
        clock=lambda: NOW, driver_tokens={profile.vehicle_id: "driver"},
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        assert (await http.put(f"/profiles/{profile.vehicle_id}", json=profile.model_dump(mode="json"))).is_success
        driver = f"/driver/{profile.vehicle_id}"
        assert (await http.put(
            f"{driver}/route", json=route.model_dump(mode="json"), headers=headers,
        )).is_success
        assert (await http.post("/telemetry", json={
            "vehicle_id": profile.vehicle_id, "location": origin, "timestamp": NOW.isoformat(),
            "estimated_range_km": 200, "fuel_level_liters": 80,
        })).is_success
        plan = await http.post(f"{driver}/stops/text", headers=headers, json={
            "text": "Diesel and lunch", "language": "en",
        })
        assert plan.is_success, plan.text
        assert [candidate["station"]["poi_id"] for candidate in plan.json()["candidates"]] == ["bunk-2"]
        assert plan.json()["plan"]["kind"] == "combined"


async def test_phase4_postgis_safety_polygons_and_monotonic_feed_updates(postgis):
    from haulowl.phase4.models import SafetyHazard
    from haulowl.phase4.safety import PostGISSafetyFeed
    from haulowl.schemas.events import GeoLocation

    feed = PostGISSafetyFeed(postgis)
    line = [GeoLocation(latitude=10.3, longitude=78), GeoLocation(latitude=10.1, longitude=78)]
    polygon = [
        GeoLocation(latitude=10.20, longitude=77.99),
        GeoLocation(latitude=10.20, longitude=78.01),
        GeoLocation(latitude=10.19, longitude=78.01),
        GeoLocation(latitude=10.19, longitude=77.99),
    ]
    record = SafetyHazard(
        hazard_id="blackspot", kind="blackspot", observed_at=NOW - timedelta(hours=1),
        expires_at=NOW + timedelta(days=1), polygon=polygon,
    )
    await feed.ingest([record, record.model_copy(update={
        "hazard_id": "distant", "polygon": None, "point": GeoLocation(latitude=10, longitude=79),
    })])
    await feed.ingest([record.model_copy(update={"observed_at": NOW - timedelta(hours=2), "severity": 1})])
    assert await feed.query(NOW, line, [], 0.4) == [record]
    assert await feed.query(NOW + timedelta(days=1), line, [], 0.4) == []


async def test_postgres_concurrent_reservations_from_independent_adapters(postgis):
    first = PostgresResourceLockManager(postgis)
    second = PostgresResourceLockManager(postgis)
    window = dict(
        provider_resource_id="tow", window_start=NOW,
        window_end=NOW + timedelta(minutes=60), ttl_seconds=3600, now=NOW,
    )
    results = await asyncio.gather(
        first.acquire(incident_id="alpha", **window), second.acquire(incident_id="beta", **window),
        return_exceptions=True,
    )
    winner, = [item for item in results if not isinstance(item, Exception)]
    assert sum(isinstance(item, ResourceLockConflictError) for item in results) == 1
    assert not await second.release(winner.lock_id, "different-owner")
    assert await first.release(winner.lock_id, winner.owner_token)
    assert len(await second.active(NOW)) == 0
