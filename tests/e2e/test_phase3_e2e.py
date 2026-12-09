"""Loop B acceptance scenarios on the combined Phase 0–3 runtime."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from io import BytesIO
from wave import open as open_wave

import pytest
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.memory import InMemorySaver

from haulowl.infra.incident_store import SQLiteIncidentStore
from haulowl.infra.lock_manager import SQLiteResourceLockManager
from haulowl.phase1.driver_intent import ReportText
from haulowl.phase3.api import create_app
from haulowl.phase3.corridor import MemoryCorridor
from haulowl.phase3.language import EspeakSynthesizer
from haulowl.phase3.models import ChargePort, Hours, OpeningWindow
from haulowl.phase3.seed import corridor_pois
from haulowl.schemas.profile import ChargerConnector, SafetyReserveConfig
from haulowl.simulators.telemetry_simulator import TelemetrySimulator

NOW = datetime(2026, 12, 9, 9, tzinfo=timezone.utc)
START = {"latitude": 10.3673, "longitude": 77.9803}
ROUTE = {
    "route_id": "route-1", "polyline": [START, {"latitude": 9.9, "longitude": 77.9803}],
    "full_range_km": 300, "tank_capacity_liters": 100, "battery_capacity_kwh": 180,
}
TAMIL = "டீசல் போட்டுட்டு சைவ சாப்பாடு வேண்டும். 45 நிமிடம் ஓய்வு"


class Speech:
    async def transcribe(self, audio, language):
        if audio == b"broken":
            raise RuntimeError("unavailable")
        return ReportText(text=TAMIL if audio == b"request" else "ஆம்", language=language)

    async def synthesize(self, text, language):
        assert language == "ta" and "லாரி" in text
        return b"RIFFxxxxWAVE"


class Harness:
    def __init__(self, **options):
        self.now = NOW
        self.diesel = TelemetrySimulator.diesel_dry_van_dindigul(NOW).profile.model_copy(update={
            "safety_reserve": SafetyReserveConfig(min_range_reserve_km=10, min_fuel_reserve_liters=2),
        })
        self.bev = TelemetrySimulator.bev_range_drop(NOW).profile.model_copy(update={
            "charger_connectors": [ChargerConnector.CCS2],
            "safety_reserve": SafetyReserveConfig(min_range_reserve_km=10, min_soc_reserve_pct=5),
        })
        self.store = SQLiteIncidentStore()
        self.locks = SQLiteResourceLockManager()
        recognizer = options.pop("recognizer", Speech())
        synthesizer = options.pop("synthesizer", Speech())
        self.app = create_app(
            incidents=self.store, locks=self.locks, checkpointer=InMemorySaver(), clock=lambda: self.now,
            driver_tokens={self.diesel.vehicle_id: "diesel", self.bev.vehicle_id: "bev"},
            recognizer=recognizer, synthesizer=synthesizer, dispatcher_token="dispatch", **options,
        )
        self.http = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://test")

    def headers(self, profile=None):
        return {"Authorization": "Bearer bev" if profile == self.bev else "Bearer diesel"}

    def path(self, suffix="", profile=None):
        return f"/driver/{(profile or self.diesel).vehicle_id}/stops{suffix}"

    async def assign(self, profile=None, route=ROUTE):
        profile = profile or self.diesel
        assert (await self.http.put(f"/profiles/{profile.vehicle_id}", json=profile.model_dump(mode="json"))).status_code == 200
        response = await self.http.put(f"/driver/{profile.vehicle_id}/route", json=route, headers=self.headers(profile))
        assert response.status_code == 200, response.text

    async def tick(self, remaining, profile=None, **updates):
        profile = profile or self.diesel
        payload = {
            "vehicle_id": profile.vehicle_id, "timestamp": self.now.isoformat(), "estimated_range_km": remaining,
            "location": START, "ignition_on": True,
        }
        payload.update({"battery_soc_pct": remaining / 3} if profile == self.bev else {"fuel_level_liters": remaining / 3})
        response = await self.http.post("/telemetry", json=payload | updates)
        assert response.status_code == 200, response.text
        return response.json()["disposition"]

    async def ask(self, text=TAMIL, language="ta", profile=None):
        return await self.http.post(
            self.path("/text", profile), headers=self.headers(profile), json={"text": text, "language": language},
        )

    async def confirm(self, card, yes=True):
        return await self.http.post(
            self.path(f"/{card['proposal_id']}/confirmation"), headers=self.headers(), json={"accepted": yes},
        )

    def handoffs(self):
        return [event for event in self.app.state.bus.published_events if event.event_type == "DriverWaypointsConfirmed"]

    async def close(self):
        await self.http.aclose()
        self.locks.close()
        self.store.close()


@pytest.fixture
async def rig():
    harness = Harness()
    try:
        yield harness
    finally:
        await harness.close()


def stops(card):
    return [waypoint["poi_id"] for waypoint in card["plan"]["waypoints"]]


async def test_tamil_voice_and_text_rank_second_bunk_and_confirm_once(rig):
    await rig.assign()
    await rig.tick(80)
    text = await rig.ask()
    assert text.status_code == 200, text.text
    audio = await rig.http.post(rig.path("/audio"), headers=rig.headers(), content=b"request")
    assert audio.status_code == 200, audio.text
    card = audio.json()
    assert card["intent"] == {"energy": "diesel", "food": True, "rest_minutes": 45, "diet": "vegetarian"}
    assert [item["station"]["poi_id"] for item in card["candidates"]] == ["bunk-1", "bunk-2"]
    assert [item["travel_km"] for item in card["candidates"]] == pytest.approx([18, 45], abs=0.1)
    assert card["candidates"][1]["remaining_range_km"] == pytest.approx(35, abs=0.1)
    assert card["plan"]["kind"] == "combined"
    assert stops(card) == ["bunk-2", "lot-2"]
    assert card["plan"]["verified_parking"]
    assert card["plan"]["avoided_complaints"]["hygiene"] > 1
    assert "சுத்தம்" in card["explanation"]
    key = card["proposal_id"]
    page = await rig.http.get(rig.path(f"/{key}/card"), headers=rig.headers())
    assert page.status_code == 200 and '<article lang="ta">' in page.text
    speech = await rig.http.get(rig.path(f"/{key}/speech"), headers=rig.headers())
    assert speech.headers["content-type"] == "audio/wav"
    assert not rig.handoffs()
    responses = await asyncio.gather(
        rig.http.post(rig.path(f"/{key}/confirmation/audio"), headers=rig.headers(), content=b"yes"),
        rig.confirm(card),
    )
    assert [response.json()["status"] for response in responses] == ["confirmed", "confirmed"]
    handoff, = rig.handoffs()
    assert [point.poi_id for point in handoff.waypoints] == ["bunk-2", "lot-2"]
    assert handoff.profile_id == rig.diesel.profile_id


async def test_low_range_split_and_threshold_rearming(rig):
    await rig.assign()
    await rig.tick(85)
    assert (await rig.ask("Diesel and lunch", "en")).status_code == 200
    rig.now += timedelta(seconds=1)
    await rig.tick(35)
    result = await rig.http.get(rig.path(), headers=rig.headers())
    assert result.status_code == 200
    card = result.json()
    assert card["trigger"] == "low_range"
    assert card["safe_reach_km"] == pytest.approx(25)
    assert [item["station"]["poi_id"] for item in card["candidates"]] == ["bunk-1"]
    assert card["plan"]["kind"] == "split" and stops(card) == ["bunk-1", "lot-2"]
    assert card["plan"]["post_service_range_km"] == pytest.approx(300)
    assert "beyond your current safe range" in card["explanation"]
    rig.now += timedelta(seconds=1)
    assert await rig.tick(34) == "processed"
    assert (await rig.http.get(rig.path(), headers=rig.headers())).json()["proposal_id"] == card["proposal_id"]
    assert await rig.tick(100) == "duplicate_or_out_of_order"
    assert (await rig.confirm(card, False)).json()["status"] == "declined"
    assert not rig.handoffs()
    rig.now += timedelta(seconds=1)
    await rig.tick(100)
    rig.now += timedelta(seconds=1)
    await rig.tick(33)
    assert (await rig.http.get(rig.path(), headers=rig.headers())).json()["proposal_id"] != card["proposal_id"]


async def test_bev_filters_and_phase1_shared_lookup():
    pois = corridor_pois(NOW)
    good = pois[2]
    for name, modifications in (
        ("slow", {"ports": [ChargePort(connector="CCS2", power_kw=80)]}),
        ("wrong", {"ports": [ChargePort(connector="MCS", power_kw=250)]}),
        ("short", {"access": good.access.model_copy(update={"max_length_m": 6})}),
        ("low", {"access": good.access.model_copy(update={"max_height_m": 3})}),
        ("tight", {"access": good.access.model_copy(update={"max_width_m": 2})}),
        ("full", {"ports": [ChargePort(connector="CCS2", power_kw=180, available=False)]}),
        ("closed", {"hours": Hours(weekly=[OpeningWindow(weekday=2, start="10:00", end="12:00")])}),
    ):
        pois.append(good.model_copy(update={"poi_id": name, **modifications}))
    rig = Harness(inventory=MemoryCorridor(pois))
    try:
        await asyncio.gather(rig.assign(), rig.assign(rig.bev))
        await asyncio.gather(rig.tick(80), rig.tick(80, rig.bev))
        ev, diesel = await asyncio.gather(rig.ask("I need charging", "en", rig.bev), rig.ask())
        assert ev.status_code == diesel.status_code == 200
        card = ev.json()
        assert [item["station"]["poi_id"] for item in card["candidates"]] == ["charger-1"]
        assert card["candidates"][0]["charge_kw"] == 180
        assert card["plan"]["waypoints"][0]["action"] == "charge"
        lookup = await rig.app.state.monitoring.chargers.candidates(
            rig.bev, rig.app.state.monitoring.vehicles[rig.bev.vehicle_id].gps[1],
        )
        assert [item.charger_id for item in lookup] == ["charger-1"]
        assert (await rig.ask("I need diesel", "en", rig.bev)).status_code == 422
        assert (await rig.http.get(rig.path(profile=rig.bev), headers=rig.headers())).status_code == 401
    finally:
        await rig.close()


async def test_inventory_failure_retry_stale_and_concurrent_loop_a(rig):
    await rig.assign()
    await rig.tick(80)
    service = rig.app.state.driver_stops
    original = service.fuel.inventory

    class Offline:
        async def along(self, route, radius):
            raise OSError("provider offline")

    service.fuel.inventory = Offline()
    failed = await rig.ask()
    assert failed.status_code == 503
    rig.now += timedelta(seconds=1)
    assert await rig.tick(35) == "processed"
    assert rig.app.state.bus.dead_letters[-1].event.event_type == "TelemetryAccepted"
    service.fuel.inventory = original
    rig.now += timedelta(seconds=1)
    await rig.tick(81)
    rig.now += timedelta(seconds=1)
    proposal, _ = await asyncio.gather(
        rig.ask(), rig.tick(80, engine_dtc_codes=["P0335"], ignition_on=False, location=START | {"speed_kmh": 0}),
    )
    assert proposal.status_code == 200
    case, = rig.store.list_open_incidents(rig.diesel.vehicle_id)
    recovery = await rig.http.get(f"/incidents/{case.incident_id}/plans", headers={"Authorization": "Bearer dispatch"})
    assert recovery.status_code == 200
    assert recovery.json()["planning"]["recommendation"]
    rig.now += timedelta(seconds=121)
    assert (await rig.confirm(proposal.json())).status_code == 409
    rig.now += timedelta(minutes=5)
    assert (await rig.ask()).status_code == 409
    assert (await rig.http.post(rig.path("/audio"), headers=rig.headers(), content=b"broken")).status_code == 503
    assert not rig.handoffs()


async def test_failed_handoff_retries_with_same_event_and_fresh_confirmation_rechecks(rig):
    await rig.assign()
    await rig.tick(80)
    old = (await rig.ask()).json()
    rig.now += timedelta(seconds=1)
    await rig.tick(69)
    # New parking availability invalidates the proposed pair while the card is still current.
    inventory = rig.app.state.driver_stops.fuel.inventory
    lot = inventory.pois["lot-2"]
    inventory.pois["lot-2"] = lot.model_copy(update={"available": False})
    assert (await rig.confirm(old)).status_code == 409
    assert not rig.handoffs()
    inventory.pois["lot-2"] = lot
    card = (await rig.ask()).json()
    seen = []

    async def navigation(event):
        seen.append(event.event_id)
        if len(seen) == 1:
            raise OSError("consumer offline")

    rig.app.state.bus.subscribe("DriverWaypointsConfirmed", navigation)
    assert (await rig.confirm(card)).status_code == 503
    assert (await rig.confirm(card)).json()["status"] == "confirmed"
    assert seen == [f"driver-waypoints:{card['proposal_id']}"] * 2


async def test_split_range_cap_and_mandatory_rest_window(rig):
    await rig.assign(route=ROUTE | {"full_range_km": 30})
    await rig.tick(30, fuel_level_liters=100)
    card = (await rig.ask()).json()
    assert card["plan"]["kind"] == "energy_only"
    assert stops(card) == ["bunk-1"]
    assert card["plan"]["unmet_food_rest"]
    await rig.assign(route=ROUTE | {"mandatory_rest_by": (NOW + timedelta(minutes=10)).isoformat()})
    rig.now += timedelta(seconds=1)
    await rig.tick(80)
    card = (await rig.ask("diesel", "en")).json()
    assert card["intent"]["rest_minutes"] == 30
    assert card["plan"]["kind"] == "energy_only" and card["plan"]["unmet_food_rest"]


async def test_bev_split_service_duration_and_route_supersession(rig):
    await rig.assign(rig.bev)
    await rig.tick(38, rig.bev)
    request = await rig.ask("Charge and lunch", "en", rig.bev)
    assert request.status_code == 200, request.text
    card = request.json()
    assert card["plan"]["kind"] == "split"
    assert stops(card) == ["charger-1", "lot-2"]
    assert card["plan"]["post_service_range_km"] == pytest.approx(240)
    points = card["plan"]["waypoints"]
    assert datetime.fromisoformat(points[1]["eta"]) - datetime.fromisoformat(points[0]["eta"]) > timedelta(hours=1)
    await rig.assign(rig.bev, ROUTE | {"route_id": "reassigned"})
    response = await rig.http.post(
        rig.path(f"/{card['proposal_id']}/confirmation", rig.bev), headers=rig.headers(rig.bev), json={"accepted": True},
    )
    assert response.status_code == 409 and not rig.handoffs()


async def test_mqtt_delivers_proactive_stop_through_shared_ingestion(rig):
    host = os.getenv("HAULOWL_TEST_MQTT_HOST")
    if not host:
        pytest.skip("HAULOWL_TEST_MQTT_HOST is unset")
    import aiomqtt

    from haulowl.phase1.ingestion import TELEMETRY_TOPIC, consume_mqtt
    from haulowl.schemas.events import TelemetryTick

    await rig.assign()
    await rig.tick(80)
    await rig.ask()
    rig.now += timedelta(seconds=1)
    tick = TelemetryTick(
        vehicle_id=rig.diesel.vehicle_id, location=START, timestamp=rig.now,
        estimated_range_km=35, fuel_level_liters=11,
    )
    port = int(os.getenv("HAULOWL_TEST_MQTT_PORT", "1883"))
    consumer = asyncio.create_task(consume_mqtt(rig.app.state.ingestion, host, port, 0.1))
    try:
        async with aiomqtt.Client(host, port) as publisher, asyncio.timeout(5):
            while True:
                await publisher.publish(TELEMETRY_TOPIC, tick.model_dump_json(exclude_unset=True), qos=1)
                await asyncio.sleep(0.1)
                card = (await rig.http.get(rig.path(), headers=rig.headers())).json()
                if card["trigger"] == "low_range":
                    break
        assert card["plan"]["kind"] == "split" and not rig.handoffs()
    finally:
        consumer.cancel()
        await asyncio.gather(consumer, return_exceptions=True)


async def test_real_espeak_renders_valid_bilingual_wav():
    executable = os.getenv("HAULOWL_TEST_ESPEAK_EXECUTABLE")
    if not executable:
        pytest.skip("HAULOWL_TEST_ESPEAK_EXECUTABLE is unset")
    rig = Harness(synthesizer=EspeakSynthesizer(executable))
    try:
        await rig.assign()
        await rig.tick(80)
        for language, text in [("ta", TAMIL), ("en", "Diesel and lunch")]:
            card = (await rig.ask(text, language)).json()
            response = await rig.http.get(rig.path(f"/{card['proposal_id']}/speech"), headers=rig.headers())
            assert response.status_code == 200, response.text
            with open_wave(BytesIO(response.content), "rb") as wav:
                assert wav.getnframes() >= wav.getframerate()
                assert len(wav.readframes(wav.getnframes())) == wav.getnframes() * wav.getsampwidth() * wav.getnchannels()
    finally:
        await rig.close()
