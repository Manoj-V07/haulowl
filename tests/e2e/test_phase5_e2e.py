"""Integrated fleet, cellular replay, and booking fault injection."""

import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver

pytest.importorskip("opentelemetry.sdk")
pytest.importorskip("opentelemetry.exporter.otlp.proto.http")

from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from haulowl.infra.incident_store import SQLiteIncidentStore
from haulowl.infra.lock_manager import SQLiteResourceLockManager
from haulowl.phase1.bev_reachability_scorer import ConfiguredCorridorLookup, CorridorCharger
from haulowl.phase1.config import MonitoringPolicy
from haulowl.phase2.discovery import CorridorRouting, MemoryRegistry
from haulowl.phase2.seed import corridor_providers
from haulowl.phase4.models import NavigationPolicy
from haulowl.phase4.state import MemoryNavigationStore
from haulowl.phase5.api import create_app
from haulowl.phase5.edge import EdgeClient, EdgeSpool
from haulowl.phase5.journal import Journal
from haulowl.phase5.observability import TelemetryObserver
from haulowl.phase5.scenarios import END, ORIGIN, fleet, run_fleet
from haulowl.schemas.events import GeoLocation, TelemetryAccepted, TelemetryTick
from haulowl.schemas.incident import IncidentDomain
from haulowl.simulators.telemetry_simulator import TelemetrySimulator

NOW = datetime(2026, 12, 9, 9, tzinfo=timezone.utc)
DISPATCH = {"Authorization": "Bearer dispatch"}
DRIVER = {"Authorization": "Bearer driver"}
FLEET = {"Authorization": "Bearer fleet"}
PROVIDER = {"Authorization": "Bearer provider"}


class Rig:
    def __init__(self, directory, **options):
        self.now = NOW
        self.incidents = SQLiteIncidentStore()
        self.locks = SQLiteResourceLockManager()
        self.journal = Journal(directory / "audit.db")
        self.exporter = InMemorySpanExporter()
        tracer = TracerProvider()
        tracer.add_span_processor(SimpleSpanProcessor(self.exporter))
        self.observer = TelemetryObserver(self.journal, trace_provider=tracer)
        self.app = create_app(
            journal=self.journal, observer=self.observer, incidents=self.incidents, locks=self.locks,
            checkpointer=InMemorySaver(), navigation_store=MemoryNavigationStore(), clock=lambda: self.now,
            dispatcher_token="dispatch", provider_token="provider", fleet_ingest_token="fleet", **options,
        )
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=self.app), base_url="http://test")

    async def close(self):
        await self.client.aclose()
        self.observer.close()
        self.journal.close()
        self.incidents.close()
        self.locks.close()

    async def assign(self, profile):
        assert (await self.client.put(f"/profiles/{profile.vehicle_id}", headers=FLEET,
                                     json=profile.model_dump(mode="json"))).is_success
        assert (await self.client.put(f"/driver/{profile.vehicle_id}/route", headers=DRIVER, json={
            "route_id": "madurai", "polyline": [ORIGIN.model_dump(), END.model_dump()],
            "full_range_km": 300, "tank_capacity_liters": 100,
        })).is_success


async def test_mixed_fleet_uses_combined_runtime_and_links_handoff_traces(tmp_path):
    trips = list(fleet(NOW, 2))
    rig = Rig(tmp_path, driver_tokens={profile.vehicle_id: "driver" for _, profile, _ in trips})
    try:
        report = await run_fleet(
            rig.client, NOW, copies=2, fleet_token="fleet", dispatcher_token="dispatch",
            driver_token="driver", observer=rig.observer,
        )
        assert report["vehicles"] == 6 and report["telemetry_response"]["count"] == 12
        assert len(report["incident_domains"]["phase5-reefer-0"]) >= 2
        spans = rig.exporter.get_finished_spans()
        names = {span.name for span in spans}
        assert {"agent1.detect", "agent2.evaluate_risk", "agent3.discover_resources", "ortools.allocate_recovery",
                "agent6.reachable_candidates", "agent7.rank_stop_pairs", "agent8.map_match_and_track", "agent9.scan"} <= names
        assert all(span.context.trace_id for span in spans)
        assert any(span.parent and span.name == "RiskAssessmentAgent.handle" for span in spans)
        read = await rig.client.get("/dispatcher/audit-head", headers=DISPATCH)
        assert read.is_success and read.json()["records"] >= len(spans)
        assert (await rig.client.get("/dispatcher/audit-head", headers=DRIVER)).status_code == 401
        assert not rig.app.state.bus.dead_letters
        print(json.dumps(report, sort_keys=True))
    finally:
        await rig.close()


async def test_thirty_second_blackout_and_lost_batch_ack_survive_edge_restart(tmp_path):
    profile = TelemetrySimulator.diesel_dry_van_dindigul(NOW).profile
    rig = Rig(tmp_path, driver_tokens={profile.vehicle_id: "driver"})
    spool_path = tmp_path / "edge.db"
    spool = EdgeSpool(spool_path, profile.vehicle_id)
    server = httpx.ASGITransport(app=rig.app)

    class CellularLink(httpx.AsyncBaseTransport):
        offline = False
        lose_ack = False

        async def handle_async_request(self, request):
            if self.offline:
                raise httpx.ConnectError("cellular blackout", request=request)
            response = await server.handle_async_request(request)
            if self.lose_ack and request.url.path == "/telemetry/batch":
                self.lose_ack = False
                await response.aclose()
                raise httpx.ReadTimeout("ack lost after server commit", request=request)
            return response

    link = CellularLink()
    try:
        await rig.assign(profile)
        async with httpx.AsyncClient(transport=link, base_url="http://test") as client:
            edge = EdgeClient(client, spool, fleet_token="fleet", driver_token="driver")
            assert await edge.synchronize() == 0
            assert spool.cached().state.route.route_id == "madurai"
            link.offline = True
            local = None
            for seconds in range(5, 31, 5):
                rig.now = NOW + timedelta(seconds=seconds)
                location = GeoLocation(latitude=10.34, longitude=77.985 + seconds / 100_000,
                                       speed_kmh=45, heading_deg=90)
                local = edge.observe(TelemetryTick(
                    vehicle_id=profile.vehicle_id, timestamp=rig.now, location=location,
                    fuel_level_liters=90, estimated_range_km=250,
                ))
                with pytest.raises(httpx.ConnectError):
                    await edge.synchronize()
            assert local["off_route"] and spool.count() == 6
            spool.close()
            spool = EdgeSpool(spool_path, profile.vehicle_id)
            edge = EdgeClient(client, spool, fleet_token="fleet", driver_token="driver")
            link.offline, link.lose_ack = False, True
            with pytest.raises(httpx.ReadTimeout):
                await edge.synchronize()
            assert spool.count() == 6
            assert await edge.synchronize() == 6 and spool.count() == 0
        accepts = [event for event in rig.app.state.bus.published_events if isinstance(event, TelemetryAccepted)]
        assert [event.replay for event in accepts] == [True] * 5 + [False]
        assert [event.tick.timestamp for event in accepts] == sorted(event.tick.timestamp for event in accepts)
        view = (await rig.client.get(f"/driver/{profile.vehicle_id}/navigation", headers=DRIVER)).json()
        assert not view["alerts"] and not view["confirmed_deviation"]
    finally:
        spool.close()
        await rig.close()


async def test_uncertain_booking_survives_retry_race_and_closes_after_verified_motion(tmp_path):
    class Provider:
        def __init__(self):
            self.logical = set()
            self.calls = []

        async def book(self, booking_id, resource_id, option):
            self.logical.add((booking_id, resource_id))
            self.calls.append(booking_id)
            if len(self.calls) == 1:
                raise httpx.ReadTimeout("remote accepted, response lost")

        async def cancel(self, booking_id, resource_id):
            return True

    provider = Provider()
    scenario = TelemetrySimulator.diesel_dry_van_dindigul(NOW)
    profile = scenario.profile.model_copy(update={"delivery_deadline": NOW + timedelta(minutes=90)})
    rig = Rig(tmp_path, gateway=provider, registry=MemoryRegistry(corridor_providers()))
    try:
        assert (await rig.client.put(f"/profiles/{profile.vehicle_id}", headers=FLEET,
                                     json=profile.model_dump(mode="json"))).is_success
        stopped = scenario.ticks[1].model_copy(update={"timestamp": NOW, "remaining_transit_minutes": 45})
        assert (await rig.client.post("/telemetry", headers=FLEET,
                                     json=stopped.model_dump(mode="json", exclude_unset=True))).is_success
        case, = rig.incidents.list_open_incidents(profile.vehicle_id)
        root = f"/incidents/{case.incident_id}"
        inspection = (await rig.client.get(root + "/plans", headers=DISPATCH)).json()
        plan = inspection["planning"]["recommendation"]
        assert plan["workflow_type"] == "ROADSIDE_REPAIR"
        responses = await asyncio.gather(*(rig.client.post(
            root + "/approve-plan", headers=DISPATCH, json={"plan_id": plan["plan_id"]},
        ) for _ in range(4)))
        assert all(response.is_success for response in responses)
        first = responses[0].json()
        assert all(response.json()["saga_id"] == first["saga_id"] for response in responses)
        assert len(await rig.locks.active(NOW)) == 1
        failed, = (await rig.client.get("/dispatcher/webhook-dead-letters", headers=DISPATCH)).json()
        assert failed["state"] == "failed" and failed["attempts"] == 1
        with rig.observer.activate():
            await rig.app.state.recovery.watch()
        assert len(set(provider.calls)) == len(provider.logical) == 1 and len(provider.calls) == 2
        assert not rig.journal.dead_letters()
        booking, = first["bookings"]
        for signal in ("ACCEPTED", "REPAIR_COMPLETE"):
            result = await rig.client.post(root + "/provider-events", headers=PROVIDER, json={
                "event_id": signal, "signal": signal, "booking_id": booking["booking_id"],
                "resource_id": booking["resource_id"], "evidence_ref": f"verified-{signal}",
            })
            assert result.is_success, result.text
        rig.now += timedelta(seconds=15)
        moving = scenario.ticks[0].model_copy(update={"timestamp": rig.now, "engine_dtc_codes": []})
        assert (await rig.client.post("/telemetry", headers=FLEET,
                                     json=moving.model_dump(mode="json", exclude_unset=True))).is_success
        assert (await rig.client.get(root + "/plans", headers=DISPATCH)).json()["execution"]["state"] == "CLOSED"
        assert not await rig.locks.active(rig.now)
        assert {"lease.acquire", "dispatcher.approve_recovery", "booking.send", "lease.release"} <= {
            span.name for span in rig.exporter.get_finished_spans()
        }
    finally:
        await rig.close()


async def test_actual_reefer_trend_contention_cancel_backup_and_two_workstream_closure(tmp_path):
    class Provider:
        def __init__(self):
            self.confirmed = {}
            self.cancelled = set()

        async def book(self, booking_id, resource_id, option):
            assert resource_id not in self.confirmed.values()
            self.confirmed[booking_id] = resource_id

        async def cancel(self, booking_id, resource_id):
            self.cancelled.add(booking_id)
            self.confirmed.pop(booking_id, None)
            return True

    resources = {p.resource_id: p for p in corridor_providers()}
    fast = {"latitude": ORIGIN.latitude, "longitude": ORIGIN.longitude, "duration_min": 2}
    tow = resources["dindigul-flatbed"].model_copy(update=fast)
    primary = resources["dindigul-reefer"].model_copy(update=fast)
    backup = primary.model_copy(update={"resource_id": "reefer-backup", "estimated_cost_inr": 30_000})
    gateway = Provider()
    rig = Rig(
        tmp_path, gateway=gateway, registry=MemoryRegistry([tow, primary, backup]),
        default_policy=MonitoringPolicy(telemetry_max_age_seconds=600), routing=CorridorRouting(dispatch_minutes=0),
    )
    scenario = TelemetrySimulator.reefer_cooling_loss_with_tamper(NOW)

    async def detect(suffix, duration):
        profile = scenario.profile.model_copy(update={
            "vehicle_id": f"reefer-{suffix}", "profile_id": f"trip-reefer-{suffix}",
        })
        assert (await rig.client.put(f"/profiles/{profile.vehicle_id}", headers=FLEET,
                                     json=profile.model_dump(mode="json"))).is_success
        for stamp, temperature in ((NOW - timedelta(minutes=duration), -19), (NOW, -17)):
            tick = TelemetryTick(
                vehicle_id=profile.vehicle_id, timestamp=stamp, location=ORIGIN,
                cargo_temp_c=temperature, reefer_fault_codes=["RF_COMP_TRIP"], door_tamper_alarm=temperature == -17,
            )
            assert (await rig.client.post("/telemetry", headers=FLEET, json=tick.model_dump(
                mode="json", exclude_unset=True,
            ))).is_success
        return next(incident.incident_id for incident in rig.incidents.list_open_incidents(profile.vehicle_id)
                    if incident.incident_domain == IncidentDomain.CARGO_THERMAL_FAULT)

    async def callback(root, booking, signal):
        return await rig.client.post(root + "/provider-events", headers=PROVIDER, json={
            "event_id": f"{booking['booking_id']}:{signal}", "booking_id": booking["booking_id"],
            "resource_id": booking["resource_id"], "signal": signal, "evidence_ref": f"proof-{signal}",
        })

    try:
        first, second = await asyncio.gather(detect("tight", 8), detect("relaxed", 9))
        roots = [f"/incidents/{incident}" for incident in (first, second)]
        initial, other = [(await rig.client.get(root + "/plans", headers=DISPATCH)).json() for root in roots]
        assert initial["risk"]["time_to_breach_min"] == pytest.approx(8)
        assert "FLEET_RESOURCE_CONTENTION" in other["planning"]["escalation"]["violated_constraints"]
        plan = initial["planning"]["recommendation"]
        alternate, = initial["planning"]["alternatives"]
        approval = await rig.client.post(roots[0] + "/approve-plan", headers=DISPATCH, json={
            "plan_id": plan["plan_id"], "approved_backup_plan_ids": [alternate["plan_id"]],
        })
        assert approval.is_success, approval.text
        primary_saga = approval.json()
        cancelled = next(booking for booking in primary_saga["bookings"] if booking["resource_id"] == primary.resource_id)
        gateway.confirmed.pop(cancelled["booking_id"])
        assert (await callback(roots[0], cancelled, "CANCELLED")).is_success
        replacement = (await rig.client.get(roots[0] + "/plans", headers=DISPATCH)).json()["execution"]
        assert replacement["saga_id"] != primary_saga["saga_id"] and replacement["plan_id"] == alternate["plan_id"]
        bookings = {b["resource_id"]: b for b in replacement["bookings"]}
        assert set(bookings) == {tow.resource_id, backup.resource_id}
        active = await rig.locks.active(NOW)
        assert len(active) == 2 and {lease.provider_resource_id for lease in active} == set(bookings)
        for booking in bookings.values():
            assert (await callback(roots[0], booking, "ACCEPTED")).is_success
        for signal in ("TOW_PICKED_UP", "TOW_DROPPED_OFF"):
            assert (await callback(roots[0], bookings[tow.resource_id], signal)).is_success
        assert rig.incidents.get_incident(first).closed_at is None
        for signal in ("CARGO_HANDOVER", "CARGO_DELIVERED"):
            assert (await callback(roots[0], bookings[backup.resource_id], signal)).is_success
        assert rig.incidents.get_incident(first).closed_at is not None
        assert rig.incidents.get_incident(second).closed_at is None
        assert not await rig.locks.active(NOW)
    finally:
        await rig.close()


async def test_bev_range_drop_recovers_through_compatible_flatbed(tmp_path):
    class Provider:
        async def book(self, booking_id, resource_id, option):
            assert resource_id == "dindigul-flatbed"

        async def cancel(self, booking_id, resource_id):
            return True

    scenario = TelemetrySimulator.bev_range_drop(NOW)
    profile = scenario.profile
    lookup = ConfiguredCorridorLookup({profile.vehicle_id: [CorridorCharger(
        charger_id="far-ccs", connectors={"CCS2"}, route_distance_km=40,
    )]})
    resources = [p for p in corridor_providers() if p.resource_id in ("dindigul-flatbed", "vadipatti-underlift")]
    rig = Rig(tmp_path, gateway=Provider(), chargers=lookup, registry=MemoryRegistry(resources))
    try:
        assert (await rig.client.put(f"/profiles/{profile.vehicle_id}", headers=FLEET,
                                     json=profile.model_dump(mode="json"))).is_success
        before = scenario.ticks[0].model_copy(update={"timestamp": NOW - timedelta(seconds=10), "location": ORIGIN})
        low = scenario.ticks[1].model_copy(update={
            "timestamp": NOW, "location": ORIGIN, "engine_dtc_codes": [], "bms_fault_codes": [],
        })
        for tick in (before, low):
            assert (await rig.client.post("/telemetry", headers=FLEET, json=tick.model_dump(
                mode="json", exclude_unset=True,
            ))).is_success
        assert {item.incident_domain for item in rig.incidents.list_open_incidents(profile.vehicle_id)} == {
            IncidentDomain.ENERGY_RANGE_RISK,
        }
        case, = rig.incidents.list_open_incidents(profile.vehicle_id)
        root = f"/incidents/{case.incident_id}"
        inspection = (await rig.client.get(root + "/plans", headers=DISPATCH)).json()
        assert "STRANDING_RISK" in inspection["risk"]["reason_codes"]
        plan = inspection["planning"]["recommendation"]
        assert plan["workflow_type"] == "TOW_ONLY" and plan["assigned_resource_ids"] == ["dindigul-flatbed"]
        execution = await rig.client.post(root + "/approve-plan", headers=DISPATCH, json={"plan_id": plan["plan_id"]})
        assert execution.is_success, execution.text
        booking, = execution.json()["bookings"]
        for signal in ("ACCEPTED", "TOW_PICKED_UP", "TOW_DROPPED_OFF", "LOAD_HANDOFF"):
            result = await rig.client.post(root + "/provider-events", headers=PROVIDER, json={
                "event_id": signal, "booking_id": booking["booking_id"], "resource_id": booking["resource_id"],
                "signal": signal, "evidence_ref": f"verified-{signal}",
            })
            assert result.is_success, result.text
        assert rig.incidents.get_incident(case.incident_id).closed_at is not None
        assert not await rig.locks.active(NOW)
    finally:
        await rig.close()
