"""Opt-in tests for PostgreSQL, TimescaleDB, and broker-backed ingestion."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import pytest

from haulowl.infra.event_bus import InMemoryEventBus
from haulowl.infra.incident_store import SQLiteIncidentStore
from haulowl.infra.postgres_incident_store import PostgresIncidentStore
from haulowl.phase1.api import create_app
from haulowl.phase1.ingestion import Ingestion, TELEMETRY_TOPIC, consume_mqtt
from haulowl.phase1.temperature_store import TimescaleTemperatureStore
from haulowl.schemas.events import RiskUpdated, TelemetryTick
from haulowl.schemas.incident import IncidentDomain
from haulowl.simulators.telemetry_simulator import TelemetrySimulator

ROOT = Path(__file__).resolve().parents[2]
MIGRATIONS = ROOT / "src/haulowl/infra/migrations"
NOW = datetime(2026, 12, 9, 9, tzinfo=timezone.utc)


@pytest.fixture
def pg_schema():
    dsn = os.getenv("HAULOWL_TEST_POSTGRES_DSN")
    if not dsn:
        pytest.skip("HAULOWL_TEST_POSTGRES_DSN is unset")
    yield from isolated_schema(dsn)


def isolated_schema(dsn):
    from psycopg import connect, sql
    from psycopg.conninfo import make_conninfo

    schema = "phase1_test_" + uuid4().hex
    with connect(dsn, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            yield make_conninfo(dsn, options=f"-csearch_path={schema},public")
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


async def test_postgres_concurrent_upsert_and_http_event_chain(pg_schema):
    from httpx import ASGITransport, AsyncClient

    store = PostgresIncidentStore(pg_schema)
    with store.connect() as connection:
        # Incident/profile tables require no spatial functions. PostGIS is initialized by Compose.
        ddl = (MIGRATIONS / "001_initial_phase0.sql").read_text().replace("CREATE EXTENSION IF NOT EXISTS postgis;", "")
        connection.execute(ddl)
        connection.execute((MIGRATIONS / "002_phase1_incidents.sql").read_text())

    scenario = TelemetrySimulator.diesel_dry_van_dindigul(NOW)
    bus = InMemoryEventBus()
    app = create_app(incidents=store, bus=bus, clock=lambda: scenario.ticks[1].timestamp)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        vehicle = scenario.profile.vehicle_id
        profile_response = await client.put(f"/profiles/{vehicle}", json=scenario.profile.model_dump(mode="json"))
        assert profile_response.status_code == 200, profile_response.text
        first = await client.post("/telemetry", json=scenario.ticks[1].model_dump(mode="json", exclude_unset=True))
        assert first.status_code == 200, first.text

    def upsert(index):
        return store.open_or_correlate_incident(
            vehicle_id=vehicle, incident_domain=IncidentDomain.SECURITY_TAMPER, summary="Concurrent report",
            latitude=None, longitude=None, timestamp=NOW, fault_codes=[f"CODE-{index}"],
            driver_report=f"Report {index}", payload_patch={f"marker_{index}": True},
        )

    results = await asyncio.gather(*(asyncio.to_thread(upsert, index) for index in range(12)))
    assert sum(opened for _, opened in results) == 1
    assert len({case.incident_id for case, _ in results}) == 1
    tamper = store.get_incident(results[0][0].incident_id)
    assert len(tamper.fault_codes) == len(tamper.driver_reports) == len(tamper.latest_payload) == 12
    assert len(store.list_open_incidents(vehicle)) == 2
    assert len([event for event in bus.published_events if isinstance(event, RiskUpdated)]) == 1
    store.close_incident(tamper.incident_id)
    replacement, opened = upsert(0)
    assert opened and replacement.incident_id != tamper.incident_id


@pytest.mark.parametrize("hypertable", [False, True], ids=["postgres", "timescaledb"])
async def test_temperature_query_cuts_by_vehicle_profile_and_time(hypertable, request):
    if hypertable:
        dsn = os.getenv("HAULOWL_TEST_TIMESCALE_DSN")
        if not dsn:
            pytest.skip("HAULOWL_TEST_TIMESCALE_DSN is unset")
        schema = isolated_schema(dsn)
        test_dsn = next(schema)
        request.addfinalizer(schema.close)
    else:
        test_dsn = request.getfixturevalue("pg_schema")
    with PostgresIncidentStore(test_dsn).connect() as conn:
        ddl = (ROOT / "infra/timescale/001_phase1_telemetry.sql").read_text()
        if not hypertable:
            ddl = ddl[ddl.index("CREATE TABLE"):ddl.index("SELECT create_hypertable")]
        conn.execute(ddl)
    store = TimescaleTemperatureStore(test_dsn)
    await store.append("vehicle", "trip", NOW, -19)
    await store.append("vehicle", "trip", NOW, -50)
    await store.append("vehicle", "other-trip", NOW, -50)
    await store.append("other-vehicle", "trip", NOW, -50)
    await store.append("vehicle", "trip", NOW + timedelta(minutes=20), -17)
    await store.append("vehicle", "trip", NOW - timedelta(hours=1), -30)
    rows = await store.recent("vehicle", "trip", NOW - timedelta(minutes=30), NOW + timedelta(minutes=30))
    assert rows == [(NOW, -19), (NOW + timedelta(minutes=20), -17)]


async def test_mqtt_broker_ingest_publishes_risk():
    host = os.getenv("HAULOWL_TEST_MQTT_HOST")
    if not host:
        pytest.skip("HAULOWL_TEST_MQTT_HOST is unset")
    import aiomqtt

    port = int(os.getenv("HAULOWL_TEST_MQTT_PORT", "1883"))
    scenario = TelemetrySimulator.diesel_dry_van_dindigul(NOW)
    profile = scenario.profile.model_copy(update={"vehicle_id": f"test-{uuid4().hex}"})
    store = SQLiteIncidentStore()
    store.save_profile(profile)
    bus = InMemoryEventBus()
    now = scenario.ticks[1].timestamp
    create_app(incidents=store, bus=bus, clock=lambda: now)
    consumer = asyncio.create_task(consume_mqtt(Ingestion(bus, lambda: now), host, port, 0.1))
    tick = TelemetryTick.model_validate(scenario.ticks[1].model_dump() | {"vehicle_id": profile.vehicle_id})
    try:
        async with aiomqtt.Client(host, port) as publisher:
            async with asyncio.timeout(5):
                while not any(isinstance(event, RiskUpdated) for event in bus.published_events):
                    await publisher.publish(TELEMETRY_TOPIC, tick.model_dump_json(), qos=1)
                    await asyncio.sleep(0.1)
        assert len(store.list_open_incidents(profile.vehicle_id)) == 1
    finally:
        consumer.cancel()
        await asyncio.gather(consumer, return_exceptions=True)
        store.close()
