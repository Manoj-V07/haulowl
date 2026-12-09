"""Read-only operational UI API and real-time dispatcher WebSocket bridge."""

from __future__ import annotations

import asyncio
import logging
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from uuid import uuid4

from anyio import CancelScope
from fastapi import APIRouter, Depends, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from haulowl.phase1.monitor import utcnow
from haulowl.phase2.api import authorized
from haulowl.phase2.models import PlanInspection, Provider
from haulowl.phase2.seed import corridor_providers
from haulowl.phase3.models import TripRoute
from haulowl.phase4.models import SafetyHazard
from haulowl.phase4.safety import MemorySafetyFeed, PostGISSafetyFeed
from haulowl.policy.profile_policy import ProfilePolicy
from haulowl.schemas.events import GeoLocation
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


class SimulationRequest(BaseModel):
    scenario: Literal["all", "diesel_dry_van_dindigul", "bev_range_drop", "reefer_cooling_loss_with_tamper"] = "all"
    include_safety_hazards: bool = True
    assign_routes: bool = True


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
    """Attach authenticated read-only UI endpoints and live event WebSocket."""
    router = APIRouter()
    if not hasattr(app.state, "simulated_vehicles"):
        app.state.simulated_vehicles = set()

    def require_dispatcher(authorization: str | None = Header(default=None)):
        token = getattr(app.state, "dispatcher_token", None)
        if not authorized(authorization, token):
            raise HTTPException(401, "Dispatcher credentials required")

    def require_fleet_or_dispatcher(authorization: str | None = Header(default=None)):
        disp = getattr(app.state, "dispatcher_token", None)
        fleet = getattr(app.state, "fleet_ingest_token", None)
        if authorized(authorization, disp):
            return "dispatcher"
        if fleet is None or authorized(authorization, fleet):
            return "fleet_operator"
        raise HTTPException(401, "Fleet or dispatcher credentials required")

    @router.get("/api/auth/config")
    async def auth_config():
        driver_tokens = getattr(app.state, "driver_tokens", {}) or {}
        return {
            "dispatcher_configured": bool(getattr(app.state, "dispatcher_token", None)),
            "fleet_ingest_token_required": bool(getattr(app.state, "fleet_ingest_token", None)),
            "driver_vehicles_count": len(driver_tokens),
            "enrolled_driver_vehicles": sorted(driver_tokens.keys()),
            "speech_available": getattr(app.state, "stop_synthesizer", None) is not None,
            "booking_gateway_configured": getattr(app.state.recovery.saga, "gateway", None) is not None,
            "journal_enabled": hasattr(app.state, "journal"),
            "storage_backend": os.getenv("HAULOWL_STORAGE_BACKEND", "sqlite"),
        }

    @router.post("/api/auth/verify")
    async def verify_auth(body: AuthVerifyRequest):
        auth_header = f"Bearer {body.token}"
        disp = getattr(app.state, "dispatcher_token", None)
        fleet = getattr(app.state, "fleet_ingest_token", None)
        safety = getattr(app.state, "safety_token", None)
        driver_tokens: dict[str, str] = getattr(app.state, "driver_tokens", {}) or {}

        if body.role_hint in (None, "dispatcher") and authorized(auth_header, disp):
            return {
                "authenticated": True,
                "role": "dispatcher",
                "vehicle_id": None,
                "capabilities": {
                    "can_view_fleet": True,
                    "can_approve_recovery": getattr(app.state.recovery.saga, "gateway", None) is not None,
                    "can_register_profiles": fleet is None or authorized(auth_header, fleet),
                    "can_view_audit": hasattr(app.state, "journal"),
                    "can_run_simulation": True,
                },
            }

        if body.role_hint in (None, "driver"):
            if body.vehicle_id:
                expected = driver_tokens.get(body.vehicle_id)
                if authorized(auth_header, expected):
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
        session = stops_service.sessions.get(vid)
        nav_state = await nav_agent.store.get(vid)
        open_incidents = await asyncio.to_thread(app.state.incidents.list_open_incidents, vid)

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

        return {
            "profile": profile.model_dump(mode="json"),
            "policy": policy_resolved,
            "simulated": vid in app.state.simulated_vehicles,
            "telemetry": _serialize_vehicle_state(vstate),
            "temperature_history": temp_history,
            "route": session.route.model_dump(mode="json") if session else (
                nav_state.route.model_dump(mode="json") if nav_state else None
            ),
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

    @router.get("/api/dispatcher/vehicles", dependencies=[Depends(require_dispatcher)])
    async def list_vehicles():
        now = utcnow()
        profiles = await asyncio.to_thread(app.state.incidents.list_profiles)
        return await asyncio.gather(*(_build_vehicle_record(p, now) for p in profiles))

    @router.get("/api/dispatcher/vehicles/{vehicle_id}", dependencies=[Depends(require_dispatcher)])
    async def get_vehicle(vehicle_id: str):
        now = utcnow()
        profile = await asyncio.to_thread(app.state.incidents.get_profile, vehicle_id)
        if profile is None:
            raise HTTPException(404, "Vehicle profile was not found")
        record = await _build_vehicle_record(profile, now)
        all_incidents = await asyncio.to_thread(app.state.incidents.list_incidents, vehicle_id, True)
        record["incident_history"] = [i.model_dump(mode="json") for i in reversed(all_incidents)]
        return record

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
                "actor": "Agent 1 (Vehicle Monitoring)",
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
                    "actor": "Agent 5 (Rescue Coordination)",
                    "summary": f"{sig.value} confirmed (ref: {ref})",
                })
        if inc.closed_at:
            timeline.append({
                "timestamp": inc.closed_at.isoformat(),
                "type": "INCIDENT_CLOSED",
                "actor": "Agent 5 (Rescue Coordination)",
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

    @router.get("/api/dispatcher/agents", dependencies=[Depends(require_dispatcher)])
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

    @router.get("/api/driver/{vehicle_id}/overview", dependencies=[Depends(app.state.driver_access)])
    async def driver_overview(vehicle_id: str):
        now = utcnow()
        profile = await asyncio.to_thread(app.state.incidents.get_profile, vehicle_id)
        if profile is None:
            raise HTTPException(404, "Shipment profile was not found")
        record = await _build_vehicle_record(profile, now)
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
        madurai = GeoLocation(latitude=9.9252, longitude=78.1198)
        results = []
        for scenario in scenarios:
            profile = scenario.profile.model_copy(
                update={"delivery_deadline": now + timedelta(hours=3)}
            )
            vid = profile.vehicle_id
            app.state.simulated_vehicles.add(vid)
            async with app.state.monitoring.locks.setdefault(vid, asyncio.Lock()):
                await asyncio.to_thread(app.state.incidents.save_profile, profile)
            if body.assign_routes:
                trip = TripRoute(
                    route_id=f"NH44-DINDIGUL-MADURAI-{vid}",
                    polyline=[
                        dindigul,
                        GeoLocation(latitude=10.2054, longitude=77.9803),
                        GeoLocation(latitude=10.0850, longitude=77.9660),
                        madurai,
                    ],
                    full_range_km=420 if profile.powertrain.value == "DIESEL" else 280,
                    tank_capacity_liters=180 if profile.powertrain.value == "DIESEL" else None,
                    battery_capacity_kwh=240 if profile.powertrain.value == "BEV" else None,
                    max_detour_km=10,
                    minimum_rest_minutes=30,
                    mandatory_rest_by=now + timedelta(hours=2),
                )
                await app.state.driver_stops.assign(vid, trip)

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

    @router.websocket("/api/dispatcher/ws")
    async def dispatcher_ws(websocket: WebSocket):
        token = websocket.headers.get("authorization")
        if not token and (qt := websocket.query_params.get("token")):
            token = f"Bearer {qt}"
        if not authorized(token, getattr(app.state, "dispatcher_token", None)):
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
            await websocket.accept()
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

    app.include_router(router)
