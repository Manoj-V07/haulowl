"""Review semantics, operating hours, energy bounds, and adapter contracts."""

from datetime import datetime, timedelta, timezone

import httpx
import pytest

from haulowl.phase1.monitor import InputError
from haulowl.phase3.language import LLMExplanationFormatter, driver_confirmation, driver_intent
from haulowl.phase3.models import Hours, Review, TripRoute
from haulowl.phase3.planning import energy_state
from haulowl.phase3.reviews import review_patterns
from haulowl.phase3.seed import fetch_ocpi, load_ocpi
from haulowl.schemas.events import TelemetryTick
from haulowl.simulators.telemetry_simulator import TelemetrySimulator

NOW = datetime(2026, 12, 9, 20, tzinfo=timezone.utc)
ORIGIN = {"latitude": 10, "longitude": 78}


def test_review_patterns_decay_deduplicate_and_ignore_negation():
    def review(key, age, text):
        return Review(review_id=key, created_at=NOW - timedelta(days=age), text=text)

    result = review_patterns([
        review("one", 4, "Dirty. Parking full. Unsafe."),
        review("one", 4, "Dirty. Parking full. Unsafe."),
        review("two", 34, "அசுத்தம். பார்க்கிங் இல்லை. Not unsafe."),
        review("three", 91, "Unsafe."),
        review("four", -1, "Unsafe."),
        review("five", 2, "No theft."),
    ], NOW)
    assert set(result) == {"hygiene", "parking"}
    assert 1 < result["hygiene"] < 1.5


def test_overnight_hours_and_exception_boundaries():
    hours = Hours(
        utc_offset_minutes=0, weekly=[{"weekday": 2, "start": "22:00", "end": "03:00"}],
        closed_intervals=[(NOW + timedelta(hours=5), NOW + timedelta(hours=6))],
    )
    assert not hours.covers(NOW)
    assert hours.covers(NOW + timedelta(hours=4), 60)
    assert not hours.covers(NOW + timedelta(hours=4), 61)
    assert not hours.covers(NOW + timedelta(hours=5))
    assert hours.covers(NOW + timedelta(hours=6), 60)
    assert not hours.covers(NOW + timedelta(hours=7))


def test_conservative_range_sensor_reserves_and_missing_readings():
    route = TripRoute(
        route_id="test", polyline=[ORIGIN, ORIGIN | {"latitude": 9}],
        full_range_km=300, tank_capacity_liters=100, battery_capacity_kwh=180,
    )
    diesel = TelemetrySimulator.diesel_dry_van_dindigul(NOW).profile
    bev = TelemetrySimulator.bev_range_drop(NOW).profile
    payload = {"timestamp": NOW, "vehicle_id": diesel.vehicle_id}
    state = energy_state(diesel, route, TelemetryTick(**payload, fuel_level_liters=40, estimated_range_km=140))
    assert (state.remaining, state.reserve, state.safe_reach) == (120, 90, 30)
    state = energy_state(bev, route, TelemetryTick(**payload, battery_soc_pct=20, estimated_range_km=70))
    assert (state.remaining, state.reserve, state.safe_reach) == (60, 45, 15)
    assert energy_state(bev, route, TelemetryTick(**payload, battery_soc_pct=0, estimated_range_km=70)).remaining == 0
    assert energy_state(diesel, route, TelemetryTick(**payload)) is None


def test_multilingual_intent_and_confirmation_boundaries():
    intent = driver_intent("Need EV charging, vegan dinner, and 1.5 hours of rest.")
    assert (intent.energy, intent.food, intent.diet, intent.rest_minutes) == ("charge", True, "vegan", 90)
    assert driver_intent("டீசல் வேண்டும், அசைவ உணவு").diet == "nonvegetarian"
    assert driver_confirmation("ஆம்.") and not driver_confirmation("வேண்டாம்")
    with pytest.raises(InputError):
        driver_confirmation("maybe yes")
    with pytest.raises(InputError):
        driver_intent("rest 25 hours")


def test_ocpi_import_honors_access_power_status_hours_and_expiry():
    truck = {"max_height_m": 5, "max_width_m": 4, "max_length_m": 25, "max_gvw_kg": 55_000}
    base = {
        "country_code": "IN", "party_id": "ABC", "id": "Depot", "coordinates": ORIGIN, "publish": True,
        "evses": [
            {"status": "AVAILABLE", "connectors": [
                {"standard": "IEC_62196_T2_COMBO", "power_type": "DC", "max_electric_power": 175_000,
                 "max_voltage": 800, "max_amperage": 600},
                {"standard": "MCS", "power_type": "DC", "max_voltage": 1000, "max_amperage": 950},
                {"standard": "IEC_62196_T2_COMBO", "power_type": "AC_3_PHASE", "max_electric_power": 125_000},
            ]},
            {"status": "CHARGING", "connectors": [
                {"standard": "MCS", "power_type": "DC", "max_voltage": 1000, "max_amperage": 950},
            ]},
        ],
        "opening_times": {
            "twentyfourseven": True,
            "exceptional_closings": [{"period_begin": NOW.isoformat(), "period_end": (NOW + timedelta(minutes=5)).isoformat()}],
        },
    }
    item, = load_ocpi(
        {"status_code": 1000, "data": [base, base | {"id": "unknown"}]},
        {"IN:ABC:DEPOT": {"access": truck, "hours": {"always_open": True}}},
        NOW + timedelta(minutes=30),
    )
    assert [(port.connector.value, port.power_kw, port.available) for port in item.ports] == [
        ("CCS2", 175, True), ("MCS", 950, True), ("MCS", 950, False),
    ]
    assert not item.open_at(NOW)
    assert item.open_at(NOW + timedelta(minutes=5))
    assert not item.open_at(NOW + timedelta(minutes=30))


def test_ocpi_pagination_does_not_forward_credentials_to_another_origin():
    def pages(request):
        assert request.headers["Authorization"] == "Token provider"
        if not request.url.query:
            return httpx.Response(200, json={"status_code": 1000, "data": [1]},
                                  headers={"Link": '<?offset=1>; rel="next"'})
        return httpx.Response(200, json={"status_code": 1000, "data": [2]})

    with httpx.Client(transport=httpx.MockTransport(pages)) as client:
        assert fetch_ocpi(client, "https://provider.test/locations", "provider")["data"] == [1, 2]

    def wrong_origin(request):
        assert request.url.host == "provider.test"
        return httpx.Response(200, json={"status_code": 1000, "data": []},
                              headers={"Link": '<https://other.test/locations>; rel="next"'})

    with httpx.Client(transport=httpx.MockTransport(wrong_origin)) as client, pytest.raises(ValueError, match="origin"):
        fetch_ocpi(client, "https://provider.test/locations", "provider")


async def test_llm_formatter_can_prioritize_only_verified_facts():
    def response(order):
        return httpx.MockTransport(lambda req: httpx.Response(
            200, json={"choices": [{"message": {"content": order}}]},
        ))

    lines = ["Refuel at Bunk 1.", "Review complaints.", "Parking verified."]
    formatter = LLMExplanationFormatter("https://model.test/chat", "test", transport=response("0 2 1"))
    assert await formatter.format(lines, "en") == "Refuel at Bunk 1. Parking verified. Review complaints."
    formatter.transport = response("0 2 9")
    with pytest.raises(ValueError, match="preserve"):
        await formatter.format(lines, "en")
