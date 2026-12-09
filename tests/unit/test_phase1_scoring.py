import sqlite3
from datetime import datetime, timedelta, timezone
from io import BytesIO
from wave import open as wave_open

import pytest

from haulowl.phase1.bev_reachability_scorer import reserve_margin
from haulowl.phase1.cargo_ttb_scorer import thermal_projection
from haulowl.phase1.config import MonitoringPolicy
from haulowl.phase1.driver_intent import ReportText, normalize_report
from haulowl.phase1.monitor import InputError
from haulowl.phase1.sla_breakdown_scorer import score_breakdown
from haulowl.infra.incident_store import SQLiteIncidentStore
from haulowl.policy.profile_policy import ProfilePolicy
from haulowl.schemas.incident import IncidentDomain
from haulowl.schemas.profile import BodyType, CargoSpec, Powertrain, SafetyReserveConfig
from haulowl.simulators.telemetry_simulator import TelemetrySimulator

NOW = datetime(2026, 12, 9, tzinfo=timezone.utc)


def test_optional_whisper_decoder_reads_wav_without_model_download():
    decoder = pytest.importorskip("faster_whisper.audio")
    stream = BytesIO()
    with wave_open(stream, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\x00\x00" * 1600)
    stream.seek(0)
    assert decoder.decode_audio(stream, sampling_rate=16000).shape == (1600,)


@pytest.mark.parametrize("body", list(BodyType))
@pytest.mark.parametrize("powertrain", list(Powertrain))
def test_profile_capabilities_across_documented_combinations(body, powertrain):
    template = TelemetrySimulator.bev_range_drop(NOW).profile
    payload = template.model_dump()
    payload.update(body_type=body, powertrain=powertrain)
    if body == BodyType.REEFER:
        payload["cargo"]["max_temp_c"] = -15
    profile = type(template).model_validate(payload)
    resolved = ProfilePolicy.resolve(profile)
    assert ("bev_reachability" in resolved.active_risk_evaluators) == (powertrain == Powertrain.BEV)
    assert resolved.requires_cargo_ttb_check == (body == BodyType.REEFER)
    assert "sla_breakdown" in resolved.active_risk_evaluators


@pytest.mark.parametrize(("history", "slope", "ttb"), [
    ([], None, None),
    ([-18], None, None),
    ([-15], None, 0),
    ([-20, -23], -0.6, 5 / 3),
    ([-19, -19], 0, None),
])
def test_thermal_projection_edges(history, slope, ttb):
    samples = [(NOW + timedelta(minutes=index * 5), value) for index, value in enumerate(history)]
    actual_slope, actual_ttb = thermal_projection(
        samples, CargoSpec(payload_weight_kg=4000, min_temp_c=-24, max_temp_c=-15)
    )
    assert actual_slope == (None if slope is None else pytest.approx(slope))
    assert actual_ttb == (None if ttb is None else pytest.approx(ttb))


def test_reserve_exact_equality_and_soc_equivalent():
    assert reserve_margin(45, None, 20, SafetyReserveConfig(min_range_reserve_km=25)) == 0
    assert reserve_margin(100, 50, 70, SafetyReserveConfig(
        min_range_reserve_km=10, min_soc_reserve_pct=20,
    )) == -10


def test_sla_uses_transit_eta_and_hazard():
    deadline = NOW + timedelta(minutes=80)
    tier, reasons, slack = score_breakdown(deadline, NOW, {
        "immobilized": True, "roadside_hazard": True, "remaining_transit_minutes": 10,
    }, MonitoringPolicy())
    assert tier == "URGENT" and slack == 70 and "ROADSIDE_HAZARD" in reasons


def test_intent_keeps_separate_domains_and_requests_explicit_classification_for_unknown():
    kwargs = dict(report_id="r1", vehicle_id="truck", timestamp=NOW)
    reports = normalize_report(ReportText(text="Cooling stopped and the engine won’t restart."), **kwargs)
    assert {report.reported_domain for report in reports} == {
        IncidentDomain.CARGO_THERMAL_FAULT, IncidentDomain.MECHANICAL_BREAKDOWN,
    }
    assert len({report.report_id for report in reports}) == 2
    with pytest.raises(InputError):
        normalize_report(ReportText(text="Something happened"), **kwargs)


def test_policy_order_and_window_are_validated():
    with pytest.raises(ValueError):
        MonitoringPolicy(thermal_window_minutes=5)
    with pytest.raises(ValueError):
        MonitoringPolicy(urgent_score=60)


def test_legacy_sqlite_incident_location_migration(tmp_path):
    path = tmp_path / "phase0.db"
    connection = sqlite3.connect(path)
    with connection:
        connection.execute("""
            CREATE TABLE incidents (
                incident_id TEXT PRIMARY KEY, vehicle_id TEXT NOT NULL, incident_domain TEXT NOT NULL,
                status TEXT NOT NULL, summary TEXT NOT NULL, latitude REAL NOT NULL, longitude REAL NOT NULL,
                driver_reports_json TEXT NOT NULL, fault_codes_json TEXT NOT NULL,
                latest_payload_json TEXT NOT NULL, opened_at TEXT NOT NULL, updated_at TEXT NOT NULL, closed_at TEXT
            )
        """)
        connection.execute(
            "INSERT INTO incidents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("existing", "vehicle", "MECHANICAL_BREAKDOWN", "OPEN", "Engine fault", 10, 77,
             "[]", "[]", "{}", NOW.isoformat(), NOW.isoformat(), None),
        )
    connection.close()
    store = SQLiteIncidentStore(path)
    try:
        assert store.get_incident("existing").latitude == 10
        updated, opened = store.open_or_correlate_incident(
            vehicle_id="vehicle", incident_domain=IncidentDomain.MECHANICAL_BREAKDOWN,
            summary="Late frame", latitude=11, longitude=78, timestamp=NOW - timedelta(minutes=1),
        )
        assert not opened and updated.latitude == 10 and updated.summary == "Engine fault"
        unknown, opened = store.open_or_correlate_incident(
            vehicle_id="vehicle", incident_domain=IncidentDomain.SECURITY_TAMPER,
            summary="Door alarm", latitude=None, longitude=None, timestamp=NOW,
        )
        assert opened and unknown.latitude is None
    finally:
        store.close()
