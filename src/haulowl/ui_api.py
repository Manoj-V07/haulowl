"""Operational dispatcher and driver APIs with real-time updates."""

from __future__ import annotations

import asyncio
import hmac
import json
import logging
import os
import re
import secrets
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from uuid import uuid4

from anyio import CancelScope
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, StrictBool

from haulowl.infra.driver_accounts import DriverAccounts, password_hash
from haulowl.infra.staff_access import StaffAccess
from haulowl.phase1.ingestion import TextSubmission
from haulowl.phase1.monitor import utcnow
from haulowl.phase2.api import authorized, dispatcher_socket_credentials
from haulowl.phase2.models import PlanInspection, Provider
from haulowl.phase2.seed import corridor_providers
from haulowl.phase3.corridor import RouteProjection
from haulowl.phase3.models import TripRoute
from haulowl.phase4.models import SafetyHazard
from haulowl.phase4.routing import active_polyline, bearing
from haulowl.phase4.safety import MemorySafetyFeed, PostGISSafetyFeed
from haulowl.policy.profile_policy import ProfilePolicy
from haulowl.routing_roads import snap_waypoints_to_road
from haulowl.phase2.discovery import distance_km
from haulowl.schemas.events import DomainEvent, GeoLocation, TelemetryTick
from haulowl.schemas.incident import IncidentDomain, IncidentStatus
from haulowl.simulators.telemetry_simulator import TelemetrySimulator

log = logging.getLogger(__name__)


AGENT_TOPOLOGY = [
    {
        "id": "agent-1",
        "number": 1,
        "name": "Vehicle Monitoring",
        "loop": "Loop A",
        "role": "Detects telemetry & voice/text anomalies and correlates incidents by (vehicle_id, incident_domain).",
        "subscriptions": ["TelemetryTick", "DriverReport", "LoopBRiskSignal"],
        "emits": ["IncidentOpened", "IncidentUpdated"],
        "operations": ["agent1.detect", "event.IncidentOpened", "event.IncidentUpdated"],
    },
    {
        "id": "agent-2",
        "number": 2,
        "name": "Risk Assessment",
        "loop": "Loop A",
        "role": "LangGraph risk evaluator scoring SLA slack, BEV charger reachability, and cargo thermal TTB.",
        "subscriptions": ["IncidentOpened", "IncidentUpdated"],
        "emits": ["RiskUpdated"],
        "operations": ["agent2.evaluate_risk", "agent2.energy_reachability", "agent2.thermal_projection", "event.RiskUpdated"],
    },
    {
        "id": "agent-3",
        "number": 3,
        "name": "Resource Discovery",
        "loop": "Loop A",
        "role": "PostGIS spatial discovery with hard GVW, axle, dimension, powertrain, and thermal compatibility filters.",
        "subscriptions": ["RiskUpdated"],
        "emits": [],
        "operations": ["agent3.discover_resources", "registry.recovery_query", "routing.recovery_eta"],
    },
    {
        "id": "agent-4",
        "number": 4,
        "name": "Alternative Logistics",
        "loop": "Loop A",
        "role": "Google OR-Tools CP-SAT multi-incident resource optimizer with TTB/SLA validation & NO_FEASIBLE_PLAN escalation.",
        "subscriptions": ["RiskUpdated"],
        "emits": ["RecoveryPlanningUpdated"],
        "operations": ["agent4.replan", "ortools.allocate_recovery", "event.RecoveryPlanningUpdated"],
    },
    {
        "id": "agent-5",
        "number": 5,
        "name": "Rescue Coordination",
        "loop": "Loop A",
        "role": "Stateful LangGraph saga acquiring atomic locks, dispatching webhooks, handling cancellations, and verifying dual-workstream closure.",
        "subscriptions": ["PlanApproved"],
        "emits": ["RescueExecutionUpdated"],
        "operations": ["dispatcher.approve_recovery", "agent5.dispatch_booking", "agent5.provider_update", "agent5.watch", "booking.send", "booking.cancel", "event.RescueExecutionUpdated"],
    },
    {
        "id": "agent-6",
        "number": 6,
        "name": "Fuel & Charging",
        "loop": "Loop B",
        "role": "Powertrain-aware diesel bunk & CCS2/MCS charger corridor reachability with safety reserve margins.",
        "subscriptions": ["TelemetryAccepted"],
        "emits": [],
        "operations": ["loop_b.stop_response", "poi.inventory"],
    },
    {
        "id": "agent-7",
        "number": 7,
        "name": "Food & Rest",
        "loop": "Loop B",
        "role": "Joint energy + dining + verified truck parking optimizer with review-complaint & split-stop decoupling.",
        "subscriptions": ["DriverStopRequest"],
        "emits": ["DriverWaypointsConfirmed"],
        "operations": ["driver.confirm_stop", "loop_b.speech_response", "event.DriverWaypointsConfirmed"],
    },
    {
        "id": "agent-8",
        "number": 8,
        "name": "Route Guidance",
        "loop": "Loop B",
        "role": "Valhalla map-matching with multi-sample hysteresis deviation confirmation and truck-legal return routing.",
        "subscriptions": ["DriverRouteAssigned", "DriverWaypointsConfirmed", "TelemetryAccepted"],
        "emits": ["LoopBRiskSignal"],
        "operations": ["agent8.map_match_and_track", "navigation.match", "navigation.truck_route", "navigation.truck_return", "routing.return_path"],
    },
    {
        "id": "agent-9",
        "number": 9,
        "name": "Route Safety Alert",
        "loop": "Loop B",
        "role": "Corridor hazard scanner for theft hotspots, crash blackspots, road closures, and Loop B -> Loop A risk escalation.",
        "subscriptions": ["TelemetryAccepted", "SafetyBatch"],
        "emits": ["LoopBRiskSignal"],
        "operations": ["traffic.fetch", "traffic.refresh"],
    },
]

AGENT_EDGES = [
    {"id": "e1-2", "source": "agent-1", "target": "agent-2", "label": "IncidentOpened / Updated"},
    {"id": "e2-3", "source": "agent-2", "target": "agent-3", "label": "RiskUpdated"},
    {"id": "e3-4", "source": "agent-3", "target": "agent-4", "label": "DiscoveryCatalog"},
    {"id": "e4-5", "source": "agent-4", "target": "agent-5", "label": "HITL PlanApproved"},
    {"id": "e5-3", "source": "agent-5", "target": "agent-3", "label": "Cancel / Replan"},
    {"id": "e6-7", "source": "agent-6", "target": "agent-7", "label": "EnergyCandidates"},
    {"id": "e7-8", "source": "agent-7", "target": "agent-8", "label": "DriverWaypointsConfirmed"},
    {"id": "e9-7", "source": "agent-9", "target": "agent-7", "label": "Theft Relocation"},
    {"id": "e9-8", "source": "agent-9", "target": "agent-8", "label": "Hazard Alert"},
    {"id": "e9-2", "source": "agent-9", "target": "agent-2", "label": "LoopBRiskSignal"},
    {"id": "e8-2", "source": "agent-8", "target": "agent-2", "label": "Deviation Escalation"},
    {"id": "e6-2", "source": "agent-6", "target": "agent-2", "label": "No Reachable Energy"},
]


class AuthVerifyRequest(BaseModel):
    token: str = Field(min_length=1, max_length=512)
    role_hint: Literal["dispatcher", "driver", "fleet_operator", "safety_provider"] | None = None
    vehicle_id: str | None = None


class StaffLogin(BaseModel):
    role: Literal["dispatcher", "fleet_operator"]
    username: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=1, max_length=512)


class StaffRegistration(BaseModel):
    role: Literal["dispatcher", "fleet_operator"]
    name: str = Field(min_length=1, max_length=100, pattern=r"\S")
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=8, max_length=128)


class SimulationRequest(BaseModel):
    scenario: Literal["all", "diesel_dry_van_dindigul", "bev_range_drop", "reefer_cooling_loss_with_tamper"] = "all"
    include_safety_hazards: bool = True
    assign_routes: bool = True


class RoadSnapRequest(BaseModel):
    waypoints: list[GeoLocation] = Field(min_length=2, max_length=50)


class DispatcherRouteAssignRequest(BaseModel):
    driver_username: str | None = Field(default=None, max_length=64)
    route_id: str = Field(min_length=1, max_length=128)
    origin: GeoLocation
    destination: GeoLocation
    waypoints: list[GeoLocation] = Field(default_factory=list, max_length=20)
    full_range_km: float | None = Field(default=None, gt=0)
    tank_capacity_liters: float | None = Field(default=None, gt=0)
    battery_capacity_kwh: float | None = Field(default=None, gt=0)
    max_detour_km: float = Field(default=10, ge=0, le=100)
    minimum_rest_minutes: int = Field(default=30, ge=0, le=1440)
    origin_label: str | None = Field(default=None, max_length=160)
    destination_label: str | None = Field(default=None, max_length=160)
    driver_notes: str | None = Field(default=None, max_length=1000)


class DriverAccountLogin(BaseModel):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=8, max_length=128)


class DriverRegistration(DriverAccountLogin):
    name: str = Field(min_length=1, max_length=100, pattern=r"\S")
    vehicle_id: str | None = Field(default=None, max_length=64)


class TransferNote(BaseModel):
    message: str = Field(min_length=1, max_length=500, pattern=r"\S")


class TripOfferDecision(BaseModel):
    accepted: StrictBool
    reason: str | None = Field(default=None, max_length=500)


def _format_indian_vehicle_reg(raw: str | None) -> str | None:
    if not raw:
        return None
    clean = re.sub(r"[^A-Z0-9]", "", raw.upper())
    if not clean:
        return None
    match = re.match(r"^([A-Z]{1,2})(\d{1,2})?([A-Z]{1,3})?(\d{1,4})?(.*)$", clean)
    if not match:
        return clean
    parts = [part for part in match.groups()[:4] if part]
    if match.group(5):
        parts.append(match.group(5))
    return "-".join(parts)


class DriverTripStartRequest(BaseModel):
    notes: str | None = Field(default=None, max_length=500)


class DriverTripCompleteRequest(BaseModel):
    completion_notes: str | None = Field(default=None, max_length=1000)
    pod_reference: str | None = Field(default=None, max_length=128)
    odometer_km: float | None = Field(default=None, ge=0)
    location: GeoLocation | None = None


class TripIssueReportRequest(BaseModel):
    text: str = Field(min_length=1, max_length=4000, pattern=r"\S")
    language: Literal["ta", "en"] = "en"
    reported_domain: IncidentDomain | None = None
    immobilized: bool | None = None
    roadside_hazard: bool | None = None
    location: GeoLocation | None = None


@dataclass
class RouteSimulation:
    trip_id: str
    polyline: list[GeoLocation]
    projection: RouteProjection
    distance_km: float = 0.0
    location: GeoLocation | None = None
    sampled_at: datetime | None = None
    status: Literal["MOVING", "PAUSED", "ARRIVED"] = "MOVING"


class DriverTelemetryUpdateRequest(BaseModel):
    location: GeoLocation
    ignition_on: bool | None = True
    fuel_level_liters: float | None = Field(default=None, ge=0)
    battery_soc_pct: float | None = Field(default=None, ge=0, le=100)
    estimated_range_km: float | None = Field(default=None, ge=0)
    cargo_temp_c: float | None = None


class DriverTokenRequest(BaseModel):
    token: str | None = Field(default=None, min_length=4, max_length=256)


class IncidentResolveRequest(BaseModel):
    notes: str | None = Field(default=None, max_length=500)


class TripCancelRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class TripCodeRequest(BaseModel):
    vehicle_id: str = Field(min_length=1, max_length=128)
    trip_code: str = Field(min_length=1, max_length=32)


def _trip_code(secret: str) -> str:
    return hmac.digest(bytes.fromhex(secret), b"trip-code", "sha256").hex()[:16].upper()


def _trip_session(secret: str) -> str:
    return "drv-trip-" + hmac.digest(bytes.fromhex(secret), b"trip-session", "sha256").hex()


def _serialize_policy(profile) -> dict[str, Any]:
    resolved = ProfilePolicy.resolve(profile)
    return {
        "profile_id": resolved.profile_id,
        "vehicle_id": resolved.vehicle_id,
        "required_telemetry": list(resolved.required_telemetry),
        "optional_telemetry": list(resolved.optional_telemetry),
        "active_risk_evaluators": list(resolved.active_risk_evaluators),
        "requires_cargo_ttb_check": resolved.requires_cargo_ttb_check,
        "requires_ev_flatbed_towing": resolved.requires_ev_flatbed_towing,
        "required_charger_connectors": [c.value for c in resolved.required_charger_connectors],
        "min_tow_capacity_kg": resolved.min_tow_capacity_kg,
        "max_vehicle_height_m": resolved.max_vehicle_height_m,
        "max_vehicle_length_m": resolved.max_vehicle_length_m,
        "has_hazmat_route_restrictions": resolved.has_hazmat_route_restrictions,
        "theft_sensitivity_high": resolved.theft_sensitivity_high,
    }


def _serialize_vehicle_state(state) -> dict[str, Any] | None:
    if state is None:
        return None
    readings = {}
    for key, (observed_at, value) in state.readings.items():
        readings[key] = {
            "value": value,
            "observed_at": observed_at.isoformat(),
        }
    return {
        "profile_id": state.profile_id,
        "last_tick": state.last_tick.isoformat() if state.last_tick else None,
        "gps": {
            "observed_at": state.gps[0].isoformat(),
            **state.gps[1].model_dump(mode="json"),
        } if state.gps else None,
        "readings": readings,
        "moving_at": state.moving_at.isoformat() if state.moving_at else None,
        "stopped_at": state.stopped_at.isoformat() if state.stopped_at else None,
    }


def _serialize_event(event) -> dict[str, Any]:
    return {
        "event_id": event.event_id,
        "event_type": event.event_type,
        "vehicle_id": event.vehicle_id,
        "incident_id": event.incident_id,
        "emitted_at": event.emitted_at.isoformat(),
        "payload": {
            k: v for k, v in event.payload.items()
            if k != "profile"
        },
    }


async def _list_all_providers(app) -> list[dict[str, Any]]:
    registry = getattr(app.state, "recovery_registry", None)
    if registry is None:
        return []
    if hasattr(registry, "providers"):
        return [p.model_dump(mode="json") for p in registry.providers.values()]
    if hasattr(registry, "dsn"):
        def _query():
            from psycopg import connect
            with connect(registry.dsn, client_encoding="UTF8") as conn:
                rows = conn.execute(
                    "SELECT specs || jsonb_build_object('available', available) FROM corridor_resources ORDER BY resource_id"
                ).fetchall()
            return [Provider.model_validate(r[0]).model_dump(mode="json") for r in rows]
        return await asyncio.to_thread(_query)
    return []


async def _list_all_pois(app) -> list[dict[str, Any]]:
    inventory = getattr(app.state, "corridor_inventory", None)
    inventory = getattr(inventory, "primary", inventory)
    if inventory is None:
        return []
    if hasattr(inventory, "pois"):
        return [poi.model_dump(mode="json") for poi in inventory.pois.values()]
    if hasattr(inventory, "dsn"):
        def _query():
            from psycopg import connect
            from haulowl.phase3.corridor import poi_adapter
            with connect(inventory.dsn, client_encoding="UTF8") as conn:
                rows = conn.execute(
                    "SELECT specs FROM driver_corridor_pois ORDER BY poi_id"
                ).fetchall()
            return [poi_adapter.validate_python(r[0]).model_dump(mode="json") for r in rows]
        return await asyncio.to_thread(_query)
    return []


async def _list_all_hazards(app, now: datetime) -> list[dict[str, Any]]:
    feed = getattr(app.state, "safety_feed", None)
    if feed is None:
        return []
    if isinstance(feed, MemorySafetyFeed):
        return [
            h.model_dump(mode="json")
            for h in feed.hazards.values()
            if h.expires_at > now
        ]
    if isinstance(feed, PostGISSafetyFeed):
        def _query():
            from psycopg import connect
            with connect(feed.dsn, client_encoding="UTF8") as conn:
                rows = conn.execute(
                    "SELECT specs FROM driver_safety_hazards WHERE expires_at > %s ORDER BY observed_at DESC",
                    (now,),
                ).fetchall()
            return [SafetyHazard.model_validate(r[0]).model_dump(mode="json") for r in rows]
        return await asyncio.to_thread(_query)
    return []


def register_ui_routes(app) -> None:
    """Attach operational UI endpoints and live event WebSockets."""
    router = APIRouter()
    accounts = DriverAccounts(app.state.incidents)
    staff = StaffAccess(accounts)
    app.state.staff_access = staff
    dispatch_lock = asyncio.Lock()
    sim_vehicles: dict[str, RouteSimulation] = {}
    sim_override = os.getenv("HAULOWL_LIVE_ROUTE_SIMULATION")
    simulation_enabled = sim_override == "1" if sim_override is not None else "PYTEST_CURRENT_TEST" not in os.environ
    if not hasattr(app.state, "simulated_vehicles"):
        app.state.simulated_vehicles = set()
    if not hasattr(app.state, "memory_trips"):
        app.state.memory_trips = {}

    async def _save_trip(trip: dict[str, Any]) -> dict[str, Any]:
        if hasattr(app.state.incidents, "save_trip"):
            return await asyncio.to_thread(app.state.incidents.save_trip, trip)
        vid = trip["vehicle_id"]
        trips = app.state.memory_trips.setdefault(vid, [])
        if trip["status"] in ("ASSIGNED", "IN_PROGRESS"):
            now_iso = utcnow().isoformat()
            for existing in trips:
                if existing["trip_id"] != trip["trip_id"] and existing["status"] in ("ASSIGNED", "IN_PROGRESS"):
                    existing["status"] = "CANCELLED"
                    existing["cancelled_at"] = now_iso
        idx = next((i for i, item in enumerate(trips) if item["trip_id"] == trip["trip_id"]), None)
        if idx is None:
            trips.insert(0, trip)
        else:
            trips[idx] = trip
        return trip

    async def _get_active_trip(vehicle_id: str) -> dict[str, Any] | None:
        if hasattr(app.state.incidents, "get_active_trip"):
            return await asyncio.to_thread(app.state.incidents.get_active_trip, vehicle_id)
        for trip in app.state.memory_trips.get(vehicle_id, []):
            if trip["status"] in ("ASSIGNED", "IN_PROGRESS"):
                return trip
        return None

    async def _list_trips(vehicle_id: str, limit: int = 20) -> list[dict[str, Any]]:
        if hasattr(app.state.incidents, "list_trips"):
            return await asyncio.to_thread(app.state.incidents.list_trips, vehicle_id, limit)
        return list(app.state.memory_trips.get(vehicle_id, []))[:limit]

    async def lock_trip_changes():
        async with dispatch_lock:
            yield

    async def _publish_trip_event(event_type: str, vehicle_id: str, trip: dict[str, Any]) -> None:
        await app.state.bus.publish(
            DomainEvent(
                event_id=str(uuid4()),
                event_type=event_type,
                vehicle_id=vehicle_id,
                emitted_at=utcnow(),
                payload={"trip": trip},
            )
        )

    # Persist routes and last known telemetry across server restarts (SQLite)
    async def _persist_route(event):
        if hasattr(app.state.incidents, "save_route_cache") and getattr(event, "vehicle_id", None):
            try:
                await asyncio.to_thread(
                    app.state.incidents.save_route_cache,
                    event.vehicle_id,
                    event.route.model_dump_json(),
                )
            except Exception:
                log.debug("route_cache_save_failed", exc_info=True)

    async def _persist_telemetry(event):
        if hasattr(app.state.incidents, "save_telemetry_cache") and getattr(event, "tick", None):
            try:
                vid = event.tick.vehicle_id
                vstate = app.state.monitoring.vehicles.get(vid)
                payload = _serialize_vehicle_state(vstate)
                if payload:
                    await asyncio.to_thread(
                        app.state.incidents.save_telemetry_cache,
                        vid,
                        json.dumps(payload),
                    )
            except Exception:
                log.debug("telemetry_cache_save_failed", exc_info=True)

    app.state.bus.subscribe("DriverRouteAssigned", _persist_route)
    app.state.bus.subscribe("TelemetryAccepted", _persist_telemetry)

    async def require_dispatcher(authorization: str | None = Header(default=None)):
        if not await app.state.dispatcher_access(authorization):
            raise HTTPException(401, "Dispatcher credentials required")

    async def require_fleet_staff(authorization: str | None = Header(default=None)):
        if authorized(authorization, app.state.dispatcher_token):
            return "dispatcher"
        if role := await staff.role_for(authorization):
            return role
        raise HTTPException(401, "Fleet or dispatcher credentials required")

    def staff_access_details(role, *, can_register_profiles=True):
        capabilities = {"can_view_fleet": True, "can_register_profiles": can_register_profiles}
        if role == "dispatcher":
            capabilities.update(
                can_approve_recovery=getattr(app.state.recovery.saga, "gateway", None) is not None,
                can_view_audit=hasattr(app.state, "journal"),
                can_run_simulation=True,
            )
        else:
            capabilities["can_ingest_telemetry"] = True
        return {"authenticated": True, "role": role, "vehicle_id": None, "capabilities": capabilities}

    def public_account(account):
        offer = account["offer"]
        data = {
            "username": account["username"],
            "name": account["name"],
            "offer": {key: value for key, value in offer.items() if key != "route_request"} if offer else None,
        }
        if account.get("vehicle_id"):
            data["vehicle_id"] = account["vehicle_id"]
        return data

    async def account_for_token(authorization):
        if authorization and authorization.startswith("Bearer drv-account-"):
            return await asyncio.to_thread(accounts.find, token=authorization[7:])
        return None

    async def require_account(authorization: str | None = Header(default=None)):
        account = await account_for_token(authorization)
        if account is None:
            raise HTTPException(401, "Driver account sign-in required")
        return account

    async def account_vehicle_access(vehicle_id, authorization):
        account = await account_for_token(authorization)
        offer = account["offer"] if account else None
        if not offer or offer["status"] != "ACCEPTED" or offer["vehicle_id"] != vehicle_id:
            return False
        trip = await _get_active_trip(vehicle_id)
        return bool(trip and trip["trip_id"] == offer["trip_id"])

    async def scoped_driver_access(vehicle_id, authorization):
        if authorization and authorization.startswith("Bearer drv-trip-"):
            trip = await _get_active_trip(vehicle_id)
            secret = await asyncio.to_thread(accounts.trip_secret, trip["trip_id"]) if trip else None
            return bool(secret and authorized(authorization, _trip_session(secret)))
        return await account_vehicle_access(vehicle_id, authorization)

    app.state.account_vehicle_access = scoped_driver_access

    @router.post("/api/auth/drivers/register", status_code=201)
    async def register_driver(body: DriverRegistration):
        username = body.username.lower()
        vehicle_id = _format_indian_vehicle_reg(body.vehicle_id)
        token = "drv-account-" + secrets.token_urlsafe(32)
        if not await asyncio.to_thread(accounts.register, username, body.name.strip(), body.password, token, vehicle_id):
            raise HTTPException(409, "That username is already registered")
        return {"token": token}

    @router.post("/api/auth/drivers/login")
    async def login_driver(body: DriverAccountLogin):
        username = body.username.lower()
        credentials = await asyncio.to_thread(accounts.credentials, username)
        salt = credentials["salt"] if credentials else "00" * 16
        candidate = await asyncio.to_thread(password_hash, body.password, salt)
        if credentials is None or not secrets.compare_digest(candidate, credentials["password_hash"]):
            raise HTTPException(401, "Invalid username or password")
        token = "drv-account-" + secrets.token_urlsafe(32)
        await asyncio.to_thread(accounts.set_session, username, token)
        return {"token": token}

    @router.post("/api/auth/drivers/logout", status_code=204)
    async def logout_driver(authorization: str | None = Header(default=None)):
        if authorization and authorization.startswith("Bearer drv-account-"):
            await asyncio.to_thread(accounts.revoke_session, authorization[7:])

    @router.get("/api/dispatcher/drivers", dependencies=[Depends(require_dispatcher)])
    async def list_driver_accounts():
        return [public_account(account) for account in await asyncio.to_thread(accounts.list)]

    async def transfer_board(incident, drivers):
        plan = app.state.recovery.plans.get(incident.incident_id)
        execution = await app.state.recovery.saga.get(incident.incident_id)
        selected = execution or (plan and plan.recommendation)
        if (incident.status == "CLOSED" or not selected or selected.workflow_type != "TOW_AND_TRANSFER"
                or incident.latitude is None or incident.longitude is None):
            return None
        board = {"incident_id": incident.incident_id, "vehicle_id": incident.vehicle_id,
                 "helpers": [], "assignment": None,
                 "notes": [event.payload["message"] for event in app.state.bus.published_events
                           if event.event_type == "TransferCoordinationNote" and event.incident_id == incident.incident_id][-20:]}
        reserved = set()
        for driver in drivers:
            offer = driver["offer"]
            if not offer:
                continue
            if offer["status"] in ("PENDING", "ACCEPTED") and offer.get("transfer_incident") == incident.incident_id:
                board["assignment"] = {"name": driver["name"], "vehicle_id": offer["vehicle_id"], "status": offer["status"]}
                return board
            if offer["status"] == "PENDING":
                reserved.add(offer["vehicle_id"])
        for driver in drivers:
            vid = driver.get("vehicle_id")
            if not vid or vid == incident.vehicle_id or vid in reserved:
                continue
            state = app.state.monitoring.vehicles.get(vid)
            if not state or not state.gps or utcnow() - state.gps[0] > timedelta(minutes=30):
                continue
            gps = state.gps[1]
            km = distance_km(incident.latitude, incident.longitude, gps.latitude, gps.longitude)
            if km > 50 or await _get_active_trip(vid):
                continue
            offer = driver["offer"]
            if offer and (offer["status"] == "PENDING" or
                          (offer["status"] == "ACCEPTED" and await _get_active_trip(offer["vehicle_id"]))):
                continue
            board["helpers"].append({"username": driver["username"], "name": driver["name"],
                                     "vehicle_id": vid, "distance_km": round(km, 1)})
        board["helpers"].sort(key=lambda helper: helper["distance_km"])
        return board

    async def current_transfer(incident_id):
        incident = await asyncio.to_thread(app.state.incidents.get_incident, incident_id)
        if not incident:
            raise HTTPException(404, "Incident was not found")
        drivers = await asyncio.to_thread(accounts.list)
        return incident, drivers, await transfer_board(incident, drivers)

    @router.get("/api/dispatcher/transfers/{incident_id}", dependencies=[Depends(require_dispatcher)])
    async def dispatcher_transfer(incident_id: str):
        _, _, board = await current_transfer(incident_id)
        return board

    @router.post("/api/dispatcher/transfer-notes/{incident_id}", dependencies=[Depends(require_dispatcher)])
    async def share_transfer_note(incident_id: str, body: TransferNote):
        incident, _, board = await current_transfer(incident_id)
        if not board:
            raise HTTPException(409, "The transfer request is no longer open")
        await app.state.bus.publish(DomainEvent(
            event_id=str(uuid4()), event_type="TransferCoordinationNote", incident_id=incident_id,
            vehicle_id=incident.vehicle_id, emitted_at=utcnow(), payload={"message": body.message.strip()},
        ))
        return {"shared": True}

    async def offer_transfer(incident_id, username):
        async with dispatch_lock:
            incident, drivers, board = await current_transfer(incident_id)
            helper = next((item for item in (board or {}).get("helpers", []) if item["username"] == username), None)
            if not helper:
                raise HTTPException(409, "This transfer or helper is no longer available")
            driver = next(item for item in drivers if item["username"] == username)
            vid = helper["vehicle_id"]
            pickup = GeoLocation(latitude=incident.latitude, longitude=incident.longitude)
            trip = await _get_active_trip(incident.vehicle_id)
            session = app.state.driver_stops.sessions.get(incident.vehicle_id)
            onward = session.route if trip and session and session.route.route_id == trip["route_id"] else None
            route = DispatcherRouteAssignRequest(
                route_id=f"TRANSFER-{uuid4().hex[:10]}", driver_username=username,
                origin=app.state.monitoring.vehicles[vid].gps[1],
                destination=onward.polyline[-1] if onward else pickup,
                waypoints=[pickup] if onward else [],
                origin_label=vid, destination_label=trip.get("destination_label") if onward else f"Pickup at {incident.vehicle_id}",
                driver_notes=f"Meet the driver of {incident.vehicle_id} for transfer assistance ({incident_id}).",
            )
            offer = {"trip_id": f"TRIP-{uuid4().hex[:10].upper()}", "vehicle_id": vid,
                     "origin_label": route.origin_label, "destination_label": route.destination_label,
                     "driver_notes": route.driver_notes, "driver_username": username, "transfer_incident": incident_id,
                     "created_at": utcnow().isoformat(), "status": "PENDING", "route_request": route.model_dump(mode="json")}
            if not await asyncio.to_thread(accounts.update_offer, username, driver["offer_json"], offer):
                raise HTTPException(409, "Driver availability changed")
            return {"trip_id": offer["trip_id"]}

    @router.post("/api/dispatcher/transfers/{incident_id}/{username}", dependencies=[Depends(require_dispatcher)])
    async def dispatch_transfer(incident_id: str, username: str):
        return await offer_transfer(incident_id, username)

    @router.post("/api/driver-account/transfers/{incident_id}")
    async def volunteer_transfer(incident_id: str, account=Depends(require_account)):
        return await offer_transfer(incident_id, account["username"])

    @router.get("/api/driver-account")
    async def driver_account(account=Depends(require_account)):
        data = public_account(account)
        offer = data["offer"]
        if offer and offer["status"] == "ACCEPTED":
            trip = await _get_active_trip(offer["vehicle_id"])
            data["can_open_trip"] = bool(trip and trip["trip_id"] == offer["trip_id"])

        username = account["username"]
        vehicle_ids: set[str] = set()
        if hasattr(app.state.incidents, "list_profiles"):
            profiles = await asyncio.to_thread(app.state.incidents.list_profiles)
            vehicle_ids.update(p.vehicle_id for p in profiles)
        vehicle_ids.update(app.state.memory_trips.keys())
        if offer:
            vehicle_ids.add(offer["vehicle_id"])

        trip_history: list[dict[str, Any]] = []
        seen_trip_ids: set[str] = set()
        for vid in sorted(vehicle_ids):
            for item in await _list_trips(vid, limit=50):
                tid = item.get("trip_id")
                if tid in seen_trip_ids:
                    continue
                if item.get("driver_username") == username or (offer and tid == offer.get("trip_id")):
                    seen_trip_ids.add(tid)
                    trip_history.append(item)

        trip_history.sort(
            key=lambda item: item.get("completed_at") or item.get("started_at") or item.get("assigned_at") or "",
            reverse=True,
        )

        notifications: list[dict[str, Any]] = []
        if offer:
            offer_titles = {
                "PENDING": "New Trip Offer from Dispatcher",
                "ACCEPTED": "Trip Offer Accepted",
                "DECLINED": "Trip Offer Declined",
            }
            offer_msg = f"{offer.get('origin_label', 'Origin')} → {offer.get('destination_label', 'Destination')} ({offer['vehicle_id']})"
            if offer["status"] == "DECLINED" and offer.get("decline_reason"):
                offer_msg += f" — Declined: {offer['decline_reason']}"
            notifications.append({
                "id": f"offer-{offer['trip_id']}",
                "kind": "trip_offer",
                "status": offer["status"],
                "trip_id": offer["trip_id"],
                "vehicle_id": offer["vehicle_id"],
                "origin_label": offer.get("origin_label"),
                "destination_label": offer.get("destination_label"),
                "driver_notes": offer.get("driver_notes"),
                "title": offer_titles.get(offer["status"], "Dispatcher Trip Update"),
                "message": offer_msg,
                "created_at": offer.get("created_at"),
            })

        driver_vehicles = {t.get("vehicle_id") for t in trip_history if t.get("vehicle_id")}
        if offer:
            driver_vehicles.add(offer["vehicle_id"])
        for ev in reversed(getattr(app.state.bus, "published_events", [])[-100:]):
            ev_vid = getattr(ev, "vehicle_id", None)
            if not ev_vid or ev_vid not in driver_vehicles:
                continue
            ev_type = getattr(ev, "event_type", "DomainEvent")
            if ev_type not in (
                "TripAssigned",
                "TripStarted",
                "TripCompleted",
                "IncidentOpened",
                "RiskUpdated",
                "RecoveryPlanningUpdated",
                "RescueExecutionUpdated",
                "DriverWaypointsConfirmed",
            ):
                continue
            notifications.append({
                "id": getattr(ev, "event_id", str(uuid4())),
                "kind": "dispatch_event",
                "event_type": ev_type,
                "vehicle_id": ev_vid,
                "title": ev_type,
                "message": f"{ev_type} for vehicle {ev_vid}",
                "created_at": getattr(ev, "emitted_at", utcnow()).isoformat(),
            })
            if len(notifications) >= 25:
                break

        data["nearby_transfers"] = []
        open_incidents = await asyncio.to_thread(app.state.incidents.list_incidents, None, False)
        if open_incidents:
            drivers = await asyncio.to_thread(accounts.list)
            for incident in open_incidents:
                board = await transfer_board(incident, drivers)
                if not board:
                    continue
                for helper in board["helpers"]:
                    if helper["username"] == username:
                        data["nearby_transfers"].append({"incident_id": incident.incident_id,
                            "vehicle_id": incident.vehicle_id, "distance_km": helper["distance_km"]})
        data["trip_history"] = trip_history
        data["notifications"] = notifications
        return data

    @router.post("/api/driver/trip-code/redeem")
    async def redeem_trip_code(body: TripCodeRequest, response: Response):
        vehicle_id = body.vehicle_id.strip().upper()
        code = "".join(body.trip_code.upper().replace("-", "").split())
        trip = await _get_active_trip(vehicle_id)
        secret = await asyncio.to_thread(accounts.trip_secret, trip["trip_id"]) if trip else None
        if not secret or not code.isascii() or not secrets.compare_digest(code, _trip_code(secret)):
            raise HTTPException(401, "Check the vehicle ID and trip code with your dispatcher.")
        response.headers["Cache-Control"] = "no-store"
        return {"vehicle_id": vehicle_id, "token": _trip_session(secret)}

    @router.get("/health")
    async def health():
        return {"status": "ok", "service": "haulowl"}

    @router.get("/api/auth/config")
    async def auth_config():
        driver_tokens = getattr(app.state, "driver_tokens", {}) or {}
        has_hybrid = hasattr(app.state, "hybrid_coordinator")
        default_backend = "mongodb" if has_hybrid else ("postgres" if os.getenv("HAULOWL_POSTGRES_DSN") else "sqlite")
        return {
            "dispatcher_configured": bool(app.state.dispatcher_token or "dispatcher" in staff.credentials),
            "fleet_ingest_token_required": bool(app.state.fleet_ingest_token or "fleet_operator" in staff.credentials),
            "driver_vehicles_count": len(driver_tokens),
            "enrolled_driver_vehicles": sorted(driver_tokens.keys()),
            "speech_available": getattr(app.state, "stop_synthesizer", None) is not None,
            "booking_gateway_configured": getattr(app.state.recovery.saga, "gateway", None) is not None,
            "journal_enabled": hasattr(app.state, "journal"),
            "storage_backend": os.getenv("HAULOWL_STORAGE_BACKEND", default_backend),
            "hybrid_sync_enabled": has_hybrid,
        }

    @router.post("/api/auth/register", status_code=201)
    async def register_staff(body: StaffRegistration, response: Response):
        session = await staff.register(body.role, body.username, body.name, body.password)
        if session is None:
            raise HTTPException(409, "That username is already registered for this role")
        token, expires_at = session
        response.headers["Cache-Control"] = "no-store"
        return {**staff_access_details(body.role), "token": token, "expires_at": expires_at}

    @router.post("/api/auth/login")
    async def login_staff(body: StaffLogin, response: Response):
        session = await staff.login(body.role, body.username, body.password)
        if session is None:
            raise HTTPException(401, "Invalid username or password for this role")
        token, expires_at = session
        response.headers["Cache-Control"] = "no-store"
        return {**staff_access_details(body.role), "token": token, "expires_at": expires_at}

    @router.post("/api/auth/logout", status_code=204)
    async def logout_staff(authorization: str | None = Header(default=None)):
        await staff.logout(authorization)

    @router.post("/api/auth/verify")
    async def verify_auth(body: AuthVerifyRequest):
        auth_header = f"Bearer {body.token}"
        disp = getattr(app.state, "dispatcher_token", None)
        fleet = getattr(app.state, "fleet_ingest_token", None)
        safety = getattr(app.state, "safety_token", None)
        driver_tokens: dict[str, str] = getattr(app.state, "driver_tokens", {}) or {}

        if (role := await staff.role_for(auth_header)) and body.role_hint in (None, role):
            return staff_access_details(role)

        if body.role_hint in (None, "dispatcher") and authorized(auth_header, disp):
            return staff_access_details(
                "dispatcher",
                can_register_profiles=(fleet is None and "fleet_operator" not in staff.credentials)
                or authorized(auth_header, fleet),
            )

        if body.role_hint in (None, "driver"):
            if body.vehicle_id:
                expected = driver_tokens.get(body.vehicle_id)
                if authorized(auth_header, expected) or await scoped_driver_access(body.vehicle_id, auth_header):
                    return {
                        "authenticated": True,
                        "role": "driver",
                        "vehicle_id": body.vehicle_id,
                        "capabilities": {
                            "can_view_fleet": False,
                            "can_approve_recovery": False,
                            "can_manage_driver_trip": True,
                        },
                    }
            else:
                for vid, expected in driver_tokens.items():
                    if authorized(auth_header, expected):
                        return {
                            "authenticated": True,
                            "role": "driver",
                            "vehicle_id": vid,
                            "capabilities": {
                                "can_view_fleet": False,
                                "can_approve_recovery": False,
                                "can_manage_driver_trip": True,
                            },
                        }

        if body.role_hint in (None, "fleet_operator") and fleet and authorized(auth_header, fleet):
            return {
                "authenticated": True,
                "role": "fleet_operator",
                "vehicle_id": None,
                "capabilities": {
                    "can_view_fleet": False,
                    "can_register_profiles": True,
                    "can_ingest_telemetry": True,
                },
            }

        if body.role_hint in (None, "safety_provider") and safety and authorized(auth_header, safety):
            return {
                "authenticated": True,
                "role": "safety_provider",
                "vehicle_id": None,
                "capabilities": {
                    "can_ingest_safety": True,
                },
            }

        raise HTTPException(401, "Invalid access token or vehicle identifier")

    async def _build_vehicle_record(profile, now: datetime) -> dict[str, Any]:
        vid = profile.vehicle_id
        monitoring = app.state.monitoring
        recovery = app.state.recovery
        stops_service = app.state.driver_stops
        nav_agent = app.state.navigation

        vstate = monitoring.vehicles.get(vid)
        serialized_telemetry = _serialize_vehicle_state(vstate)
        if serialized_telemetry is None and hasattr(app.state.incidents, "get_telemetry_cache"):
            cached_tel = await asyncio.to_thread(app.state.incidents.get_telemetry_cache, vid)
            if cached_tel:
                try:
                    serialized_telemetry = json.loads(cached_tel)
                except Exception:
                    serialized_telemetry = None

        session = stops_service.sessions.get(vid)
        nav_state = await nav_agent.store.get(vid)
        restored_route = None
        if session is None and nav_state is None and hasattr(app.state.incidents, "list_route_caches"):
            caches = await asyncio.to_thread(app.state.incidents.list_route_caches)
            if vid in caches:
                try:
                    restored_route = TripRoute.model_validate_json(caches[vid])
                    await stops_service.assign(vid, restored_route)
                except Exception:
                    restored_route = None

        open_incidents = await asyncio.to_thread(app.state.incidents.list_open_incidents, vid)

        # Fallback position from open incidents if no telemetry or route exists yet after an upgrade
        if serialized_telemetry is None:
            inc_with_loc = next(
                (i for i in open_incidents if i.latitude is not None and i.longitude is not None),
                None,
            )
            if inc_with_loc is not None:
                serialized_telemetry = {
                    "profile_id": profile.profile_id,
                    "last_tick": inc_with_loc.updated_at.isoformat(),
                    "gps": {
                        "observed_at": inc_with_loc.updated_at.isoformat(),
                        "latitude": inc_with_loc.latitude,
                        "longitude": inc_with_loc.longitude,
                        "speed_kmh": 0.0,
                        "heading_deg": 180.0,
                    },
                    "readings": {},
                    "moving_at": None,
                    "stopped_at": None,
                }

        temp_history = []
        policy_resolved = _serialize_policy(profile)
        if policy_resolved["requires_cargo_ttb_check"]:
            try:
                series = await app.state.temperatures.recent(
                    vid, profile.profile_id, now - timedelta(minutes=60), now,
                )
                temp_history = [{"timestamp": ts.isoformat(), "temp_c": val} for ts, val in series]
            except Exception:
                temp_history = []

        active_trip, recent_trips = await asyncio.gather(
            _get_active_trip(vid),
            _list_trips(vid, 10),
        )
        simulation = sim_vehicles.get(vid)
        if simulation and (not active_trip or simulation.trip_id != active_trip["trip_id"]):
            simulation = None
        if simulation and simulation.location and simulation.sampled_at and serialized_telemetry:
            serialized_telemetry["gps"] = {
                **simulation.location.model_dump(mode="json"),
                "observed_at": simulation.sampled_at.isoformat(),
            }
        route = session.route if session else (nav_state.route if nav_state else restored_route)

        return {
            "profile": profile.model_dump(mode="json"),
            "policy": policy_resolved,
            "simulated": vid in app.state.simulated_vehicles,
            "telemetry": serialized_telemetry,
            "temperature_history": temp_history,
            "route": route.model_dump(mode="json") if route else None,
            "active_trip": active_trip,
            "route_simulation_status": simulation.status if simulation else None,
            "route_simulation_path": (
                [point.model_dump(mode="json") for point in simulation.polyline]
                if simulation and (not route or simulation.polyline != route.polyline) else None
            ),
            "recent_trips": recent_trips,
            "stop_card": session.card.model_dump(mode="json") if session and session.card else None,
            "navigation": {
                **nav_agent.view(nav_state).model_dump(mode="json"),
                "route_progress_km": nav_state.route_progress_km,
                "last_sample_at": nav_state.last_sample_at.isoformat() if nav_state.last_sample_at else None,
                "last_match_at": nav_state.last_match_at.isoformat() if nav_state.last_match_at else None,
                "fixes": [f.model_dump(mode="json") for f in nav_state.fixes[-30:]],
            } if nav_state else None,
            "open_incidents": [
                {
                    **inc.model_dump(mode="json"),
                    "risk": recovery.risks[inc.incident_id].model_dump(mode="json")
                    if inc.incident_id in recovery.risks else None,
                }
                for inc in open_incidents
            ],
        }

    @router.get("/api/dispatcher/overview", dependencies=[Depends(require_dispatcher)])
    async def dispatcher_overview():
        now = utcnow()
        profiles = await asyncio.to_thread(app.state.incidents.list_profiles)
        all_incidents = await asyncio.to_thread(app.state.incidents.list_incidents, None, True)
        recovery = app.state.recovery

        vehicles = await asyncio.gather(*(_build_vehicle_record(p, now) for p in profiles))
        open_incidents = [i for i in all_incidents if i.status != IncidentStatus.CLOSED]
        closed_incidents = [i for i in all_incidents if i.status == IncidentStatus.CLOSED]

        executions = {}
        for inc in open_incidents:
            ex = await recovery.saga.get(inc.incident_id)
            if ex:
                executions[inc.incident_id] = recovery.public_execution(ex)

        pending_approvals = []
        active_recoveries = []
        no_feasible_plans = []
        for inc in open_incidents:
            iid = inc.incident_id
            plan = recovery.plans.get(iid)
            ex = executions.get(iid)
            risk = recovery.risks.get(iid)
            if ex and ex.get("state") not in ("CLOSED", "REPLAN_REQUIRED"):
                active_recoveries.append({
                    "incident": inc.model_dump(mode="json"),
                    "risk": risk.model_dump(mode="json") if risk else None,
                    "execution": ex,
                })
            elif plan and plan.recommendation:
                pending_approvals.append({
                    "incident": inc.model_dump(mode="json"),
                    "risk": risk.model_dump(mode="json") if risk else None,
                    "planning": plan.model_dump(mode="json"),
                })
            elif plan and plan.escalation:
                no_feasible_plans.append({
                    "incident": inc.model_dump(mode="json"),
                    "risk": risk.model_dump(mode="json") if risk else None,
                    "escalation": plan.escalation.model_dump(mode="json"),
                })

        active_vehicles = sum(
            1 for v in vehicles
            if v["telemetry"] and v["telemetry"]["gps"] and (v["telemetry"]["gps"].get("speed_kmh") or 0) > 0
        )
        active_trips = sum(1 for v in vehicles if v["route"] is not None)
        vehicles_at_risk = len({i.vehicle_id for i in open_incidents})

        journal_meta = None
        if hasattr(app.state, "journal"):
            try:
                count, digest = await asyncio.to_thread(app.state.journal.verify)
                journal_meta = {"records": count, "digest": digest, "verified": True}
            except ValueError:
                journal_meta = {"records": 0, "digest": None, "verified": False}

        return {
            "generated_at": now.isoformat(),
            "kpis": {
                "total_vehicles": len(vehicles),
                "active_vehicles": active_vehicles,
                "active_trips": active_trips,
                "vehicles_at_risk": vehicles_at_risk,
                "open_incidents": len(open_incidents),
                "ongoing_recoveries": len(active_recoveries),
                "resolved_incidents": len(closed_incidents),
                "pending_approvals": len(pending_approvals),
                "no_feasible_plans": len(no_feasible_plans),
            },
            "capabilities": {
                "booking_gateway_configured": getattr(recovery.saga, "gateway", None) is not None,
                "speech_available": getattr(app.state, "stop_synthesizer", None) is not None,
                "journal_enabled": hasattr(app.state, "journal"),
            },
            "vehicles": vehicles,
            "pending_approvals": pending_approvals,
            "active_recoveries": active_recoveries,
            "no_feasible_plans": no_feasible_plans,
            "recent_events": [_serialize_event(e) for e in reversed(app.state.bus.published_events[-30:])],
            "bus_dead_letters_count": len(app.state.bus.dead_letters),
            "journal_status": journal_meta,
        }

    @router.get("/api/dispatcher/vehicles", dependencies=[Depends(require_fleet_staff)])
    async def list_vehicles():
        now = utcnow()
        profiles = await asyncio.to_thread(app.state.incidents.list_profiles)
        return await asyncio.gather(*(_build_vehicle_record(p, now) for p in profiles))

    @router.get("/api/dispatcher/vehicles/{vehicle_id}", dependencies=[Depends(require_fleet_staff)])
    async def get_vehicle(vehicle_id: str):
        now = utcnow()
        profile = await asyncio.to_thread(app.state.incidents.get_profile, vehicle_id)
        if profile is None:
            raise HTTPException(404, "Vehicle profile was not found")
        record = await _build_vehicle_record(profile, now)
        all_incidents = await asyncio.to_thread(app.state.incidents.list_incidents, vehicle_id, True)
        record["incident_history"] = [i.model_dump(mode="json") for i in reversed(all_incidents)]
        return record

    @router.put("/api/dispatcher/vehicles/{vehicle_id}/route")
    async def dispatcher_assign_route(vehicle_id: str, body: DispatcherRouteAssignRequest, role=Depends(require_fleet_staff)):
        vehicle_id = vehicle_id.strip().upper()
        if body.driver_username and role != "dispatcher":
            raise HTTPException(403, "A dispatcher must assign a trip to a driver account")
        profile = await asyncio.to_thread(app.state.incidents.get_profile, vehicle_id)
        if profile is None:
            raise HTTPException(404, "Vehicle profile was not found")
        async with dispatch_lock:
            drivers = await asyncio.to_thread(accounts.list)
            active = await _get_active_trip(vehicle_id)
            for driver in drivers:
                offer = driver["offer"]
                if offer and offer["vehicle_id"] == vehicle_id and (
                    offer["status"] == "PENDING"
                    or (offer["status"] == "ACCEPTED" and active and active["trip_id"] == offer["trip_id"])
                ):
                    raise HTTPException(409, "This vehicle already has a driver trip offer or active driver trip")
            target_username = body.driver_username
            if not target_username:
                matched = next(
                    (item for item in drivers if (item.get("vehicle_id") or "").upper() == vehicle_id),
                    None,
                )
                if matched and role == "dispatcher":
                    target_username = matched["username"]
            if not target_username:
                return await _activate_route(vehicle_id, body)
            driver = next((item for item in drivers if item["username"] == target_username), None)
            if driver is None:
                raise HTTPException(404, "Driver account was not found")
            previous = driver["offer"]
            if previous and previous["status"] == "ACCEPTED":
                current = await _get_active_trip(previous["vehicle_id"])
                if current and current["trip_id"] == previous["trip_id"]:
                    raise HTTPException(409, "This driver already has an active trip")
            if previous and previous["status"] == "PENDING":
                raise HTTPException(409, "This driver already has a pending trip offer")
            if active and active["status"] == "IN_PROGRESS":
                raise HTTPException(409, "This vehicle already has a trip in progress")
            offer_route = body.model_copy(update={"driver_username": target_username})
            offer = {
                "trip_id": f"TRIP-{uuid4().hex[:10].upper()}",
                "vehicle_id": vehicle_id,
                "origin_label": body.origin_label or f"{body.origin.latitude:.3f}, {body.origin.longitude:.3f}",
                "destination_label": body.destination_label or f"{body.destination.latitude:.3f}, {body.destination.longitude:.3f}",
                "driver_notes": body.driver_notes,
                "driver_username": driver["username"],
                "created_at": utcnow().isoformat(),
                "status": "PENDING",
                "route_request": offer_route.model_dump(mode="json"),
            }
            if not await asyncio.to_thread(accounts.update_offer, driver["username"], driver["offer_json"], offer):
                raise HTTPException(409, "Driver assignment changed. Refresh and retry.")
            return {"offer": public_account({**driver, "offer": offer})["offer"]}

    @router.post("/api/driver-account/offers/{trip_id}/decision")
    async def decide_trip_offer(trip_id: str, body: TripOfferDecision, authorization: str | None = Header(default=None)):
        async with dispatch_lock:
            account = await require_account(authorization)
            offer = account["offer"]
            if not offer or offer["trip_id"] != trip_id:
                raise HTTPException(404, "Trip offer was not found")
            status = "ACCEPTED" if body.accepted else "DECLINED"
            if offer["status"] == status:
                return await driver_account(account)
            if offer["status"] != "PENDING":
                raise HTTPException(409, "This trip offer has already been answered")
            vehicle_id = offer["vehicle_id"]
            active = await _get_active_trip(vehicle_id)
            if not body.accepted and active and active["trip_id"] == trip_id:
                raise HTTPException(409, "This trip has already been activated. Retry accepting the offer.")
            if body.accepted:
                if offer.get("transfer_incident") and not (active and active["trip_id"] == trip_id):
                    _, _, board = await current_transfer(offer["transfer_incident"])
                    if not board or active:
                        raise HTTPException(409, "The transfer or vehicle is no longer available")
                if active and active["trip_id"] != trip_id and active["status"] == "IN_PROGRESS":
                    raise HTTPException(409, "This vehicle already has a trip in progress")
                if not active or active["trip_id"] != trip_id:
                    await _activate_route(vehicle_id, DispatcherRouteAssignRequest.model_validate(offer["route_request"]), trip_id)
            decline_reason = body.reason.strip() if (not body.accepted and body.reason and body.reason.strip()) else None
            offer = {**offer, "status": status, **({"decline_reason": decline_reason} if decline_reason else {})}
            if not await asyncio.to_thread(accounts.update_offer, account["username"], account["offer_json"], offer):
                raise HTTPException(409, "Trip offer changed. Refresh and retry.")
            if not body.accepted:
                await app.state.bus.publish(
                    DomainEvent(
                        event_id=str(uuid4()),
                        event_type="TripOfferDeclined",
                        vehicle_id=vehicle_id,
                        emitted_at=utcnow(),
                        payload={
                            "trip_id": trip_id,
                            "driver_username": account["username"],
                            "reason": decline_reason,
                        },
                    )
                )
            return await driver_account({**account, "offer": offer})

    async def _activate_route(vehicle_id, body, trip_id=None):
        raw_points = [body.origin, *body.waypoints, body.destination]
        snapped_poly, provider = await snap_waypoints_to_road(raw_points)
        route = TripRoute(
            route_id=body.route_id,
            polyline=snapped_poly,
            full_range_km=body.full_range_km,
            tank_capacity_liters=body.tank_capacity_liters,
            battery_capacity_kwh=body.battery_capacity_kwh,
            max_detour_km=body.max_detour_km,
            minimum_rest_minutes=body.minimum_rest_minutes,
        )
        assigned = await app.state.driver_stops.assign(vehicle_id, route)
        now_iso = utcnow().isoformat()
        trip = {
            "trip_id": trip_id or f"TRIP-{uuid4().hex[:10].upper()}",
            "vehicle_id": vehicle_id,
            "route_id": assigned.route_id,
            "origin_label": body.origin_label or f"{body.origin.latitude:.3f}, {body.origin.longitude:.3f}",
            "destination_label": body.destination_label or f"{body.destination.latitude:.3f}, {body.destination.longitude:.3f}",
            "driver_notes": body.driver_notes,
            "status": "ASSIGNED",
            "assigned_at": now_iso,
            "started_at": None,
            "completed_at": None,
            "completion_notes": None,
            "pod_reference": None,
            "odometer_km": None,
            "assigned_by": "dispatcher",
            "assigned_to_account": bool(body.driver_username),
            "driver_username": body.driver_username,
        }
        await _save_trip(trip)
        sim_vehicles.pop(vehicle_id, None)
        await _publish_trip_event("TripAssigned", vehicle_id, trip)
        return {
            "route": assigned.model_dump(mode="json"),
            "routing_provider": provider,
            "trip": trip,
        }

    @router.post("/api/dispatcher/vehicles/{vehicle_id}/trips/{trip_id}/code", dependencies=[Depends(require_dispatcher)])
    async def get_trip_code(vehicle_id: str, trip_id: str, response: Response):
        async with dispatch_lock:
            trip = await _get_active_trip(vehicle_id)
            if not trip or trip["trip_id"] != trip_id:
                raise HTTPException(409, "This trip is no longer active. Refresh and try again.")
            assigned_to_account = trip.get("assigned_to_account")
            if assigned_to_account is None:
                drivers = await asyncio.to_thread(accounts.list)
                assigned_to_account = any(driver["offer"] and driver["offer"]["trip_id"] == trip_id for driver in drivers)
            if assigned_to_account:
                raise HTTPException(409, "The assigned driver can open this trip from their account.")
            secret = await asyncio.to_thread(accounts.ensure_trip_secret, trip_id)
        code = _trip_code(secret)
        response.headers["Cache-Control"] = "no-store"
        return {"vehicle_id": vehicle_id, "trip_code": "-".join(code[i:i + 4] for i in range(0, len(code), 4))}

    @router.post("/api/dispatcher/vehicles/{vehicle_id}/driver-token", dependencies=[Depends(require_dispatcher)])
    async def issue_driver_token(vehicle_id: str, body: DriverTokenRequest | None = None):
        profile = await asyncio.to_thread(app.state.incidents.get_profile, vehicle_id)
        if profile is None:
            raise HTTPException(404, "Vehicle profile was not found")
        driver_tokens = getattr(app.state, "driver_tokens", None)
        if driver_tokens is None:
            driver_tokens = {}
            app.state.driver_tokens = driver_tokens
        token = (
            body.token.strip()
            if body and body.token
            else driver_tokens.get(vehicle_id) or f"drv-{secrets.token_hex(6)}"
        )
        driver_tokens[vehicle_id] = token
        return {"vehicle_id": vehicle_id, "driver_token": token}

    @router.get("/api/dispatcher/incidents", dependencies=[Depends(require_dispatcher)])
    async def list_incidents(
        status: IncidentStatus | None = None,
        domain: IncidentDomain | None = None,
        vehicle_id: str | None = None,
        include_closed: bool = True,
    ):
        incidents = await asyncio.to_thread(
            app.state.incidents.list_incidents, vehicle_id, include_closed,
        )
        recovery = app.state.recovery
        results = []
        for inc in reversed(incidents):
            if status is not None and inc.status != status:
                continue
            if domain is not None and inc.incident_domain != domain:
                continue
            iid = inc.incident_id
            ex = await recovery.saga.get(iid)
            risk = recovery.risks.get(iid)
            plan = recovery.plans.get(iid)
            results.append({
                "incident": inc.model_dump(mode="json"),
                "simulated": inc.vehicle_id in app.state.simulated_vehicles,
                "risk": risk.model_dump(mode="json") if risk else None,
                "planning": plan.model_dump(mode="json") if plan else PlanInspection().model_dump(mode="json"),
                "execution": recovery.public_execution(ex),
            })
        return results

    @router.get("/api/dispatcher/incidents/{incident_id}", dependencies=[Depends(require_dispatcher)])
    async def get_incident_detail(incident_id: str):
        inc = await asyncio.to_thread(app.state.incidents.get_incident, incident_id)
        if inc is None:
            raise HTTPException(404, "Incident was not found")
        recovery = app.state.recovery
        ex = await recovery.saga.get(incident_id)
        risk = recovery.risks.get(incident_id)
        plan = recovery.plans.get(incident_id, PlanInspection())
        catalog = recovery.catalogs.get(incident_id)
        profile = await asyncio.to_thread(app.state.incidents.get_profile, inc.vehicle_id)

        timeline = [
            {
                "timestamp": inc.opened_at.isoformat(),
                "type": "INCIDENT_OPENED",
                "actor": "Vehicle monitoring",
                "summary": f"Opened {inc.incident_domain.value}: {inc.summary}",
            }
        ]
        for event in app.state.bus.published_events:
            if event.incident_id == incident_id:
                timeline.append({
                    "timestamp": event.emitted_at.isoformat(),
                    "type": event.event_type,
                    "actor": "Event Bus",
                    "summary": f"{event.event_type} ({event.event_id[:12]})",
                })
        if ex:
            for sig, ref in ex.workstream_evidence.items():
                timeline.append({
                    "timestamp": ex.updated_at.isoformat(),
                    "type": f"MILESTONE_{sig.value}",
                    "actor": "Recovery coordination",
                    "summary": f"{sig.value} confirmed (ref: {ref})",
                })
        if inc.closed_at:
            timeline.append({
                "timestamp": inc.closed_at.isoformat(),
                "type": "INCIDENT_CLOSED",
                "actor": "Recovery coordination",
                "summary": "All required recovery milestones verified and dossier closed.",
            })
        timeline.sort(key=lambda item: item["timestamp"])

        return {
            "incident": inc.model_dump(mode="json"),
            "profile": profile.model_dump(mode="json") if profile else None,
            "policy": _serialize_policy(profile) if profile else None,
            "simulated": inc.vehicle_id in app.state.simulated_vehicles,
            "risk": risk.model_dump(mode="json") if risk else None,
            "planning": plan.model_dump(mode="json"),
            "catalog": catalog.model_dump(mode="json") if catalog else None,
            "execution": recovery.public_execution(ex),
            "timeline": timeline,
        }

    @router.get("/api/dispatcher/resources", dependencies=[Depends(require_dispatcher)])
    async def list_resources():
        now = utcnow()
        providers, pois, hazards = await asyncio.gather(
            _list_all_providers(app),
            _list_all_pois(app),
            _list_all_hazards(app, now),
        )
        return {
            "generated_at": now.isoformat(),
            "providers": providers,
            "pois": pois,
            "hazards": hazards,
        }

    @router.get("/api/dispatcher/agents", dependencies=[Depends(require_dispatcher)], include_in_schema=False)
    async def list_agents():
        now = utcnow()
        entries = []
        if hasattr(app.state, "journal"):
            entries = await asyncio.to_thread(app.state.journal.list_entries, 200, 0)

        events = [_serialize_event(e) for e in reversed(app.state.bus.published_events[-100:])]
        dead_letters = [
            {
                "event_type": dl.event.event_type,
                "event_id": dl.event.event_id,
                "handler_name": dl.handler_name,
                "error": dl.error,
                "emitted_at": dl.event.emitted_at.isoformat(),
            }
            for dl in app.state.bus.dead_letters[-50:]
        ]

        agent_stats = []
        for spec in AGENT_TOPOLOGY:
            ops = set(spec["operations"])
            matching_entries = [item for item in entries if item["entry"].get("operation") in ops]
            durations = [
                item["entry"].get("duration_ms", 0.0)
                for item in matching_entries
                if isinstance(item["entry"].get("duration_ms"), (int, float))
            ]
            failures = sum(1 for item in matching_entries if item["entry"].get("outcome") != "ok")
            matching_events = [
                ev for ev in events
                if ev["event_type"] in spec["emits"] or ev["event_type"] in spec["subscriptions"]
            ]
            last_entry = matching_entries[0]["entry"] if matching_entries else None
            last_event = matching_events[0] if matching_events else None
            agent_stats.append({
                **spec,
                "invocations": len(matching_entries) or len(matching_events),
                "failures": failures,
                "avg_duration_ms": round(sum(durations) / len(durations), 2) if durations else None,
                "last_outcome": last_entry.get("outcome") if last_entry else ("ok" if last_event else "idle"),
                "last_active_at": (
                    last_entry.get("at") if last_entry else (last_event["emitted_at"] if last_event else None)
                ),
                "recent_executions": [item["entry"] for item in matching_entries[:15]],
            })

        return {
            "generated_at": now.isoformat(),
            "agents": agent_stats,
            "edges": AGENT_EDGES,
            "events": events,
            "dead_letters": dead_letters,
            "recent_traces": [item["entry"] for item in entries[:80]],
        }

    @router.get("/api/dispatcher/audit-logs", dependencies=[Depends(require_dispatcher)])
    async def list_audit_logs(limit: int = Query(default=100, ge=1, le=500), offset: int = Query(default=0, ge=0)):
        if not hasattr(app.state, "journal"):
            return {
                "journal_enabled": False,
                "verified": None,
                "records": 0,
                "digest": None,
                "entries": [],
            }
        entries = await asyncio.to_thread(app.state.journal.list_entries, limit, offset)
        try:
            count, digest = await asyncio.to_thread(app.state.journal.verify)
            verified = True
        except ValueError:
            count, digest, verified = len(entries), None, False
        return {
            "journal_enabled": True,
            "verified": verified,
            "records": count,
            "digest": digest,
            "entries": entries,
        }

    @router.get("/api/dispatcher/policies", dependencies=[Depends(require_dispatcher)])
    async def list_policies():
        return {
            "monitoring": app.state.default_policy.model_dump(mode="json") if hasattr(app.state, "default_policy") else {},
            "stop": app.state.stop_policy.model_dump(mode="json") if hasattr(app.state, "stop_policy") else {},
            "navigation": app.state.navigation_policy.model_dump(mode="json") if hasattr(app.state, "navigation_policy") else {},
        }

    def _build_storage_status(check_atlas: bool = False) -> dict[str, Any]:
        coordinator = getattr(app.state, "hybrid_coordinator", None)
        backend_default = "mongodb" if coordinator is not None else (
            "postgres" if os.getenv("HAULOWL_POSTGRES_DSN") else "sqlite"
        )
        backend = os.getenv("HAULOWL_STORAGE_BACKEND", backend_default)
        if coordinator is None:
            return {
                "storage_backend": backend,
                "hybrid_sync_enabled": False,
                "atlas_connected": False,
                "atlas_database": None,
                "atlas_latency_ms": None,
                "sqlite_status": "ok" if backend == "sqlite" else "unused",
                "pending_count": 0,
                "failed_count": 0,
                "synced_count": 0,
                "conflict_count": 0,
                "last_successful_sync": None,
                "recent_errors": [],
                "recent_conflicts": [],
            }
        status = coordinator.worker.status(check_atlas=check_atlas)
        health = status.get("atlas_health") or {}
        return {
            "storage_backend": backend,
            "hybrid_sync_enabled": True,
            "atlas_connected": status["atlas_connected"],
            "atlas_database": health.get("database") or coordinator.manager.config.database,
            "atlas_latency_ms": health.get("latency_ms"),
            "sqlite_status": status["sqlite_status"],
            "pending_count": status["pending_count"],
            "failed_count": status["failed_count"],
            "synced_count": status["synced_count"],
            "conflict_count": status["conflict_count"],
            "last_successful_sync": status["last_successful_sync"],
            "recent_errors": status["recent_errors"],
            "recent_conflicts": status["recent_conflicts"],
        }

    @router.get("/api/dispatcher/storage-status", dependencies=[Depends(require_dispatcher)])
    async def dispatcher_storage_status(check_atlas: bool = Query(default=True)):
        return await asyncio.to_thread(_build_storage_status, check_atlas)

    @router.post("/api/dispatcher/sync", dependencies=[Depends(require_dispatcher)])
    async def dispatcher_trigger_sync():
        coordinator = getattr(app.state, "hybrid_coordinator", None)
        if coordinator is None:
            return {
                "sync_result": {"synced": 0, "failed": 0, "skipped_duplicates": 0, "conflicts": 0},
                "status": await asyncio.to_thread(_build_storage_status, False),
            }
        totals = {"synced": 0, "failed": 0, "skipped_duplicates": 0, "conflicts": 0}
        for _ in range(50):
            step = await coordinator.worker.sync_pending_async()
            for key in totals:
                totals[key] += int(step.get(key, 0))
            if step.get("failed", 0) > 0 or (step.get("synced", 0) == 0 and step.get("skipped_duplicates", 0) == 0):
                break
        status = await asyncio.to_thread(_build_storage_status, False)
        return {"sync_result": totals, "status": status}

    @router.get("/api/driver/{vehicle_id}/overview", dependencies=[Depends(app.state.driver_access)])
    async def driver_overview(vehicle_id: str):
        now = utcnow()
        profile = await asyncio.to_thread(app.state.incidents.get_profile, vehicle_id)
        if profile is None:
            raise HTTPException(404, "Shipment profile was not found")
        record = await _build_vehicle_record(profile, now)
        if record["open_incidents"]:
            open_ids = {item["incident_id"] for item in record["open_incidents"]}
            record["transfer_helpers"] = [
                {"incident_id": offer["transfer_incident"], "name": driver["name"],
                 "vehicle_id": offer["vehicle_id"], "status": offer["status"]}
                for driver in await asyncio.to_thread(accounts.list)
                if (offer := driver["offer"]) and offer.get("transfer_incident") in open_ids
                and offer["status"] in ("PENDING", "ACCEPTED")
            ]
        pois = await _list_all_pois(app)
        hazards = await _list_all_hazards(app, now)
        providers = await _list_all_providers(app)
        return {
            **record,
            "pois": pois,
            "hazards": hazards,
            "nearby_recovery_resources": providers,
            "speech_available": getattr(app.state, "stop_synthesizer", None) is not None,
        }

    @router.post("/api/routing/snap")
    async def snap_route_to_roads(
        body: RoadSnapRequest,
        authorization: str | None = Header(default=None),
    ):
        driver_tokens: dict[str, str] = getattr(app.state, "driver_tokens", {}) or {}
        is_disp = await app.state.dispatcher_access(authorization)
        is_driver = any(authorized(authorization, tok) for tok in driver_tokens.values())
        if not (is_disp or is_driver):
            raise HTTPException(401, "Dispatcher or driver credentials required")
        polyline, provider = await snap_waypoints_to_road(body.waypoints)
        return {
            "provider": provider,
            "polyline": [p.model_dump(mode="json") for p in polyline],
        }

    @router.post("/api/simulation/run", dependencies=[Depends(require_dispatcher)])
    async def run_simulation(body: SimulationRequest):
        now = utcnow()
        scenarios = []
        if body.scenario in ("all", "diesel_dry_van_dindigul"):
            scenarios.append(TelemetrySimulator.diesel_dry_van_dindigul(now - timedelta(minutes=10)))
        if body.scenario in ("all", "bev_range_drop"):
            scenarios.append(TelemetrySimulator.bev_range_drop(now - timedelta(minutes=12)))
        if body.scenario in ("all", "reefer_cooling_loss_with_tamper"):
            scenarios.append(TelemetrySimulator.reefer_cooling_loss_with_tamper(now - timedelta(minutes=10)))

        dindigul = GeoLocation(latitude=10.3673, longitude=77.9803)
        ambathurai = GeoLocation(latitude=10.2700, longitude=77.9340)
        vadipatti = GeoLocation(latitude=10.0850, longitude=77.9660)
        madurai = GeoLocation(latitude=9.9252, longitude=78.1198)
        oddanchatram_start = GeoLocation(latitude=10.5200, longitude=77.9100)

        snapped_main, _ = await snap_waypoints_to_road([dindigul, ambathurai, vadipatti, madurai])
        snapped_bev, _ = await snap_waypoints_to_road(
            [oddanchatram_start, dindigul, ambathurai, vadipatti, madurai]
        )

        results = []
        for scenario in scenarios:
            profile = scenario.profile.model_copy(
                update={"delivery_deadline": now + timedelta(hours=3)}
            )
            vid = profile.vehicle_id
            app.state.simulated_vehicles.add(vid)
            demo_trip = None
            async with app.state.monitoring.locks.setdefault(vid, asyncio.Lock()):
                await asyncio.to_thread(app.state.incidents.save_profile, profile)
            if body.assign_routes:
                poly = snapped_bev if profile.powertrain.value == "BEV" else snapped_main
                trip = TripRoute(
                    route_id=f"NH44-DINDIGUL-MADURAI-{vid}",
                    polyline=poly,
                    full_range_km=420 if profile.powertrain.value == "DIESEL" else 280,
                    tank_capacity_liters=180 if profile.powertrain.value == "DIESEL" else None,
                    battery_capacity_kwh=240 if profile.powertrain.value == "BEV" else None,
                    max_detour_km=10,
                    minimum_rest_minutes=30,
                    mandatory_rest_by=now + timedelta(hours=2),
                )
                await app.state.driver_stops.assign(vid, trip)
                if await _get_active_trip(vid) is None:
                    demo_trip = await _save_trip({
                        "trip_id": f"TRIP-SIM-{vid}",
                        "vehicle_id": vid,
                        "route_id": trip.route_id,
                        "origin_label": "Oddanchatram" if profile.powertrain.value == "BEV" else "Dindigul",
                        "destination_label": "Madurai",
                        "driver_notes": "Simulated corridor dispatch run along NH-44.",
                        "status": "IN_PROGRESS",
                        "assigned_at": (now - timedelta(minutes=15)).isoformat(),
                        "started_at": (now - timedelta(minutes=12)).isoformat(),
                        "completed_at": None,
                        "completion_notes": None,
                        "pod_reference": None,
                        "odometer_km": None,
                        "assigned_by": "dispatcher",
                    })

            dispositions = []
            for idx, tick in enumerate(scenario.ticks):
                tick_ts = now - timedelta(seconds=(len(scenario.ticks) - idx) * 15)
                updated_tick = tick.model_copy(update={"timestamp": tick_ts})
                disp = await app.state.ingestion.telemetry(updated_tick)
                dispositions.append(disp)
            for idx, report in enumerate(scenario.driver_reports):
                rep_ts = now - timedelta(seconds=5 + idx)
                updated_rep = report.model_copy(
                    update={"report_id": f"{report.report_id}-{uuid4().hex[:6]}", "timestamp": rep_ts}
                )
                await app.state.ingestion.report(updated_rep)
            if simulation_enabled and demo_trip is not None:
                async with dispatch_lock:
                    current = await _get_active_trip(vid)
                    if current and current["trip_id"] == demo_trip["trip_id"]:
                        await _start_route_simulation(vid, demo_trip, trip, restore=True)
            results.append({"vehicle_id": vid, "scenario": scenario.name, "dispositions": dispositions})

        if body.include_safety_hazards:
            hazards = [
                SafetyHazard(
                    hazard_id="SIM-THEFT-NH44-01",
                    kind="theft",
                    observed_at=now - timedelta(hours=2),
                    expires_at=now + timedelta(hours=12),
                    point=GeoLocation(latitude=10.2053, longitude=77.9803),
                    severity=4,
                    delay_minutes=0,
                ),
                SafetyHazard(
                    hazard_id="SIM-BLACKSPOT-VADIPATTI",
                    kind="blackspot",
                    observed_at=now - timedelta(hours=6),
                    expires_at=now + timedelta(hours=48),
                    point=GeoLocation(latitude=10.125, longitude=77.972),
                    severity=3,
                    delay_minutes=10,
                ),
                SafetyHazard(
                    hazard_id="SIM-CLOSURE-NH44-02",
                    kind="traffic",
                    observed_at=now - timedelta(minutes=20),
                    expires_at=now + timedelta(hours=3),
                    point=GeoLocation(latitude=10.02, longitude=78.04),
                    severity=3,
                    delay_minutes=25,
                ),
            ]
            await app.state.safety_feed.ingest(hazards)
            await app.state.route_safety.scan_all(force=True)

        return {"simulated": True, "scenarios": results}

    @router.post("/api/driver/{vehicle_id}/trip/start", dependencies=[Depends(lock_trip_changes), Depends(app.state.driver_access)])
    async def driver_start_trip(vehicle_id: str, body: DriverTripStartRequest | None = None):
        profile = await asyncio.to_thread(app.state.incidents.get_profile, vehicle_id)
        if profile is None:
            raise HTTPException(404, "Shipment profile was not found")
        now_iso = utcnow().isoformat()
        trip = await _get_active_trip(vehicle_id)
        if trip and trip["status"] == "IN_PROGRESS":
            if simulation_enabled and vehicle_id not in sim_vehicles:
                route = await _resolve_vehicle_route(vehicle_id)
                if route and trip["route_id"] == route.route_id:
                    await _start_route_simulation(vehicle_id, trip, route, restore=True)
            return {"trip": trip}
        route = await _resolve_vehicle_route(vehicle_id)
        if route is None or (trip and trip["route_id"] != route.route_id):
            raise HTTPException(409, "No trip or route assigned by dispatcher")
        if trip is None:
            trip = {
                "trip_id": f"TRIP-{uuid4().hex[:10].upper()}",
                "vehicle_id": vehicle_id,
                "route_id": route.route_id,
                "origin_label": f"{route.polyline[0].latitude:.3f}, {route.polyline[0].longitude:.3f}",
                "destination_label": f"{route.polyline[-1].latitude:.3f}, {route.polyline[-1].longitude:.3f}",
                "driver_notes": body.notes if body else None,
                "status": "IN_PROGRESS",
                "assigned_at": now_iso,
                "started_at": now_iso,
                "completed_at": None,
                "completion_notes": None,
                "pod_reference": None,
                "odometer_km": None,
                "assigned_by": "dispatcher",
            }
        else:
            trip["status"] = "IN_PROGRESS"
            if not trip.get("started_at"):
                trip["started_at"] = now_iso
            if body and body.notes:
                trip["driver_start_notes"] = body.notes
        await _save_trip(trip)
        await _publish_trip_event("TripStarted", vehicle_id, trip)
        if simulation_enabled:
            await _start_route_simulation(vehicle_id, trip, route)
        return {"trip": trip}

    async def _cancel_active_trip(vehicle_id: str, cancelled_by: str, reason: str | None = None):
        now_iso = utcnow().isoformat()
        clean_reason = reason.strip() if reason and reason.strip() else None
        trip = await _get_active_trip(vehicle_id)
        drivers = await asyncio.to_thread(accounts.list)
        if trip is None:
            pending_driver = next(
                (
                    d for d in drivers
                    if d["offer"] and d["offer"]["vehicle_id"] == vehicle_id and d["offer"]["status"] == "PENDING"
                ),
                None,
            )
            if pending_driver is None:
                raise HTTPException(409, "No active trip or pending offer to cancel")
            updated_offer = {
                **pending_driver["offer"],
                "status": "CANCELLED",
                "cancelled_at": now_iso,
                "cancelled_by": cancelled_by,
                **({"cancellation_reason": clean_reason} if clean_reason else {}),
            }
            if not await asyncio.to_thread(
                accounts.update_offer, pending_driver["username"], pending_driver["offer_json"], updated_offer
            ):
                raise HTTPException(409, "Offer state changed. Refresh and retry.")
            await _publish_trip_event("TripCancelled", vehicle_id, {
                "trip_id": updated_offer["trip_id"],
                "vehicle_id": vehicle_id,
                "status": "CANCELLED",
                "cancelled_at": now_iso,
                "cancelled_by": cancelled_by,
                "cancellation_reason": clean_reason,
            })
            return {"cancelled": True, "trip": None, "offer": public_account({**pending_driver, "offer": updated_offer})["offer"]}

        trip["status"] = "CANCELLED"
        trip["cancelled_at"] = now_iso
        trip["cancelled_by"] = cancelled_by
        if clean_reason:
            trip["cancellation_reason"] = clean_reason
        await _save_trip(trip)
        simulation = sim_vehicles.pop(vehicle_id, None)
        if simulation and simulation.trip_id == trip["trip_id"] and simulation.location:
            await _publish_stationary_location(vehicle_id, simulation.location)
        app.state.driver_stops.sessions.pop(vehicle_id, None)
        for driver in drivers:
            offer = driver["offer"]
            if offer and offer["trip_id"] == trip["trip_id"] and offer["status"] in ("PENDING", "ACCEPTED"):
                updated_offer = {
                    **offer,
                    "status": "CANCELLED",
                    "cancelled_at": now_iso,
                    "cancelled_by": cancelled_by,
                    **({"cancellation_reason": clean_reason} if clean_reason else {}),
                }
                await asyncio.to_thread(accounts.update_offer, driver["username"], driver["offer_json"], updated_offer)
        await _publish_trip_event("TripCancelled", vehicle_id, trip)
        return {"cancelled": True, "trip": trip}

    @router.post("/api/dispatcher/vehicles/{vehicle_id}/trip/cancel", dependencies=[Depends(lock_trip_changes), Depends(require_dispatcher)])
    async def dispatcher_cancel_trip(vehicle_id: str, body: TripCancelRequest | None = None):
        profile = await asyncio.to_thread(app.state.incidents.get_profile, vehicle_id)
        if profile is None:
            raise HTTPException(404, "Shipment profile was not found")
        return await _cancel_active_trip(vehicle_id, "dispatcher", body.reason if body else None)

    @router.post("/api/driver/{vehicle_id}/trip/cancel", dependencies=[Depends(lock_trip_changes), Depends(app.state.driver_access)])
    async def driver_cancel_trip(vehicle_id: str, body: TripCancelRequest | None = None):
        profile = await asyncio.to_thread(app.state.incidents.get_profile, vehicle_id)
        if profile is None:
            raise HTTPException(404, "Shipment profile was not found")
        return await _cancel_active_trip(vehicle_id, "driver", body.reason if body else None)

    @router.post("/api/driver/{vehicle_id}/trip/complete", dependencies=[Depends(lock_trip_changes), Depends(app.state.driver_access)])
    async def driver_complete_trip(vehicle_id: str, body: DriverTripCompleteRequest | None = None):
        profile = await asyncio.to_thread(app.state.incidents.get_profile, vehicle_id)
        if profile is None:
            raise HTTPException(404, "Shipment profile was not found")
        now = utcnow()
        now_iso = now.isoformat()
        trip = await _get_active_trip(vehicle_id)
        if trip is None:
            session = app.state.driver_stops.sessions.get(vehicle_id)
            nav_state = await app.state.navigation.store.get(vehicle_id)
            route = session.route if session else (nav_state.route if nav_state else None)
            if route is None:
                raise HTTPException(409, "No active trip to complete")
            trip = {
                "trip_id": f"TRIP-{uuid4().hex[:10].upper()}",
                "vehicle_id": vehicle_id,
                "route_id": route.route_id,
                "origin_label": f"{route.polyline[0].latitude:.3f}, {route.polyline[0].longitude:.3f}",
                "destination_label": f"{route.polyline[-1].latitude:.3f}, {route.polyline[-1].longitude:.3f}",
                "driver_notes": None,
                "assigned_at": now_iso,
                "started_at": now_iso,
                "assigned_by": "dispatcher",
            }
        trip["status"] = "COMPLETED"
        if not trip.get("started_at"):
            trip["started_at"] = now_iso
        trip["completed_at"] = now_iso
        trip["completion_notes"] = body.completion_notes if body else None
        trip["pod_reference"] = body.pod_reference if body else None
        trip["odometer_km"] = body.odometer_km if body else None
        await _save_trip(trip)

        simulation = sim_vehicles.pop(vehicle_id, None)
        location = simulation.location if simulation and simulation.trip_id == trip["trip_id"] else None
        if location is None and body:
            location = body.location
        if location is not None:
            await _publish_stationary_location(vehicle_id, location)

        await _publish_trip_event("TripCompleted", vehicle_id, trip)
        return {"trip": trip}

    async def _submit_issue(vehicle_id: str, body: TripIssueReportRequest, source: Literal["driver", "dispatcher"]):
        profile = await asyncio.to_thread(app.state.incidents.get_profile, vehicle_id)
        if profile is None:
            raise HTTPException(404, "Shipment profile was not found")
        prefix = "DRV" if source == "driver" else "DSP"
        report_id = f"{prefix}-{uuid4().hex[:10].upper()}"
        simulation = sim_vehicles.get(vehicle_id)
        if simulation:
            location = simulation.location or simulation.projection.point_at(simulation.distance_km)
        else:
            vstate = app.state.monitoring.vehicles.get(vehicle_id)
            location = body.location or (vstate.gps[1] if vstate and vstate.gps else None)
        submission = TextSubmission(
            report_id=report_id,
            vehicle_id=vehicle_id,
            timestamp=utcnow(),
            text=body.text,
            language=body.language,
            reported_domain=body.reported_domain,
            immobilized=body.immobilized,
            roadside_hazard=body.roadside_hazard,
            location=location,
        )
        dispositions = await app.state.ingestion.text(submission)
        if simulation and simulation.status != "ARRIVED":
            await _pause_route_simulation(vehicle_id, simulation)
        elif not simulation and location is not None and source == "driver":
            await _publish_stationary_location(vehicle_id, location, ignition_on=not bool(body.immobilized))
        return {"report_id": report_id, "dispositions": dispositions}

    @router.post("/api/driver/{vehicle_id}/report", dependencies=[Depends(app.state.driver_access), Depends(lock_trip_changes)])
    async def driver_submit_report(vehicle_id: str, body: TripIssueReportRequest):
        return await _submit_issue(vehicle_id, body, "driver")

    @router.post("/api/dispatcher/vehicles/{vehicle_id}/report", dependencies=[Depends(require_dispatcher), Depends(lock_trip_changes)])
    async def dispatcher_submit_report(vehicle_id: str, body: TripIssueReportRequest):
        return await _submit_issue(vehicle_id, body, "dispatcher")

    async def _resolve_incident(incident_id: str, resolved_by: str, notes: str | None = None, expected_vehicle_id: str | None = None):
        inc = await asyncio.to_thread(app.state.incidents.get_incident, incident_id)
        if inc is None or (expected_vehicle_id and inc.vehicle_id != expected_vehicle_id):
            raise HTTPException(404, "Incident was not found")
        now = utcnow()
        if inc.status != IncidentStatus.CLOSED:
            inc = await asyncio.to_thread(app.state.incidents.close_incident, incident_id, now)
        app.state.recovery.plans.pop(incident_id, None)
        app.state.recovery.risks.pop(incident_id, None)
        app.state.recovery.catalogs.pop(incident_id, None)
        resumed = False
        simulation = sim_vehicles.get(inc.vehicle_id)
        if simulation and simulation.status == "PAUSED":
            await _step_vehicle(inc.vehicle_id)
            resumed = simulation.status != "PAUSED"
        await app.state.bus.publish(
            DomainEvent(
                event_id=str(uuid4()),
                event_type="IncidentResolved",
                vehicle_id=inc.vehicle_id,
                incident_id=incident_id,
                emitted_at=now,
                payload={"resolved_by": resolved_by, "notes": notes, "resumed": resumed},
            )
        )
        return {"incident": inc.model_dump(mode="json"), "resumed": resumed}

    @router.post("/api/driver/{vehicle_id}/incidents/{incident_id}/resolve", dependencies=[Depends(app.state.driver_access), Depends(lock_trip_changes)])
    async def driver_resolve_incident(vehicle_id: str, incident_id: str, body: IncidentResolveRequest | None = None):
        return await _resolve_incident(incident_id, "driver", body.notes if body else None, expected_vehicle_id=vehicle_id)

    @router.post("/api/dispatcher/incidents/{incident_id}/resolve", dependencies=[Depends(require_dispatcher), Depends(lock_trip_changes)])
    async def dispatcher_resolve_incident(incident_id: str, body: IncidentResolveRequest | None = None):
        return await _resolve_incident(incident_id, "dispatcher", body.notes if body else None)

    @router.post("/api/driver/{vehicle_id}/telemetry", dependencies=[Depends(app.state.driver_access), Depends(lock_trip_changes)])
    async def driver_send_telemetry(vehicle_id: str, body: DriverTelemetryUpdateRequest):
        profile = await asyncio.to_thread(app.state.incidents.get_profile, vehicle_id)
        if profile is None:
            raise HTTPException(404, "Shipment profile was not found")
        if vehicle_id in sim_vehicles:
            return {"disposition": "simulation_active"}
        tick = TelemetryTick(
            vehicle_id=vehicle_id,
            timestamp=utcnow(),
            location=body.location,
            ignition_on=body.ignition_on,
            fuel_level_liters=body.fuel_level_liters,
            battery_soc_pct=body.battery_soc_pct,
            estimated_range_km=body.estimated_range_km,
            cargo_temp_c=body.cargo_temp_c,
        )
        disposition = await app.state.ingestion.telemetry(tick)
        return {"disposition": disposition}

    @router.get("/api/driver/{vehicle_id}/incidents", dependencies=[Depends(app.state.driver_access)])
    async def driver_list_incidents(vehicle_id: str, include_closed: bool = True):
        profile = await asyncio.to_thread(app.state.incidents.get_profile, vehicle_id)
        if profile is None:
            raise HTTPException(404, "Shipment profile was not found")
        incidents = await asyncio.to_thread(
            app.state.incidents.list_incidents, vehicle_id, include_closed
        )
        recovery = app.state.recovery
        results = []
        for inc in reversed(incidents):
            iid = inc.incident_id
            ex = await recovery.saga.get(iid)
            risk = recovery.risks.get(iid)
            plan = recovery.plans.get(iid)
            results.append({
                "incident": inc.model_dump(mode="json"),
                "risk": risk.model_dump(mode="json") if risk else None,
                "planning": plan.model_dump(mode="json") if plan else PlanInspection().model_dump(mode="json"),
                "execution": recovery.public_execution(ex),
            })
        return results

    @router.websocket("/api/driver/{vehicle_id}/ws")
    async def driver_ws(websocket: WebSocket, vehicle_id: str):
        token = websocket.headers.get("authorization")
        if not token and (qt := websocket.query_params.get("token")):
            token = f"Bearer {qt}"
        try:
            await app.state.driver_access(vehicle_id, token)
        except HTTPException:
            await websocket.close(code=1008)
            return

        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
        if not hasattr(app.state, "driver_ws_listeners"):
            app.state.driver_ws_listeners = {}

            async def _broadcast_driver(event):
                vid = getattr(event, "vehicle_id", None)
                if not vid:
                    return
                listeners = app.state.driver_ws_listeners.get(vid)
                if not listeners:
                    return
                payload = _serialize_event(event)
                for listener in tuple(listeners):
                    if listener.full():
                        try:
                            listener.get_nowait()
                        except asyncio.QueueEmpty:
                            pass
                    try:
                        listener.put_nowait(payload)
                    except asyncio.QueueFull:
                        pass

            app.state.bus.subscribe("*", _broadcast_driver)

        app.state.driver_ws_listeners.setdefault(vehicle_id, set()).add(queue)
        receive = update = None
        try:
            await websocket.accept()
            recent_vehicle_events = [
                _serialize_event(e)
                for e in app.state.bus.published_events[-30:]
                if getattr(e, "vehicle_id", None) == vehicle_id
            ][-10:]
            await websocket.send_json({
                "event_type": "Connected",
                "vehicle_id": vehicle_id,
                "emitted_at": utcnow().isoformat(),
                "recent_events": recent_vehicle_events,
            })
            receive = asyncio.create_task(websocket.receive())
            update = asyncio.create_task(queue.get())
            while True:
                done, _ = await asyncio.wait((receive, update), return_when=asyncio.FIRST_COMPLETED)
                if receive in done:
                    if receive.result()["type"] == "websocket.disconnect":
                        break
                    receive = asyncio.create_task(websocket.receive())
                if update in done:
                    if token and token.startswith(("Bearer drv-account-", "Bearer drv-trip-")) and not await scoped_driver_access(vehicle_id, token):
                        await websocket.close(code=1008)
                        break
                    await websocket.send_json(update.result())
                    update = asyncio.create_task(queue.get())
        except WebSocketDisconnect:
            pass
        finally:
            listeners = app.state.driver_ws_listeners.get(vehicle_id)
            if listeners is not None:
                listeners.discard(queue)
                if not listeners:
                    del app.state.driver_ws_listeners[vehicle_id]
            pending = [t for t in (receive, update) if t is not None]
            for t in pending:
                t.cancel()
            if pending:
                with CancelScope(shield=True):
                    await asyncio.gather(*pending, return_exceptions=True)

    @router.websocket("/api/dispatcher/ws")
    async def dispatcher_ws(websocket: WebSocket):
        authorization, subprotocol = dispatcher_socket_credentials(websocket)
        if not await app.state.dispatcher_access(authorization):
            await websocket.close(code=1008)
            return

        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
        if not hasattr(app.state, "ui_ws_listeners"):
            app.state.ui_ws_listeners = set()

            async def _broadcast(event):
                payload = _serialize_event(event)
                for listener in tuple(app.state.ui_ws_listeners):
                    if listener.full():
                        try:
                            listener.get_nowait()
                        except asyncio.QueueEmpty:
                            pass
                    try:
                        listener.put_nowait(payload)
                    except asyncio.QueueFull:
                        pass

            app.state.bus.subscribe("*", _broadcast)

        app.state.ui_ws_listeners.add(queue)
        receive = update = None
        try:
            await websocket.accept(subprotocol=subprotocol)
            await websocket.send_json({
                "event_type": "Connected",
                "emitted_at": utcnow().isoformat(),
                "recent_events": [_serialize_event(e) for e in app.state.bus.published_events[-15:]],
            })
            receive = asyncio.create_task(websocket.receive())
            update = asyncio.create_task(queue.get())
            while True:
                done, _ = await asyncio.wait((receive, update), return_when=asyncio.FIRST_COMPLETED)
                if receive in done:
                    if receive.result()["type"] == "websocket.disconnect":
                        break
                    receive = asyncio.create_task(websocket.receive())
                if update in done:
                    await websocket.send_json(update.result())
                    update = asyncio.create_task(queue.get())
        except WebSocketDisconnect:
            pass
        finally:
            app.state.ui_ws_listeners.discard(queue)
            pending = [t for t in (receive, update) if t is not None]
            for t in pending:
                t.cancel()
            if pending:
                with CancelScope(shield=True):
                    await asyncio.gather(*pending, return_exceptions=True)

    async def _resolve_vehicle_route(vid: str):
        session = app.state.driver_stops.sessions.get(vid)
        if session and session.route:
            return session.route
        nav_state = await app.state.navigation.store.get(vid)
        if nav_state and nav_state.route:
            return nav_state.route
        if hasattr(app.state.incidents, "list_route_caches"):
            caches = await asyncio.to_thread(app.state.incidents.list_route_caches)
            if vid in caches:
                try:
                    restored = TripRoute.model_validate_json(caches[vid])
                    await app.state.driver_stops.assign(vid, restored)
                    return restored
                except Exception:
                    return None
        return None

    async def _publish_stationary_location(vid: str, location: GeoLocation, *, ignition_on: bool = False) -> None:
        try:
            await app.state.ingestion.telemetry(TelemetryTick(
                vehicle_id=vid,
                timestamp=utcnow(),
                location=location.model_copy(update={"speed_kmh": 0.0}),
                ignition_on=ignition_on,
            ))
        except Exception:
            log.debug("stationary_telemetry_tick_failed", exc_info=True)

    async def _pause_route_simulation(vid: str, state: RouteSimulation) -> None:
        if state.status == "PAUSED":
            return
        location = state.location or state.projection.point_at(state.distance_km)
        state.location = location.model_copy(update={"speed_kmh": 0.0})
        state.sampled_at = utcnow()
        state.status = "PAUSED"
        await _publish_stationary_location(vid, state.location)

    async def _restore_simulation_position(vid: str, started_at: str | None, state: RouteSimulation, nav) -> None:
        if not started_at:
            return
        started = datetime.fromisoformat(started_at)
        location = None
        sampled_at = None
        if hasattr(app.state.incidents, "get_telemetry_cache"):
            cached = await asyncio.to_thread(app.state.incidents.get_telemetry_cache, vid)
            if cached:
                try:
                    gps = json.loads(cached)["gps"]
                    last_sample_at = datetime.fromisoformat(gps["observed_at"])
                    if last_sample_at >= started:
                        location = GeoLocation.model_validate(gps)
                        sampled_at = last_sample_at
                except (KeyError, TypeError, ValueError):
                    log.debug("simulation_telemetry_cache_invalid", exc_info=True)
        if location is None and nav and nav.fixes and nav.fixes[-1].at >= started:
            location = nav.fixes[-1].location
            sampled_at = nav.fixes[-1].at
        if location is not None:
            offset, state.distance_km = state.projection.project(location)
            if offset <= 0.01:
                state.location = location
                state.sampled_at = sampled_at
            if state.distance_km >= state.projection.length_km and state.location and state.location.speed_kmh == 0:
                state.status = "ARRIVED"

    async def _start_route_simulation(vid: str, trip: dict[str, Any], route: TripRoute, *, restore: bool = False) -> None:
        nav = await app.state.navigation.store.get(vid)
        polyline = active_polyline(nav) if nav and nav.route == route else route.polyline
        state = RouteSimulation(trip["trip_id"], polyline, RouteProjection(polyline))
        if restore:
            await _restore_simulation_position(vid, trip.get("started_at"), state, nav if nav and nav.route == route else None)
        sim_vehicles[vid] = state
        if restore:
            if state.status != "ARRIVED" and await asyncio.to_thread(app.state.incidents.list_open_incidents, vid):
                await _pause_route_simulation(vid, state)
        else:
            await _step_vehicle(vid)

    async def _seed_existing_route_simulations() -> None:
        profiles = await asyncio.to_thread(app.state.incidents.list_profiles)
        for profile in profiles:
            vid = profile.vehicle_id
            trip = await _get_active_trip(vid)
            if not trip or trip["status"] != "IN_PROGRESS":
                continue
            route = await _resolve_vehicle_route(vid)
            if route and trip["route_id"] == route.route_id:
                await _start_route_simulation(vid, trip, route, restore=True)

    async def _step_vehicle(vid: str) -> None:
        state = sim_vehicles.get(vid)
        if not state or state.status == "ARRIVED":
            return
        try:
            trip = await _get_active_trip(vid)
            if not trip or trip["status"] != "IN_PROGRESS" or trip["trip_id"] != state.trip_id:
                sim_vehicles.pop(vid, None)
                return
            if await asyncio.to_thread(app.state.incidents.list_open_incidents, vid):
                await _pause_route_simulation(vid, state)
                return
            route = await _resolve_vehicle_route(vid)
            if not route or route.route_id != trip["route_id"]:
                return
            nav = await app.state.navigation.store.get(vid)
            polyline = active_polyline(nav) if nav and nav.route == route else route.polyline
            if polyline != state.polyline:
                state.polyline = polyline
                state.projection = RouteProjection(polyline)
                state.distance_km = state.projection.project(state.location)[1] if state.location else 0.0
            total_km = state.projection.length_km
            distance_km = min(total_km, state.distance_km + max(0.35, total_km * 0.015))
            arrived = distance_km >= total_km
            point = polyline[-1] if arrived else state.projection.point_at(distance_km)
            heading = bearing(state.projection.point_at(max(0.0, distance_km - 0.005)), point)

            profile = await asyncio.to_thread(app.state.incidents.get_profile, vid)
            vstate = app.state.monitoring.vehicles.get(vid)
            readings = vstate.readings if vstate else {}
            fuel = readings.get("fuel_level_liters", (None, None))[1]
            soc = readings.get("battery_soc_pct", (None, None))[1]
            rng = readings.get("estimated_range_km", (None, None))[1]
            temp = readings.get("cargo_temp_c", (None, None))[1]

            if profile and profile.powertrain.value == "BEV":
                if soc is None:
                    soc = 82.0
                elif float(soc) > 25.0:
                    soc = max(25.0, float(soc) - 0.3)
                if rng is None:
                    rng = 240.0
                elif float(rng) > 60.0:
                    rng = max(60.0, float(rng) - 1.2)
            elif profile and profile.powertrain.value == "DIESEL":
                if fuel is None:
                    fuel = 135.0
                elif float(fuel) > 45.0:
                    fuel = max(45.0, float(fuel) - 0.4)
                if rng is None:
                    rng = 390.0
                elif float(rng) > 90.0:
                    rng = max(90.0, float(rng) - 1.5)

            tick = TelemetryTick(
                vehicle_id=vid,
                timestamp=utcnow(),
                location=GeoLocation(
                    latitude=point.latitude,
                    longitude=point.longitude,
                    speed_kmh=0.0 if arrived else 60.0,
                    heading_deg=round(heading, 1),
                ),
                ignition_on=not arrived,
                fuel_level_liters=fuel,
                battery_soc_pct=soc,
                estimated_range_km=rng,
                cargo_temp_c=temp,
            )
            if await app.state.ingestion.telemetry(tick) == "processed":
                state.distance_km = distance_km
                state.location = tick.location
                state.sampled_at = tick.timestamp
                state.status = "ARRIVED" if arrived else "MOVING"
        except Exception:
            log.debug("route_simulation_tick_failed", exc_info=True)

    async def _route_simulation_loop() -> None:
        while True:
            await asyncio.sleep(3.0)
            for vid in list(sim_vehicles.keys()):
                async with dispatch_lock:
                    await _step_vehicle(vid)

    if simulation_enabled:
        previous_ui_lifespan = app.router.lifespan_context

        @asynccontextmanager
        async def ui_lifespan(lifespan_app):
            async with previous_ui_lifespan(lifespan_app):
                await _seed_existing_route_simulations()
                sim_task = asyncio.create_task(_route_simulation_loop())
                try:
                    yield
                finally:
                    sim_task.cancel()
                    await asyncio.gather(sim_task, return_exceptions=True)

        app.router.lifespan_context = ui_lifespan

    app.include_router(router)
