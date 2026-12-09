import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from haulowl.phase2.booking import WebhookBookingGateway
from haulowl.phase2.discovery import CorridorRouting, MemoryRegistry, ResourceDiscoveryAgent, loaded_dimensions, within_hours
from haulowl.phase2.models import RouteLimits
from haulowl.phase2.seed import corridor_providers
from haulowl.schemas.incident import IncidentDomain, IncidentRecord, RiskAssessment
from haulowl.simulators.telemetry_simulator import TelemetrySimulator

NOW = datetime(2026, 12, 9, 9, tzinfo=timezone.utc)


def test_recurring_provider_hours_cover_entire_service_including_midnight():
    mechanic = corridor_providers()[0].model_copy(update={
        "operating_start_utc": NOW.replace(hour=22).time(),
        "operating_end_utc": NOW.replace(hour=4).time(),
    })
    opening = NOW.replace(hour=23)
    assert within_hours(mechanic, opening, opening + timedelta(hours=4))
    assert within_hours(mechanic, opening + timedelta(hours=2), opening + timedelta(hours=5))
    assert not within_hours(mechanic, opening, opening + timedelta(hours=6))
    assert not within_hours(mechanic, opening - timedelta(hours=5), opening)


async def test_loaded_tow_route_has_independent_height_and_weight_constraints():
    profile = TelemetrySimulator.bev_range_drop(NOW).profile
    record = IncidentRecord(
        incident_id="i", vehicle_id=profile.vehicle_id, incident_domain=IncidentDomain.ENERGY_RANGE_RISK,
        summary="Range fault", latitude=10.3673, longitude=77.9803, opened_at=NOW, updated_at=NOW,
    )
    risk = RiskAssessment(
        incident_id="i", vehicle_id=profile.vehicle_id, incident_domain=record.incident_domain,
        urgency_tier="URGENT", risk_score=95, assessed_at=NOW, reason_codes=["STRANDING_RISK"],
    )
    tow = next(item for item in corridor_providers() if item.resource_id == "dindigul-flatbed")
    low_bridge = tow.model_copy(update={
        "road_access": RouteLimits(max_height_m=4.0, max_width_m=3.5, max_length_m=24, max_gvw_kg=65000),
    })
    low_weight = tow.model_copy(update={
        "road_access": RouteLimits(max_height_m=5.4, max_width_m=3.5, max_length_m=24, max_gvw_kg=28000),
    })
    for rejected in (low_bridge, low_weight):
        catalog = await ResourceDiscoveryAgent(MemoryRegistry([rejected]), CorridorRouting()).discover(
            record, profile, risk, NOW,
        )
        assert catalog.rejected[tow.resource_id] == ["TRUCK_ROUTE_RESTRICTIONS"]
    allowed = await ResourceDiscoveryAgent(MemoryRegistry([tow]), CorridorRouting()).discover(record, profile, risk, NOW)
    assert allowed.providers[0].eta_minutes > 0


async def test_booking_webhook_sends_idempotency_and_requires_confirmed_cancellation(monkeypatch):
    requests = []
    cancellation_confirmed = False

    def gateway(request):
        requests.append(request)
        return httpx.Response(
            200 if request.url.path.endswith("cancel") else 202,
            json={"state": "CANCELLED" if cancellation_confirmed else "PENDING"},
        )

    client_type = httpx.AsyncClient

    def client(**kwargs):
        return client_type(transport=httpx.MockTransport(gateway), **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", client)
    adapter = WebhookBookingGateway("https://example.invalid/recovery", "fixed-test-token")
    await adapter.book("booking-1", "tow-1", {"workflow_type": "TOW_ONLY"})
    assert not await adapter.cancel("booking-1", "tow-1")
    cancellation_confirmed = True
    assert await adapter.cancel("booking-1", "tow-1")
    assert requests[0].headers["Idempotency-Key"] == "booking-1"
    assert requests[0].headers["Authorization"] == "Bearer fixed-test-token"
    assert json.loads(requests[0].content)["resource_id"] == "tow-1"
    assert requests[1].headers["Idempotency-Key"] == requests[2].headers["Idempotency-Key"] == "cancel:booking-1"


def test_underlift_length_and_replacement_weight_include_disabled_vehicle_and_cargo():
    profile = TelemetrySimulator.diesel_dry_van_dindigul(NOW).profile
    providers = {item.resource_id: item for item in corridor_providers()}
    underlift = providers["vadipatti-underlift"]
    replacement = providers["dindigul-dry-van"]
    assert loaded_dimensions(underlift, profile)[2] == 10 + profile.dimensions_weight.length_m
    assert loaded_dimensions(replacement, profile)[3] == 14000 + profile.cargo.payload_weight_kg
