"""Phase 4 acceptance through the combined HTTP, telemetry and agent contracts."""

import asyncio
import os
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.memory import InMemorySaver
from starlette.websockets import WebSocketDisconnect

from haulowl.infra.incident_store import SQLiteIncidentStore
from haulowl.infra.lock_manager import SQLiteResourceLockManager
from haulowl.phase1.driver_intent import ReportText
from haulowl.phase2.models import RouteLimits
from haulowl.phase3.corridor import MemoryCorridor
from haulowl.phase3.language import EspeakSynthesizer
from haulowl.phase3.models import TruckParking
from haulowl.phase3.seed import corridor_pois
from haulowl.phase4.api import create_app
from haulowl.phase4.models import NavigationPolicy, RoutePath
from haulowl.phase4.routing import FixtureNavigation, VettedReturnPath
from haulowl.phase4.state import MemoryNavigationStore, RedisNavigationStore
from haulowl.schemas.events import GeoLocation, LoopBRiskSignal, RiskUpdated
from haulowl.schemas.profile import CargoCategory, CargoSpec
from haulowl.simulators.telemetry_simulator import TelemetrySimulator

NOW = datetime(2026, 12, 9, 16, tzinfo=timezone.utc)
LIMITS = RouteLimits(max_height_m=5, max_width_m=4, max_length_m=25, max_gvw_kg=55_000)
DRIVER = {"Authorization": "Bearer driver"}
DISPATCH = {"Authorization": "Bearer dispatch"}
FEED = {"Authorization": "Bearer feed"}


def point(lat, lon=77.9803, heading=180):
    return GeoLocation(latitude=lat, longitude=lon, heading_deg=heading, speed_kmh=48)


ROUTE = {
    "route_id": "madurai", "polyline": [p.model_dump() for p in (point(10.3673), point(9.86))],
    "tank_capacity_liters": 100, "full_range_km": 300,
}


class Voice:
    async def transcribe(self, data, language):
        return ReportText(text="ஆம்" if data == b"yes" else "வேண்டாம்", language=language)

    async def synthesize(self, text, language):
        assert language == "ta" and "வழி" in text
        return b"RIFFxxxxWAVE"


class Rig:
    def __init__(self, **options):
        self.now = NOW
        template = TelemetrySimulator.diesel_dry_van_dindigul(NOW).profile
        self.profile = template.model_copy(update={
            "vehicle_id": "driver-" + uuid4().hex, "profile_id": "trip-" + uuid4().hex,
            "delivery_deadline": NOW + timedelta(minutes=90),
            "cargo": CargoSpec(category=CargoCategory.HAZMAT, hazmat_class="3", payload_weight_kg=5000,
                               high_value_theft_sensitive=True),
        })
        self.incidents = SQLiteIncidentStore()
        self.locks = SQLiteResourceLockManager()
        self.store = options.pop("navigation_store", MemoryNavigationStore())
        synthesizer = options.pop("synthesizer", Voice())
        self.app = create_app(
            incidents=self.incidents, locks=self.locks, checkpointer=InMemorySaver(),
            navigation_store=self.store, clock=lambda: self.now, driver_tokens={self.profile.vehicle_id: "driver"},
            safety_token="feed", dispatcher_token="dispatch", recognizer=Voice(), synthesizer=synthesizer, **options,
        )
        self.client = AsyncClient(transport=ASGITransport(app=self.app), base_url="http://test")
        self.driver = f"/driver/{self.profile.vehicle_id}"
        self.nav = self.driver + "/navigation"

    async def start(self):
        result = await self.client.put(f"/profiles/{self.profile.vehicle_id}", json=self.profile.model_dump(mode="json"))
        assert result.is_success, result.text
        result = await self.client.put(self.driver + "/route", json=ROUTE, headers=DRIVER)
        assert result.is_success, result.text

    async def tick(self, location=None, *, advance=5, remaining=250, liters=85, transit=55):
        self.now += timedelta(seconds=advance)
        result = await self.client.post("/telemetry", json={
            "vehicle_id": self.profile.vehicle_id, "timestamp": self.now.isoformat(),
            "location": (location or point(10.365)).model_dump(),
            "fuel_level_liters": liters, "estimated_range_km": remaining, "remaining_transit_minutes": transit,
        })
        assert result.is_success, result.text
        return result.json()["disposition"]

    async def view(self):
        result = await self.client.get(self.nav, headers=DRIVER)
        assert result.is_success, result.text
        return result.json()

    async def hazard(self, location, *, kind="closure", delay=0, hazard_id="test-hazard", headers=FEED, expired=False):
        return await self.client.post("/navigation/safety-feed", headers=headers, json={"hazards": [{
            "hazard_id": hazard_id, "kind": kind, "observed_at": (self.now - timedelta(hours=1)).isoformat(),
            "expires_at": (self.now + timedelta(hours=-0.5 if expired else 12)).isoformat(),
            "point": location.model_dump(), "severity": 4, "delay_minutes": delay,
        }]})

    async def close(self):
        await self.client.aclose()
        self.locks.close()
        self.incidents.close()

    def events(self, kind):
        return [event for event in self.app.state.bus.published_events if isinstance(event, kind)]


async def test_madurai_jitter_then_real_deviation_offers_only_a_truck_legal_return():
    exit_fix = point(10.350, 77.989, 90)
    return_end = point(10.340)

    def path(name, minutes, **restrictions):
        access = LIMITS.model_copy(update=restrictions.pop("dimensions", {}))
        return VettedReturnPath(
            access=access, max_axles=5, hazmat_allowed=restrictions.get("hazmat", True),
            path=RoutePath(polyline=[exit_fix, return_end], distance_km=2, minutes=minutes, instructions=[name]),
        )

    router = FixtureNavigation([
        path("Low bridge", 2, dimensions={"max_height_m": 3}),
        path("Restricted axle road", 3, dimensions={"max_gvw_kg": 12_000}),
        path("Hazmat prohibited", 5, hazmat=False),
        path("Use the truck interchange", 28),
    ])
    speech = os.getenv("HAULOWL_TEST_ESPEAK_EXECUTABLE")
    rig = Rig(navigation_router=router, synthesizer=EspeakSynthesizer(speech) if speech else Voice())
    try:
        await rig.start()
        await rig.tick()
        await rig.tick(point(10.362, 77.982, 180))
        await rig.tick(point(10.360, 77.982, 145))
        assert not (await rig.view())["alerts"]
        for location in (point(10.358, 77.983, 90), point(10.355, 77.985, 90), point(10.352, 77.987, 90)):
            await rig.tick(location)
        assert not (await rig.view())["confirmed_deviation"]
        await rig.tick(exit_fix)
        state = await rig.view()
        assert state["confirmed_deviation"] and state["approved_path"] is None
        assert state["heading_divergence"] == pytest.approx(90)
        proposal = state["proposal"]
        assert proposal["path"]["instructions"] == ["Use the truck interchange"]
        warning, = [item for item in state["alerts"] if item["kind"] == "deviation"]
        assert warning["language"] == "ta" and "வழித்தடத்திலிருந்து" in warning["text"]
        assert (await rig.client.get(f"{rig.nav}/alerts/{warning['alert_id']}/speech", headers=DRIVER)).content.startswith(b"RIFF")
        assert any(event.reason == "UNAPPROVED_DEVIATION" for event in rig.events(LoopBRiskSignal))
        confirmation = await rig.client.post(
            f"{rig.nav}/{proposal['proposal_id']}/confirmation/audio", headers=DRIVER, content=b"yes",
        )
        assert confirmation.is_success, confirmation.text
        assert confirmation.json()["approved_path"]["instructions"] == ["Use the truck interchange"]
        assert confirmation.json()["proposal"]["status"] == "confirmed"
    finally:
        await rig.close()


@pytest.mark.parametrize("yes", [False, True])
async def test_overnight_theft_relocation_requires_driver_confirmation(yes):
    pois = corridor_pois(NOW)
    secure = TruckParking(
        poi_id="secure-lot", name="Staffed secured lot", location=point(9.93), hours=pois[0].hours,
        verified=True, spaces=5, lit=True, staffed=True, secure=True, access=LIMITS,
    )
    rig = Rig(inventory=MemoryCorridor([*pois, secure]))
    try:
        await rig.start()
        await rig.tick()
        stop = await rig.client.post(rig.driver + "/stops/text", headers=DRIVER, json={
            "language": "ta", "text": "8 மணி நேரம் ஓய்வு வேண்டும்",
        })
        assert stop.is_success, stop.text
        card = stop.json()
        assert card["plan"]["waypoints"][0]["stay_minutes"] == 480
        assert not (await rig.view())["waypoints"]
        confirmation = await rig.client.post(
            f"{rig.driver}/stops/{card['proposal_id']}/confirmation", headers=DRIVER, json={"accepted": True},
        )
        assert confirmation.is_success, confirmation.text
        assert [wp["poi_id"] for wp in (await rig.view())["waypoints"]] == ["lot-2"]
        assert (await rig.hazard(point(9.9625), kind="theft", hazard_id="theft", headers=DRIVER)).status_code == 401
        assert (await rig.hazard(point(9.9625), kind="theft", hazard_id="theft")).status_code == 202
        view = await rig.view()
        assert [wp["poi_id"] for wp in view["waypoints"]] == ["lot-2"]
        assert any(item["hazard_id"] == "theft" and item["severity"] == 8 for item in view["alerts"])
        proposal = view["proposal"]
        assert proposal["kind"] == "relocate_rest" and proposal["waypoints"][0]["poi_id"] == "secure-lot"
        path = f"{rig.nav}/{proposal['proposal_id']}/confirmation/audio"
        responses = await asyncio.gather(*(rig.client.post(path, headers=DRIVER, content=b"yes" if yes else b"no")
                                           for _ in range(2)))
        assert all(item.is_success for item in responses)
        assert [wp["poi_id"] for wp in (await rig.view())["waypoints"]] == ["secure-lot" if yes else "lot-2"]
        await rig.hazard(point(9.9625), kind="theft", hazard_id="theft")
        assert len((await rig.view())["alerts"]) == len(view["alerts"])
    finally:
        await rig.close()


async def test_closure_signal_scores_four_hour_delay_and_clears_after_passing():
    rig = Rig()
    try:
        await rig.start()
        await rig.tick()
        assert (await rig.hazard(point(10.37), delay=240, hazard_id="behind")).is_success
        assert (await rig.hazard(point(10.25), delay=240, hazard_id="expired", expired=True)).is_success
        assert not rig.events(LoopBRiskSignal)
        assert (await rig.hazard(point(10.25), delay=240, hazard_id="blocked")).is_success
        event, = rig.events(LoopBRiskSignal)
        assert event.reason == "TRAFFIC_CLOSURE" and event.delay_minutes == 240 and event.source_ref == "blocked"
        assert (await rig.client.get("/dispatcher/risks", headers=DRIVER)).status_code == 401
        risk = (await rig.client.get("/dispatcher/risks", headers=DISPATCH)).json()[0]
        assert risk["urgency_tier"] == "URGENT" and "PROJECTED_DELIVERY_BREACH" in risk["reason_codes"]
        assert risk["deadline_slack_min"] == pytest.approx(-205.08, abs=0.1)
        assert risk["evidence"]["projected_transit_with_delay_minutes"] == 295
        await rig.tick(point(10.20))
        await rig.hazard(point(10.25), delay=240, hazard_id="blocked")
        assert rig.events(LoopBRiskSignal)[-1].active is False
        assert "TRAFFIC_CLOSURE" not in rig.events(RiskUpdated)[-1].assessment.reason_codes
    finally:
        await rig.close()


async def test_diesel_stranding_uses_successful_lookup_and_deduplicates():
    inventory = MemoryCorridor([])
    rig = Rig(inventory=inventory, navigation_policy=NavigationPolicy(scan_seconds=5))
    try:
        await rig.start()
        await rig.tick(remaining=20, liters=8)
        event, = rig.events(LoopBRiskSignal)
        assert event.reason == "NO_REACHABLE_ENERGY_STOP"
        assert rig.events(RiskUpdated)[-1].assessment.urgency_tier.value == "URGENT"
        assert [item["kind"] for item in (await rig.view())["alerts"]] == ["stranding"]
        await rig.tick(remaining=20, liters=8, advance=2)
        assert len(rig.events(LoopBRiskSignal)) == 1
        await rig.tick()
        assert rig.events(LoopBRiskSignal)[-1].active is False
    finally:
        await rig.close()


async def test_gps_gap_and_failed_dependencies_recover_without_false_alerts():
    class IntermittentNavigation(FixtureNavigation):
        offline = False

        async def matched(self, fixes, profile):
            if self.offline:
                raise OSError("routing service offline")
            return await super().matched(fixes, profile)

    routing = IntermittentNavigation()
    rig = Rig(navigation_router=routing, navigation_policy=NavigationPolicy(scan_seconds=5))
    try:
        await rig.start()
        for i in range(2):
            await rig.tick(point(10.35, 77.987 + i / 1000, 90))
        await rig.tick(point(10.35, 77.989, 90), advance=30)
        assert (await rig.store.get(rig.profile.vehicle_id)).off_streak == 1
        routing.offline = True
        await rig.tick(point(10.35, 77.989, 90))
        assert (await rig.store.get(rig.profile.vehicle_id)).off_streak == 0
        routing.offline = False
        await rig.tick(point(10.35))
        assert not (await rig.view())["alerts"]

        class IntermittentInventory:
            async def along(self, route, radius):
                raise TimeoutError("inventory service offline")

        agent = rig.app.state.driver_stops.fuel
        inventory = agent.inventory
        agent.inventory = IntermittentInventory()
        await rig.tick(remaining=15, liters=5)
        assert not rig.events(LoopBRiskSignal)
        agent.inventory = inventory
        await rig.tick(remaining=15, liters=5)
        assert rig.events(LoopBRiskSignal)[-1].reason == "NO_REACHABLE_ENERGY_STOP"
    finally:
        await rig.close()


def test_navigation_stream_and_fleet_ingestion_have_separate_credentials():
    rig = Rig(fleet_ingest_token="fleet")
    fleet = {"Authorization": "Bearer fleet"}
    try:
        with TestClient(rig.app) as client:
            profile_path = f"/profiles/{rig.profile.vehicle_id}"
            data = rig.profile.model_dump(mode="json")
            assert client.put(profile_path, json=data, headers=DRIVER).status_code == 401
            assert client.put(profile_path, json=data, headers=fleet).is_success
            assert client.put(rig.driver + "/route", headers=DRIVER, json=ROUTE).is_success
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect(rig.nav + "/ws", headers=fleet):
                    pytest.fail("Fleet ingress credential accessed the driver stream")
            with client.websocket_connect(rig.nav + "/ws", headers=DRIVER) as socket:
                assert socket.receive_json()["route_id"] == "madurai"
                tick = {"vehicle_id": rig.profile.vehicle_id, "location": point(10.362).model_dump(),
                        "timestamp": NOW.isoformat(), "fuel_level_liters": 85, "estimated_range_km": 250}
                assert client.post("/telemetry", json=tick, headers=DRIVER).status_code == 401
                assert client.post("/telemetry", json=tick, headers=fleet).is_success
                assert socket.receive_json()["lateral_offset_m"] == pytest.approx(0, abs=0.001)
        assert not rig.app.state.navigation.listeners
    finally:
        asyncio.run(rig.close())


async def test_redis_recovers_route_and_hysteresis_window_across_application_restart():
    url = os.getenv("HAULOWL_TEST_REDIS_URL")
    if not url:
        pytest.skip("HAULOWL_TEST_REDIS_URL is unset")
    store = RedisNavigationStore(url, ttl_seconds=60)
    rig = Rig(navigation_store=store)
    second = RedisNavigationStore(url, ttl_seconds=60)
    try:
        await rig.start()
        for longitude in (77.984, 77.986, 77.988):
            await rig.tick(point(10.35, longitude, 90))
        assert (await second.get(rig.profile.vehicle_id)).off_streak == 3
        replacement = create_app(
            navigation_store=second, incidents=rig.incidents, locks=rig.locks, checkpointer=InMemorySaver(),
            clock=lambda: rig.now, driver_tokens={rig.profile.vehicle_id: "driver"},
        )
        await replacement.state.navigation.restore()
        async with AsyncClient(transport=ASGITransport(app=replacement), base_url="http://test") as client:
            rig.now += timedelta(seconds=5)
            result = await client.post("/telemetry", json={
                "vehicle_id": rig.profile.vehicle_id, "timestamp": rig.now.isoformat(),
                "location": point(10.349, 77.99, 90).model_dump(),
            })
            assert result.is_success
            state = (await client.get(rig.nav, headers=DRIVER)).json()
            assert state["route_id"] == "madurai" and state["confirmed_deviation"]
    finally:
        await rig.close()
        await store.close()
        await second.close()
