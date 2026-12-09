"""Loop A acceptance through FastAPI, MQTT payloads, and the real in-process bus."""

import asyncio
import base64
import json
from datetime import datetime, timedelta, timezone

import pytest
from httpx import ASGITransport, AsyncClient

from haulowl.infra.event_bus import InMemoryEventBus
from haulowl.infra.incident_store import SQLiteIncidentStore
from haulowl.phase1.api import create_app
from haulowl.phase1.bev_reachability_scorer import ConfiguredCorridorLookup, CorridorCharger
from haulowl.phase1.config import MonitoringPolicy
from haulowl.phase1.driver_intent import ReportText
from haulowl.phase1.ingestion import AUDIO_TOPIC, TEXT_TOPIC, Ingestion
from haulowl.phase1.temperature_store import MemoryTemperatureStore
from haulowl.schemas.events import RiskUpdated, TelemetryTick
from haulowl.schemas.incident import IncidentDomain, UrgencyTier
from haulowl.schemas.profile import BodyType, Powertrain
from haulowl.simulators.telemetry_simulator import TelemetrySimulator

T0 = datetime(2026, 12, 9, 9, tzinfo=timezone.utc)
DRY = TelemetrySimulator.diesel_dry_van_dindigul(T0)
BEV = TelemetrySimulator.bev_range_drop(T0)
REEFER = TelemetrySimulator.reefer_cooling_loss_with_tamper(T0)


class TamilFixture:
    async def transcribe(self, audio, language):
        assert audio == b"fixture-audio"
        assert language == "ta"
        return ReportText(text="வண்டி ஸ்டார்ட் ஆகல", language=language)


class Harness:
    now = T0

    def clock(self):
        return self.now

    async def register(self, profile):
        result = await self.client.put(f"/profiles/{profile.vehicle_id}", json=profile.model_dump(mode="json"))
        assert result.status_code == 200, result.text

    async def tick(self, tick, *, advance=True):
        if advance:
            self.now = max(self.now, tick.timestamp)
        result = await self.client.post("/telemetry", json=tick.model_dump(mode="json", exclude_unset=True))
        assert result.status_code == 200, result.text
        return result.json()["disposition"]

    def risks(self, domain=None):
        return [
            event.assessment for event in self.bus.published_events if isinstance(event, RiskUpdated)
            and (domain is None or event.assessment.incident_domain == domain)
        ]


@pytest.fixture
async def flow():
    harness = Harness()
    harness.bus = InMemoryEventBus()
    harness.store = SQLiteIncidentStore()
    harness.chargers = ConfiguredCorridorLookup({BEV.profile.vehicle_id: [
        CorridorCharger(charger_id="wrong-plug", connectors={"CHADEMO"}, route_distance_km=2),
        CorridorCharger(charger_id="low-clearance", connectors={"CCS2"}, route_distance_km=3, max_height_m=3),
        CorridorCharger(charger_id="right-plug", connectors={"CCS2"}, route_distance_km=26),
    ]})
    harness.temperatures = MemoryTemperatureStore()
    app = create_app(
        bus=harness.bus, incidents=harness.store, clock=harness.clock, chargers=harness.chargers,
        recognizer=TamilFixture(), temperatures=harness.temperatures,
        profile_policies={"tanker-trip": MonitoringPolicy(
            body_fault_domains={"TANK_PRESSURE_ALARM": IncidentDomain.ROUTE_SAFETY_DELAY},
        )},
    )
    harness.monitoring = app.state.monitoring
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        harness.client = client
        yield harness
    harness.store.close()


async def test_dindigul_dry_van_sla_and_tamil_audio(flow):
    profile = DRY.profile.model_copy(update={"delivery_deadline": T0 + timedelta(minutes=30)})
    await flow.register(profile)
    await flow.tick(DRY.ticks[0])
    await flow.tick(DRY.ticks[1].model_copy(update={"remaining_transit_minutes": 20}))
    flow.now = T0 + timedelta(minutes=4)
    params = {
        "vehicle_id": profile.vehicle_id, "report_id": "ta-1", "language": "ta",
        "timestamp": flow.now.isoformat(),
    }
    response = await flow.client.post("/driver/audio", params=params, content=b"fixture-audio")
    assert response.status_code == 200, response.text
    replay = await flow.client.post("/driver/audio", params=params, content=b"fixture-audio")
    assert replay.json() == {"dispositions": ["duplicate_report"]}
    case, = flow.store.list_open_incidents()
    assert case.incident_domain == IncidentDomain.MECHANICAL_BREAKDOWN
    assert case.fault_codes == ["P0335"]
    assert case.driver_reports == ["The truck won't start"]
    first, second = flow.risks()
    assert first.incident_id == second.incident_id == case.incident_id
    assert second.urgency_tier == UrgencyTier.URGENT
    assert second.deadline_slack_min == 6
    assert second.evidence["gps_source"] == "recent"
    assert not flow.bus.dead_letters


async def test_bev_escalates_on_route_distance_and_reserve(flow):
    await flow.register(BEV.profile)
    for tick in BEV.ticks:
        await flow.tick(tick)
    assessment, = flow.risks(IncidentDomain.ENERGY_RANGE_RISK)
    assert assessment.urgency_tier == UrgencyTier.URGENT
    assert assessment.reserve_margin_km < 0
    assert assessment.evidence["charger_id"] == "right-plug"
    assert assessment.evidence["battery_soc_pct"] == 14
    assert assessment.evidence["estimated_range_km"] == 38
    assert assessment.evidence["latitude"] == BEV.ticks[1].location.latitude


async def test_reefer_temp_series_upgrades_priority(flow):
    await flow.register(REEFER.profile)
    for minutes, temp in [(0, -19), (5, -18), (10, -17)]:
        await flow.tick(REEFER.ticks[0].model_copy(update={
            "timestamp": T0 + timedelta(minutes=minutes), "cargo_temp_c": temp,
        }))
    first, second, third = flow.risks(IncidentDomain.CARGO_THERMAL_FAULT)
    assert [first.urgency_tier, second.urgency_tier, third.urgency_tier] == [
        UrgencyTier.MEDIUM, UrgencyTier.HIGH, UrgencyTier.URGENT,
    ]
    assert second.time_to_breach_min == pytest.approx(15)
    assert third.time_to_breach_min == pytest.approx(10)
    assert third.evidence["thermal_slope_c_per_min"] == pytest.approx(0.2)
    assert third.evidence["thermal_sample_count"] == 3


async def test_thermal_trend_opens_case_without_fault_code(flow):
    await flow.register(REEFER.profile)
    first = REEFER.ticks[0].model_copy(update={"reefer_fault_codes": []})
    await flow.tick(first)
    assert not flow.risks()
    await flow.tick(first.model_copy(update={
        "timestamp": T0 + timedelta(minutes=5), "cargo_temp_c": -18.0,
    }))
    assessment, = flow.risks()
    assert assessment.incident_domain == IncidentDomain.CARGO_THERMAL_FAULT
    assert assessment.time_to_breach_min == pytest.approx(15)


async def test_route_margin_opens_bev_case_without_prior_range_sample(flow):
    await flow.register(BEV.profile)
    await flow.tick(BEV.ticks[0].model_copy(update={"estimated_range_km": 50.0}))
    assessment, = flow.risks()
    assert assessment.incident_domain == IncidentDomain.ENERGY_RANGE_RISK
    assert assessment.reserve_margin_km == -6
    assert assessment.urgency_tier == UrgencyTier.URGENT


async def test_tanker_gateway_fault_uses_configured_profile_domain(flow):
    profile = DRY.profile.model_copy(update={
        "profile_id": "tanker-trip", "body_type": BodyType.TANKER, "powertrain": Powertrain.CNG,
    })
    await flow.register(profile)
    tick = DRY.ticks[0].model_copy(update={
        "body_fault_codes": ["TANK_PRESSURE_ALARM"], "roadside_hazard": True,
    })
    await flow.tick(tick)
    assessment, = flow.risks()
    assert assessment.incident_domain == IncidentDomain.ROUTE_SAFETY_DELAY
    assert assessment.evidence["fault_codes"] == ["TANK_PRESSURE_ALARM"]
    assert assessment.urgency_tier == UrgencyTier.HIGH


async def test_concurrent_fleet_and_independent_dossiers(flow):
    await flow.register(REEFER.profile)
    await flow.register(DRY.profile)
    reefer = REEFER.ticks[0].model_copy(update={
        "engine_dtc_codes": ["P0335"], "cargo_temp_c": None, "reefer_fault_codes": [],
    })
    payload = {
        "vehicle_id": REEFER.profile.vehicle_id, "timestamp": T0.isoformat(),
        "report_id": "seal-1", "text": "Seal broken",
    }
    ingest = Ingestion(flow.bus, flow.clock)
    responses = await asyncio.gather(
        flow.tick(reefer), flow.tick(reefer), flow.tick(DRY.ticks[1]),
        ingest.mqtt_message(TEXT_TOPIC, json.dumps(payload)),
    )
    assert responses[:2].count("duplicate_or_out_of_order") == 1
    assert responses[-1] == ["processed"]
    open_cases = flow.store.list_open_incidents()
    assert len({item.incident_id for item in open_cases}) == 3
    reefer_cases = flow.store.list_open_incidents(REEFER.profile.vehicle_id)
    assert {case.incident_domain for case in reefer_cases} == {
        IncidentDomain.MECHANICAL_BREAKDOWN, IncidentDomain.SECURITY_TAMPER,
    }
    assert {assessment.incident_id for assessment in flow.risks()} == {case.incident_id for case in open_cases}
    assert flow.risks(IncidentDomain.SECURITY_TAMPER)[0].reason_codes[0] == "SENSITIVE_CARGO_SECURITY"


async def test_blackout_stale_cached_gps_and_no_gps(flow):
    await flow.register(DRY.profile)
    await flow.register(REEFER.profile)
    await flow.tick(DRY.ticks[0])
    flow.now = T0 + timedelta(minutes=12)
    for profile in (DRY.profile, REEFER.profile):
        result = await flow.client.post("/driver/text", json={
            "vehicle_id": profile.vehicle_id, "timestamp": flow.now.isoformat(),
            "report_id": "blackout", "text": "The engine won't restart in a live lane",
        })
        assert result.status_code == 200, result.text
    first, second = flow.risks()
    assert first.evidence["gps_source"] == "last_known"
    assert first.evidence["latitude"] == DRY.ticks[0].location.latitude
    assert second.evidence["gps_source"] == "missing"
    assert second.evidence["latitude"] is None
    assert all(risk.urgency_tier == UrgencyTier.URGENT for risk in (first, second))
    assert not first.evidence["diagnostics_available"]
    assert "DEGRADED_TELEMETRY" in second.reason_codes


async def test_rejects_invalid_future_unknown_and_ignores_late_telemetry(flow):
    await flow.register(DRY.profile)
    payload = DRY.ticks[1].model_dump(mode="json")
    payload["estimated_range_km"] = "Infinity"
    assert (await flow.client.post("/telemetry", json=payload)).status_code == 422
    assert not flow.store.list_open_incidents()
    assert (await flow.client.post("/telemetry", json=DRY.ticks[1].model_dump(mode="json"))).status_code == 422
    assert (await flow.client.post("/telemetry", json=BEV.ticks[0].model_dump(mode="json"))).status_code == 422
    await flow.tick(DRY.ticks[1])
    assert await flow.tick(DRY.ticks[0], advance=False) == "duplicate_or_out_of_order"
    flow.now += timedelta(minutes=10)
    assert await flow.tick(DRY.ticks[1], advance=False) == "stale"
    case, = flow.store.list_open_incidents()
    assert case.latitude == DRY.ticks[1].location.latitude
    assert len(flow.risks()) == 1


async def test_profile_id_cannot_be_reassigned_to_another_vehicle(flow):
    await flow.register(DRY.profile)
    altered = DRY.profile.model_copy(update={"vehicle_id": BEV.profile.vehicle_id})
    response = await flow.client.put(
        f"/profiles/{altered.vehicle_id}", json=altered.model_dump(mode="json"),
    )
    assert response.status_code == 409
    assert flow.store.get_profile(DRY.profile.vehicle_id) == DRY.profile
    assert flow.store.get_profile(altered.vehicle_id) is None


async def test_zero_speed_requires_sustained_recent_motion(flow):
    await flow.register(DRY.profile)
    stopped = DRY.ticks[0].location.model_copy(update={"speed_kmh": 0})
    for seconds in (0, 60):
        await flow.tick(DRY.ticks[0].model_copy(update={
            "location": stopped, "timestamp": T0 + timedelta(seconds=seconds),
        }))
    assert not flow.risks()
    await flow.tick(DRY.ticks[0].model_copy(update={"timestamp": T0 + timedelta(seconds=90)}))
    for seconds in (120, 180, 240):
        await flow.tick(DRY.ticks[0].model_copy(update={
            "location": stopped, "timestamp": T0 + timedelta(seconds=seconds),
        }))
    assessment, = flow.risks()
    assert assessment.evidence["signal"] == "UNEXPECTED_STOP"


async def test_history_outage_still_assesses_current_breach(flow, monkeypatch):
    await flow.register(REEFER.profile)

    async def fail(*args):
        raise TimeoutError("fixture failure")

    monkeypatch.setattr(flow.temperatures, "recent", fail)
    await flow.tick(REEFER.ticks[0].model_copy(update={"cargo_temp_c": -14.0}))
    assessment, = flow.risks()
    assert assessment.urgency_tier == UrgencyTier.URGENT
    assert assessment.time_to_breach_min == 0
    assert not flow.bus.dead_letters


async def test_energy_lookup_failure_and_stale_range_do_not_claim_safe_reach(flow, monkeypatch):
    await flow.register(BEV.profile)

    async def fail(*args):
        raise ConnectionError("fixture failure")

    await flow.tick(BEV.ticks[0])
    monkeypatch.setattr(flow.chargers, "candidates", fail)
    await flow.tick(BEV.ticks[1])
    urgency = flow.risks(IncidentDomain.ENERGY_RANGE_RISK)[-1]
    assert urgency.urgency_tier == UrgencyTier.URGENT
    assert urgency.reason_codes == ["VEHICLE_BELOW_RESERVE"]
    later = BEV.ticks[1].timestamp + timedelta(minutes=6)
    await flow.tick(TelemetryTick(vehicle_id=BEV.profile.vehicle_id, timestamp=later))
    uncertainty = flow.risks(IncidentDomain.ENERGY_RANGE_RISK)[-1]
    assert uncertainty.evidence["estimated_range_km"] is None
    assert uncertainty.reason_codes[0] == "REACHABILITY_INPUT_UNAVAILABLE"


async def test_open_case_refresh_recomputes_delivery_deadline_during_silence(flow):
    profile = DRY.profile.model_copy(update={"delivery_deadline": T0 + timedelta(minutes=28)})
    await flow.register(profile)
    ingest = Ingestion(flow.bus, flow.clock, recognizer=TamilFixture())
    result = await ingest.mqtt_message(AUDIO_TOPIC, json.dumps({
        "audio_base64": base64.b64encode(b"fixture-audio").decode(),
        "report_id": "voice", "vehicle_id": profile.vehicle_id, "timestamp": T0.isoformat(),
    }))
    assert result == ["processed"]
    flow.now += timedelta(minutes=15)
    await flow.monitoring.refresh_open_cases()
    first, second = flow.risks()
    assert first.urgency_tier == UrgencyTier.HIGH
    assert second.urgency_tier == UrgencyTier.URGENT
    assert second.deadline_slack_min == 13
    assert first.incident_id == second.incident_id


async def test_bus_subscriber_failure_is_visible_and_can_retry(flow):
    await flow.register(DRY.profile)
    attempts = []

    async def subscriber(event):
        attempts.append(event.incident_id)
        if len(attempts) == 1:
            raise RuntimeError("fixture subscriber unavailable")

    flow.bus.subscribe("RiskUpdated", subscriber)
    with pytest.raises(RuntimeError, match="fixture subscriber unavailable"):
        await flow.tick(DRY.ticks[1])
    assert {record.event.event_type for record in flow.bus.dead_letters} == {
        "TelemetryTick", "IncidentOpened", "RiskUpdated",
    }
    assert await flow.tick(DRY.ticks[1]) == "processed"
    assert len(set(attempts)) == 1
    assert len(flow.store.list_open_incidents()) == 1
