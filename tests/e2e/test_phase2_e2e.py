"""Loop A recovery acceptance through FastAPI and typed Phase 1 risk events."""

import asyncio
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from langgraph.checkpoint.memory import InMemorySaver
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

pytest.importorskip("ortools")

from haulowl.infra.event_bus import InMemoryEventBus
from haulowl.infra.incident_store import SQLiteIncidentStore
from haulowl.infra.lock_manager import SQLiteResourceLockManager
from haulowl.phase2.api import create_app
from haulowl.phase2.discovery import MemoryRegistry
from haulowl.phase2.seed import fixture
from haulowl.schemas.events import RiskUpdated
from haulowl.schemas.incident import IncidentDomain as Domain, ResourceCategory as Category
from haulowl.schemas.incident import RiskAssessment
from haulowl.simulators.telemetry_simulator import TelemetrySimulator

NOW = datetime(2026, 12, 9, 9, tzinfo=timezone.utc)
DISPATCHER = {"Authorization": "Bearer dispatcher-test"}
GATEWAY = {"Authorization": "Bearer gateway-test"}
DRY = TelemetrySimulator.diesel_dry_van_dindigul(NOW)
REEFER = TelemetrySimulator.reefer_cooling_loss_with_tamper(NOW)
BEV = TelemetrySimulator.bev_range_drop(NOW)
PLACE = (10.3673, 77.9803)


class BookingFixture:
    def __init__(self):
        self.sent = {}
        self.cancelled = set()
        self.confirm_cancellation = True

    async def book(self, booking_id, resource_id, option):
        self.sent[booking_id] = resource_id

    async def cancel(self, booking_id, resource_id):
        if self.confirm_cancellation:
            self.cancelled.add(booking_id)
        return self.confirm_cancellation


class RoutingFixture:
    async def eta(self, provider, incident, profile):
        return provider.eta_minutes


def provider(key, category, eta=4, service=8, cost=100, **fields):
    return fixture(key, category, *PLACE, cost, service, **fields).model_copy(update={"eta_minutes": eta})


def mechanic(key="mechanic", **kwargs):
    return provider(key, Category.MECHANIC, powertrains={"DIESEL"}, **kwargs)


def tow(key="tow", *, ev=True, weight=35000, **kwargs):
    from haulowl.phase2.seed import CORRIDOR_LIMITS

    return provider(
        key, Category.TOW_TRUCK, supports_ev_flatbed=ev, rated_gvw_kg=weight,
        max_towed_axles=5, max_vehicle_dimensions=CORRIDOR_LIMITS, **kwargs,
    )


def reefer(key="replacement"):
    return provider(
        key, Category.REPLACEMENT_TRUCK, eta=4, service=4, cost=210,
        available_capacity_kg=16000, body_types={"REEFER"}, cargo_categories={"FROZEN_FOOD"},
        temperature_setpoint_c=-20,
    )


def staging_assets():
    return [
        provider("van", Category.TRANSFER_VEHICLE, eta=10, service=6, available_capacity_kg=13000,
                 cargo_categories={"FROZEN_FOOD"}, temperature_setpoint_c=-20),
        provider("storage", Category.COLD_STORAGE, eta=6, service=4, available_capacity_kg=18000,
                 cargo_categories={"FROZEN_FOOD"}, temperature_setpoint_c=-20),
    ]


class Harness:
    def __init__(self):
        self.now = NOW
        self.store = SQLiteIncidentStore()
        self.locks = SQLiteResourceLockManager()
        self.bus = InMemoryEventBus()
        self.gateway = BookingFixture()

    def setup(self, resources):
        self.app = create_app(
            incidents=self.store, bus=self.bus, clock=lambda: self.now, registry=MemoryRegistry(resources),
            routing=RoutingFixture(), locks=self.locks, gateway=self.gateway, checkpointer=InMemorySaver(),
            dispatcher_token="dispatcher-test", provider_token="gateway-test", acceptance_seconds=30,
        )
        self.service = self.app.state.recovery

    async def create_case(self, profile, *, suffix="", domain=Domain.MECHANICAL_BREAKDOWN, **risk):
        if suffix:
            profile = profile.model_copy(update={
                "vehicle_id": profile.vehicle_id + suffix, "profile_id": profile.profile_id + suffix,
            })
        self.store.save_profile(profile)
        incident, _ = self.store.open_or_correlate_incident(
            vehicle_id=profile.vehicle_id, incident_domain=domain, summary="Test incident",
            latitude=PLACE[0], longitude=PLACE[1], timestamp=self.now,
        )
        await self.risk(incident, **risk)
        return incident.incident_id

    async def risk(self, incident, **kwargs):
        assessment = RiskAssessment(
            incident_id=incident.incident_id, vehicle_id=incident.vehicle_id, incident_domain=incident.incident_domain,
            assessed_at=self.now, urgency_tier="HIGH", risk_score=75, reason_codes=["TEST"], **kwargs,
        )
        await self.bus.publish(RiskUpdated(
            event_id=uuid4().hex, incident_id=incident.incident_id, vehicle_id=incident.vehicle_id,
            emitted_at=self.now, assessment=assessment,
        ))

    async def inspect(self, incident):
        response = await self.client.get(f"/incidents/{incident}/plans", headers=DISPATCHER)
        assert response.status_code == 200, response.text
        return response.json()

    async def approve(self, incident, *, authorize_backups=False):
        plan = (await self.inspect(incident))["planning"]
        result = await self.client.post(
            f"/incidents/{incident}/approve-plan", headers=DISPATCHER,
            json={
                "plan_id": plan["recommendation"]["plan_id"],
                "approved_backup_plan_ids": [item["plan_id"] for item in plan["alternatives"]] if authorize_backups else [],
            },
        )
        assert result.status_code == 200, result.text
        return result.json()

    async def callback(self, incident, booking, signal, *, status=200, **override):
        payload = {
            "booking_id": booking["booking_id"], "resource_id": booking["resource_id"],
            "event_id": uuid4().hex, "signal": signal, "evidence_ref": "provider-receipt",
        } | override
        result = await self.client.post(f"/incidents/{incident}/provider-events", headers=GATEWAY, json=payload)
        assert result.status_code == status, result.text
        return result.json()

    async def accept(self, incident, state):
        for booking in state["bookings"]:
            await self.callback(incident, booking, "ACCEPTED")


@pytest.fixture
async def flow():
    harness = Harness()
    yield harness
    harness.store.close()
    harness.locks.close()


async def test_fleet_contention_allocates_reefer_to_tighter_incident(flow):
    flow.setup([tow("tow-a"), tow("tow-b"), reefer(), *staging_assets()])
    async with AsyncClient(transport=ASGITransport(app=flow.app), base_url="http://test") as flow.client:
        tight, relaxed = await asyncio.gather(
            flow.create_case(REEFER.profile, suffix="-tight", time_to_breach_min=12, deadline_slack_min=60),
            flow.create_case(REEFER.profile, suffix="-relaxed", time_to_breach_min=28, deadline_slack_min=90),
        )
        first = (await flow.inspect(tight))["planning"]["recommendation"]
        second = (await flow.inspect(relaxed))["planning"]["recommendation"]
        assert "replacement" in first["assigned_resource_ids"]
        assert {"van", "storage"} <= set(second["assigned_resource_ids"])
        assert not set(first["assigned_resource_ids"]).intersection(second["assigned_resource_ids"])
        assert first["cargo_safe_minutes"] < 12
        assert second["cargo_safe_minutes"] < 28
        assert not flow.gateway.sent


async def test_dry_roadside_full_event_chain_and_post_repair_gps(flow):
    flow.setup([mechanic(), tow(cost=300)])
    profile = DRY.profile.model_copy(update={"delivery_deadline": NOW + timedelta(minutes=45)})
    tick = DRY.ticks[1].model_copy(update={
        "timestamp": NOW, "remaining_transit_minutes": 15,
    })
    async with AsyncClient(transport=ASGITransport(app=flow.app), base_url="http://test") as flow.client:
        assert (await flow.client.put(f"/profiles/{profile.vehicle_id}", json=profile.model_dump(mode="json"))).status_code == 200
        assert (await flow.client.post("/telemetry", json=tick.model_dump(mode="json", exclude_unset=True))).status_code == 200
        case, = flow.store.list_open_incidents()
        plan = (await flow.inspect(case.incident_id))["planning"]["recommendation"]
        assert plan["workflow_type"] == "ROADSIDE_REPAIR"
        assert plan["validated_against_sla_window"] and not plan["validated_against_cargo_ttb"]
        assert plan["deadline_margin_min"] == 18
        unauthorized = await flow.client.post(
            f"/incidents/{case.incident_id}/approve-plan", json={"plan_id": plan["plan_id"]},
        )
        assert unauthorized.status_code == 401
        state = await flow.approve(case.incident_id)
        assert state["state"] == "AWAITING_ACCEPTANCE"
        booking, = state["bookings"]
        assert "owner_token" not in booking
        await flow.accept(case.incident_id, state)
        await flow.callback(case.incident_id, booking, "REPAIR_COMPLETE")
        flow.now += timedelta(seconds=10)
        stationary = tick.model_copy(update={"timestamp": flow.now, "ignition_on": True})
        assert (await flow.client.post("/telemetry", json=stationary.model_dump(mode="json"))).status_code == 200
        assert flow.store.get_incident(case.incident_id).closed_at is None
        flow.now += timedelta(seconds=10)
        moving = DRY.ticks[0].model_copy(update={"timestamp": flow.now, "engine_dtc_codes": []})
        assert (await flow.client.post("/telemetry", json=moving.model_dump(mode="json", exclude_unset=True))).status_code == 200
        assert (await flow.inspect(case.incident_id))["execution"]["state"] == "CLOSED"
        assert not await flow.locks.active(flow.now)
        assert not flow.bus.dead_letters


@pytest.mark.parametrize("cargo_first", [True, False])
async def test_tow_and_transfer_has_two_verified_workstreams(flow, cargo_first):
    flow.setup([tow(), reefer()])
    async with AsyncClient(transport=ASGITransport(app=flow.app), base_url="http://test") as flow.client:
        incident = await flow.create_case(REEFER.profile, time_to_breach_min=20, deadline_slack_min=90)
        sibling = await flow.create_case(REEFER.profile, domain=Domain.SECURITY_TAMPER)
        state = await flow.approve(incident)
        await flow.accept(incident, state)
        bookings = {item["resource_id"]: item for item in state["bookings"]}
        await flow.callback(incident, bookings["tow"], "TOW_DROPPED_OFF", status=409)
        await flow.callback(incident, bookings["replacement"], "CARGO_DELIVERED", status=409)
        workstreams = [
            (bookings["replacement"], ["CARGO_HANDOVER", "CARGO_DELIVERED"]),
            (bookings["tow"], ["TOW_PICKED_UP", "TOW_DROPPED_OFF"]),
        ]
        if not cargo_first:
            workstreams.reverse()
        for index, (booking, signals) in enumerate(workstreams):
            for signal in signals:
                await flow.callback(incident, booking, signal)
            assert (flow.store.get_incident(incident).closed_at is not None) == bool(index)
        assert flow.store.get_incident(sibling).closed_at is None
        assert not await flow.locks.active(flow.now)


async def test_tow_only_requires_pickup_dropoff_and_load_handoff(flow):
    flow.setup([tow()])
    async with AsyncClient(transport=ASGITransport(app=flow.app), base_url="http://test") as flow.client:
        incident = await flow.create_case(DRY.profile)
        state = await flow.approve(incident)
        await flow.accept(incident, state)
        booking, = state["bookings"]
        await flow.callback(incident, booking, "TOW_PICKED_UP")
        await flow.callback(incident, booking, "TOW_DROPPED_OFF")
        assert flow.store.get_incident(incident).closed_at is None
        await flow.callback(incident, booking, "LOAD_HANDOFF")
        assert flow.store.get_incident(incident).closed_at == flow.now


async def test_bev_flatbed_shortage_reports_exact_bottlenecks(flow):
    flow.setup([tow("underlift", ev=False), tow("too-small", weight=9000), tow("late", eta=68)])
    async with AsyncClient(transport=ASGITransport(app=flow.app), base_url="http://test") as flow.client:
        incident = await flow.create_case(BEV.profile, domain=Domain.ENERGY_RANGE_RISK, deadline_slack_min=30)
        planning = (await flow.inspect(incident))["planning"]
        assert planning["recommendation"] is None
        escalation = planning["escalation"]
        assert {
            "underlift: EV_TOW_COMPATIBILITY", "too-small: TOW_GVW_CAPACITY", "DELIVERY_SLA_WINDOW_EXCEEDED",
        } <= set(escalation["violated_constraints"])
        assert escalation["mitigation_options"]
        assert not flow.gateway.sent


async def test_mobile_charge_requires_compatible_connector_and_verified_motion(flow):
    flow.setup([
        provider("wrong", Category.MOBILE_EV_CHARGER, charger_connectors={"CHADEMO"}),
        provider("right", Category.MOBILE_EV_CHARGER, charger_connectors={"CCS2"}),
        tow(cost=300),
    ])
    async with AsyncClient(transport=ASGITransport(app=flow.app), base_url="http://test") as flow.client:
        incident = await flow.create_case(BEV.profile, domain=Domain.ENERGY_RANGE_RISK)
        saga = await flow.approve(incident)
        assert saga["workflow_type"] == "MOBILE_CHARGE"
        assert saga["option"]["assigned_resource_ids"] == ["right"]
        await flow.accept(incident, saga)
        await flow.callback(incident, saga["bookings"][0], "REPAIR_COMPLETE")
        assert flow.store.get_incident(incident).closed_at is None
        flow.now += timedelta(seconds=10)
        await flow.risk(flow.store.get_incident(incident), evidence={
            "gps_source": "recent", "gps_observed_at": flow.now.isoformat(), "ignition_on": True,
            "speed_kmh": 30, "latitude": PLACE[0] + 0.005, "longitude": PLACE[1],
        })
        assert flow.store.get_incident(incident).closed_at == flow.now


async def test_atomic_reservation_race_dispatches_only_approved_backup(flow, monkeypatch):
    flow.setup([tow("primary"), tow("backup", cost=400)])
    original = flow.locks.acquire
    winner = None

    async def racing_acquire(**kwargs):
        nonlocal winner
        if kwargs["provider_resource_id"] == "primary" and winner is None:
            winner = await original(**(kwargs | {"incident_id": "independent-winner", "owner_token": None}))
        return await original(**kwargs)

    monkeypatch.setattr(flow.locks, "acquire", racing_acquire)
    async with AsyncClient(transport=ASGITransport(app=flow.app), base_url="http://test") as flow.client:
        incident = await flow.create_case(DRY.profile)
        state = await flow.approve(incident, authorize_backups=True)
        assert state["option"]["assigned_resource_ids"] == ["backup"]
        assert set(flow.gateway.sent.values()) == {"backup"}
        assert {lease.incident_id for lease in await flow.locks.active(flow.now)} == {"independent-winner", incident}


@pytest.mark.parametrize("authorize", [True, False])
async def test_provider_cancellation_replans_with_explicit_backup_approval(flow, authorize):
    flow.setup([tow("primary"), tow("backup", cost=400)])
    async with AsyncClient(transport=ASGITransport(app=flow.app), base_url="http://test") as flow.client:
        incident = await flow.create_case(DRY.profile)
        first = await flow.approve(incident, authorize_backups=authorize)
        booking, = first["bookings"]
        reply = await flow.callback(incident, booking, "CANCELLED", event_id="cancel-1")
        repeated = await flow.callback(incident, booking, "CANCELLED", event_id="cancel-1")
        assert reply == repeated
        assert (reply["saga_id"] != first["saga_id"]) == authorize
        active = await flow.locks.active(flow.now)
        assert [lease.provider_resource_id for lease in active] == (["backup"] if authorize else [])
        inspected = await flow.inspect(incident)
        if authorize:
            assert inspected["execution"]["option"]["assigned_resource_ids"] == ["backup"]
        else:
            assert inspected["planning"]["recommendation"]["assigned_resource_ids"] == ["backup"]
            assert len(flow.gateway.sent) == 1


async def test_timeout_holds_unconfirmed_cancellation_then_releases(flow):
    flow.setup([tow()])
    flow.gateway.confirm_cancellation = False
    async with AsyncClient(transport=ASGITransport(app=flow.app), base_url="http://test") as flow.client:
        incident = await flow.create_case(DRY.profile)
        state = await flow.approve(incident)
        flow.now += timedelta(seconds=31)
        await flow.service.watch()
        assert (await flow.inspect(incident))["execution"]["state"] == "CANCELLATION_PENDING"
        assert await flow.locks.active(flow.now)
        flow.gateway.confirm_cancellation = True
        await flow.service.watch()
        result = (await flow.inspect(incident))["execution"]
        assert result["state"] == "REPLAN_REQUIRED"
        assert result["failure_reason"] == "PROVIDER_ACCEPTANCE_TIMEOUT"
        assert state["bookings"][0]["booking_id"] in flow.gateway.cancelled
        assert not await flow.locks.active(flow.now)


async def test_cargo_exact_breach_is_rejected_and_unknown_is_explicit(flow):
    flow.setup([tow(), reefer()])
    async with AsyncClient(transport=ASGITransport(app=flow.app), base_url="http://test") as flow.client:
        exact = await flow.create_case(REEFER.profile, time_to_breach_min=8)
        unknown = await flow.create_case(REEFER.profile, suffix="-unknown")
        assert "CARGO_BREACH_BEFORE_SAFE_HANDOVER" in (await flow.inspect(exact))["planning"]["escalation"]["violated_constraints"]
        assert "CARGO_TIME_TO_BREACH_UNKNOWN" in (await flow.inspect(unknown))["planning"]["escalation"]["violated_constraints"]


async def test_storage_intake_completes_cargo_workstream_after_handover(flow):
    flow.setup([tow(), *staging_assets()])
    async with AsyncClient(transport=ASGITransport(app=flow.app), base_url="http://test") as flow.client:
        incident = await flow.create_case(REEFER.profile, time_to_breach_min=24)
        saga = await flow.approve(incident)
        assert saga["option"]["work_orders"][-1]["service_after"] == "CARGO_HANDOVER"
        await flow.accept(incident, saga)
        bookings = {item["resource_id"]: item for item in saga["bookings"]}
        await flow.callback(incident, bookings["storage"], "STORAGE_INTAKE", status=409)
        await flow.callback(incident, bookings["van"], "CARGO_HANDOVER")
        await flow.callback(incident, bookings["tow"], "TOW_PICKED_UP")
        await flow.callback(incident, bookings["tow"], "TOW_DROPPED_OFF")
        assert flow.store.get_incident(incident).closed_at is None
        await flow.callback(incident, bookings["storage"], "STORAGE_INTAKE")
        assert flow.store.get_incident(incident).closed_at == flow.now


async def test_staging_rejects_storage_road_that_cannot_carry_loaded_van(flow):
    from haulowl.phase2.models import RouteLimits

    van, storage = staging_assets()
    storage = storage.model_copy(update={
        "road_access": RouteLimits(max_height_m=4.5, max_width_m=3.0, max_length_m=20, max_gvw_kg=18000),
    })
    flow.setup([tow(), van, storage])
    async with AsyncClient(transport=ASGITransport(app=flow.app), base_url="http://test") as flow.client:
        incident = await flow.create_case(REEFER.profile, time_to_breach_min=24)
        result = (await flow.inspect(incident))["planning"]
        assert result["recommendation"] is None
        assert "LOADED_TRANSFER_CANNOT_ACCESS_STORAGE" in result["escalation"]["violated_constraints"]


async def test_two_domains_for_one_vehicle_get_one_active_rescue(flow):
    flow.setup([tow("tow-a"), tow("tow-b"), reefer("reefer-a"), reefer("reefer-b")])
    async with AsyncClient(transport=ASGITransport(app=flow.app), base_url="http://test") as flow.client:
        tight = await flow.create_case(REEFER.profile, time_to_breach_min=12)
        other = await flow.create_case(REEFER.profile, domain=Domain.CARGO_THERMAL_FAULT, time_to_breach_min=24)
        assert (await flow.inspect(other))["planning"]["status"] == "NO_FEASIBLE_PLAN"
        await flow.approve(tight)
        result = (await flow.inspect(other))["planning"]
        assert result["escalation"]["violated_constraints"] == ["VEHICLE_HAS_ACTIVE_RESCUE"]
        assert len(flow.store.list_open_incidents(REEFER.profile.vehicle_id)) == 2


async def test_stale_quote_and_duplicate_approval(flow):
    flow.setup([tow()])
    registry = flow.service.discovery.registry
    async with AsyncClient(transport=ASGITransport(app=flow.app), base_url="http://test") as flow.client:
        case = await flow.create_case(DRY.profile)
        earlier = (await flow.inspect(case))["planning"]["recommendation"]
        registry.providers["tow"] = registry.providers["tow"].model_copy(update={"estimated_cost_inr": 200.0})
        result = await flow.client.post(
            f"/incidents/{case}/approve-plan", json={"plan_id": earlier["plan_id"]}, headers=DISPATCHER,
        )
        assert result.status_code == 409
        assert not flow.gateway.sent
        current = (await flow.inspect(case))["planning"]["recommendation"]["plan_id"]
        first, second = await asyncio.gather(*(
            flow.client.post(f"/incidents/{case}/approve-plan", json={"plan_id": current}, headers=DISPATCHER)
            for _ in range(2)
        ))
        assert first.status_code == second.status_code == 200
        assert first.json()["saga_id"] == second.json()["saga_id"]
        assert len(flow.gateway.sent) == 1


async def test_provider_delay_releases_primary_and_dispatches_approved_backup(flow):
    flow.setup([tow("primary"), tow("backup", cost=500)])
    async with AsyncClient(transport=ASGITransport(app=flow.app), base_url="http://test") as flow.client:
        incident = await flow.create_case(DRY.profile)
        saga = await flow.approve(incident, authorize_backups=True)
        await flow.accept(incident, saga)
        head, = saga["bookings"]
        await flow.callback(incident, head, "ETA_UPDATED", eta_minutes=90)
        current = (await flow.inspect(incident))["execution"]
        assert current["option"]["assigned_resource_ids"] == ["backup"]
        assert head["booking_id"] in flow.gateway.cancelled


async def test_durable_checkpointer_resumes_execution_after_restart(flow, tmp_path, monkeypatch):
    monkeypatch.setenv("HAULOWL_RESCUE_CHECKPOINT_PATH", str(tmp_path / "recovery.db"))

    def create():
        return create_app(
            incidents=flow.store, locks=flow.locks, gateway=flow.gateway, clock=lambda: flow.now,
            registry=MemoryRegistry([tow()]), routing=RoutingFixture(),
            dispatcher_token="dispatcher-test", provider_token="gateway-test",
        )

    app = create()
    flow.bus = app.state.bus
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as flow.client:
            incident = await flow.create_case(DRY.profile)
            first = await flow.approve(incident)
    app = create()
    async with app.router.lifespan_context(app):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as flow.client:
            restored = (await flow.inspect(incident))["execution"]
            assert restored["saga_id"] == first["saga_id"]
            await flow.accept(incident, restored)
            booking, = restored["bookings"]
            for signal in ("TOW_PICKED_UP", "TOW_DROPPED_OFF", "LOAD_HANDOFF"):
                await flow.callback(incident, booking, signal)
            assert (await flow.inspect(incident))["execution"]["state"] == "CLOSED"
            assert len(flow.gateway.sent) == 1


def test_dispatcher_websocket_streams_execution_and_requires_credentials():
    harness = Harness()
    harness.setup([mechanic()])
    try:
        with TestClient(harness.app) as client:
            profile = DRY.profile
            tick = DRY.ticks[1].model_copy(update={"timestamp": NOW})
            assert client.put(
                f"/profiles/{profile.vehicle_id}", json=profile.model_dump(mode="json"),
            ).status_code == 200
            assert client.post("/telemetry", json=tick.model_dump(mode="json", exclude_unset=True)).status_code == 200
            incident, = harness.store.list_open_incidents()
            root = f"/incidents/{incident.incident_id}"
            with pytest.raises(WebSocketDisconnect):
                with client.websocket_connect(f"{root}/plans/ws"):
                    pytest.fail("Unauthenticated websocket connected")
            with client.websocket_connect(f"{root}/plans/ws", headers=DISPATCHER) as socket:
                snapshot = socket.receive_json()
                plan = snapshot["planning"]["recommendation"]
                assert client.post(
                    f"{root}/approve-plan", headers=DISPATCHER, json={"plan_id": plan["plan_id"]},
                ).status_code == 200
                updated = socket.receive_json()
                assert updated["execution"]["state"] == "AWAITING_ACCEPTANCE"
    finally:
        harness.store.close()
        harness.locks.close()
