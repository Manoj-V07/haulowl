"""Agent 2. Match incident domains to deterministic LangGraph evaluations."""

import asyncio
import logging
from datetime import datetime, timedelta
from math import isfinite
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from haulowl.infra.observed import observed

from haulowl.policy.profile_policy import ProfilePolicy
from haulowl.schemas.events import GeoLocation, IncidentOpened, IncidentUpdated, RiskUpdated
from haulowl.schemas.incident import IncidentDomain as Domain
from haulowl.schemas.incident import IncidentRecord, RiskAssessment
from haulowl.schemas.profile import VehicleShipmentProfile

from .bev_reachability_scorer import nearest_compatible, reserve_margin
from .cargo_ttb_scorer import cargo_tier, thermal_projection
from .sla_breakdown_scorer import score_breakdown

log = logging.getLogger(__name__)


class AssessmentState(TypedDict, total=False):
    incident: IncidentRecord
    profile: VehicleShipmentProfile
    now: datetime
    assessment: RiskAssessment


class RiskAssessmentAgent:
    def __init__(self, bus, temperatures, chargers, policy_for, incidents):
        self.bus = bus
        self.temperatures = temperatures
        self.chargers = chargers
        self.policy_for = policy_for
        self.incidents = incidents
        graph = StateGraph(AssessmentState)
        graph.add_node("evaluate", self.evaluate)
        graph.add_edge(START, "evaluate")
        graph.add_edge("evaluate", END)
        self.graph = graph.compile()
        bus.subscribe("IncidentOpened", self.handle)
        bus.subscribe("IncidentUpdated", self.handle)

    async def handle(self, event):
        if not isinstance(event, (IncidentOpened, IncidentUpdated)):
            raise TypeError("Expected a typed incident event")
        profile_data = event.payload.get("profile")
        profile = (
            VehicleShipmentProfile.model_validate(profile_data) if profile_data else
            await asyncio.to_thread(self.incidents.get_profile, event.incident.vehicle_id)
        )
        if profile is None or profile.vehicle_id != event.incident.vehicle_id:
            raise ValueError("Incident is missing a matching shipment profile")
        result = await self.graph.ainvoke({
            "incident": event.incident, "profile": profile, "now": event.emitted_at,
        })
        assessment = result["assessment"]
        log.info("risk_assessed", extra={
            "vehicle_id": assessment.vehicle_id, "incident_id": assessment.incident_id,
            "urgency": assessment.urgency_tier.value, "domain": assessment.incident_domain.value,
        })
        await self.bus.publish(RiskUpdated(
            event_id=f"risk:{event.event_id}", vehicle_id=assessment.vehicle_id,
            incident_id=assessment.incident_id, emitted_at=assessment.assessed_at,
            assessment=assessment,
        ), raise_on_error=True)

    @observed("agent2.evaluate_risk")
    async def evaluate(self, state: AssessmentState):
        incident, profile, now = state["incident"], state["profile"], state["now"]
        domain = incident.incident_domain
        policy = self.policy_for(profile)
        resolved = ProfilePolicy.resolve(profile)
        evidence = dict(incident.latest_payload.get("evidence", {}))
        evidence.update(
            latitude=incident.latitude, longitude=incident.longitude, profile_id=profile.profile_id,
            body_type=profile.body_type.value, powertrain=profile.powertrain.value,
            cargo_category=profile.cargo.category.value, fault_codes=incident.fault_codes,
        )
        metrics = {}
        loop_signals = evidence.get("loop_b_signals", {})
        if domain in (Domain.MECHANICAL_BREAKDOWN, Domain.ROUTE_SAFETY_DELAY):
            if domain == Domain.ROUTE_SAFETY_DELAY and loop_signals:
                projected = max(item["delay_minutes"] + (
                    evidence["remaining_transit_minutes"] if evidence.get("remaining_transit_minutes") is not None
                    else item["remaining_transit_minutes"] or 0
                ) for item in loop_signals.values())
                evidence["projected_transit_with_delay_minutes"] = projected
                evidence["remaining_transit_minutes"] = projected
            tier, reasons, slack = score_breakdown(profile.delivery_deadline, now, evidence, policy)
            if domain == Domain.ROUTE_SAFETY_DELAY and loop_signals:
                reasons.extend(sorted(loop_signals))
                if slack <= 0:
                    tier = "URGENT"
                    reasons.append("PROJECTED_DELIVERY_BREACH")
            if domain == Domain.ROUTE_SAFETY_DELAY and reasons == ["BREAKDOWN_REPORTED"]:
                reasons = ["ROUTE_DELAY_REPORTED"]
            metrics["deadline_slack_min"] = slack
            hazard = evidence.get("roadside_hazard")
            if hazard is not None:
                evidence["roadside_hazard_score"] = policy.high_score if hazard else policy.low_score
        elif domain == Domain.ENERGY_RANGE_RISK and "NO_REACHABLE_ENERGY_STOP" in loop_signals:
            tier, reasons = "URGENT", ["NO_REACHABLE_ENERGY_STOP", "STRANDING_RISK"]
        elif domain == Domain.ENERGY_RANGE_RISK and "bev_reachability" in resolved.active_risk_evaluators:
            tier, reason, margin = await self.energy(incident, profile, resolved, policy, evidence)
            reasons = [reason]
            metrics["reserve_margin_km"] = margin
        elif domain == Domain.CARGO_THERMAL_FAULT and resolved.requires_cargo_ttb_check:
            tier, reason, ttb = await self.thermal(profile, now, policy, evidence)
            reasons = [reason]
            metrics["time_to_breach_min"] = ttb
            evidence["thermal_reason"] = reason
        elif domain == Domain.SECURITY_TAMPER:
            sensitive = resolved.theft_sensitivity_high or resolved.has_hazmat_route_restrictions
            tier = "HIGH" if sensitive else "MEDIUM"
            reasons = ["SENSITIVE_CARGO_SECURITY" if sensitive else "CARGO_SECURITY_REPORT"]
        else:
            tier, reasons = "MEDIUM", ["DRIVER_REPORTED_CONDITION_WITHOUT_PROFILE_EVALUATOR"]
        if resolved.requires_cargo_ttb_check and domain in (Domain.MECHANICAL_BREAKDOWN, Domain.ENERGY_RANGE_RISK):
            thermal_tier, reason, ttb = await self.thermal(profile, now, policy, evidence)
            evidence["thermal_reason"] = reason
            metrics["time_to_breach_min"] = ttb
            reasons.append(reason)
            if getattr(policy, f"{thermal_tier.lower()}_score") > getattr(policy, f"{tier.lower()}_score"):
                tier = thermal_tier
        if evidence.get("missing_required_telemetry"):
            reasons.append("DEGRADED_TELEMETRY")
        return {"assessment": RiskAssessment(
            incident_id=incident.incident_id, vehicle_id=incident.vehicle_id, incident_domain=domain,
            assessed_at=now, urgency_tier=tier, risk_score=getattr(policy, f"{tier.lower()}_score"),
            reason_codes=reasons, evidence=evidence, **metrics,
        )}

    @observed("agent2.energy_reachability")
    async def energy(self, incident, profile, resolved, policy, evidence):
        remaining = evidence.get("estimated_range_km")
        soc = evidence.get("battery_soc_pct")
        reserve = profile.safety_reserve
        evidence.update(min_range_reserve_km=reserve.min_range_reserve_km,
                        min_soc_reserve_pct=reserve.min_soc_reserve_pct)
        if remaining is None or evidence.get("gps_source") != "recent":
            return "HIGH", "REACHABILITY_INPUT_UNAVAILABLE", None
        if remaining == 0 or soc == 0:
            return "URGENT", "BATTERY_DEPLETED", None
        if reserve.min_soc_reserve_pct is not None and soc is None:
            return "HIGH", "SOC_RESERVE_UNVERIFIED", None
        if soc is not None and reserve.min_soc_reserve_pct is not None and soc < reserve.min_soc_reserve_pct:
            below_soc_reserve = True
        else:
            below_soc_reserve = False
        try:
            candidates = await asyncio.wait_for(
                self.chargers.candidates(profile, GeoLocation(
                    latitude=incident.latitude, longitude=incident.longitude,
                )),
                policy.dependency_timeout_seconds,
            )
        except Exception:
            log.warning("charger_assessment_lookup_failed", extra={"vehicle_id": profile.vehicle_id}, exc_info=True)
            if below_soc_reserve or remaining < reserve.min_range_reserve_km:
                return "URGENT", "VEHICLE_BELOW_RESERVE", None
            return "HIGH", "CHARGER_LOOKUP_UNAVAILABLE", None
        station = nearest_compatible(candidates, resolved.required_charger_connectors, profile.dimensions_weight)
        if station is None:
            return "URGENT", "NO_COMPATIBLE_CORRIDOR_CHARGER", None
        evidence.update(charger_id=station.charger_id, charger_distance_km=station.route_distance_km)
        margin = reserve_margin(remaining, soc, station.route_distance_km, reserve)
        if margin < 0 or below_soc_reserve:
            return "URGENT", "STRANDING_RISK", margin if isfinite(margin) else None
        return "LOW", "CHARGER_REACHABLE_WITH_RESERVE", margin

    @observed("agent2.thermal_projection")
    async def thermal(self, profile, now, policy, evidence):
        cargo = profile.cargo
        evidence.update(min_temp_c=cargo.min_temp_c, max_temp_c=cargo.max_temp_c,
                        max_exposure_minutes=cargo.max_exposure_minutes)
        temp = evidence.get("cargo_temp_c")
        observed = evidence.get("temperature_observed_at")
        if temp is None or observed is None:
            return "HIGH", "CARGO_TEMPERATURE_UNAVAILABLE", None
        stamp = datetime.fromisoformat(observed)
        start = stamp - timedelta(minutes=policy.thermal_window_minutes)
        try:
            samples = await asyncio.wait_for(
                self.temperatures.recent(profile.vehicle_id, profile.profile_id, start, stamp),
                policy.dependency_timeout_seconds,
            )
        except Exception:
            log.warning("temperature_assessment_history_unavailable", extra={"vehicle_id": profile.vehicle_id}, exc_info=True)
            samples = []
        if not samples or samples[-1][0] < stamp:
            samples.append((stamp, temp))
        slope, ttb = thermal_projection(samples, cargo)
        evidence.update(thermal_slope_c_per_min=slope, thermal_sample_count=len(samples))
        if ttb == 0:
            return "URGENT", "CARGO_THRESHOLD_REACHED", ttb
        if ttb is None:
            if slope is None:
                return "MEDIUM", "THERMAL_TREND_UNAVAILABLE", None
            tier = "MEDIUM" if evidence.get("reefer_fault_codes") else "LOW"
            return tier, "NO_PROJECTED_BREACH", None
        ttb = max(0, ttb - max(0, (now - stamp).total_seconds() / 60))
        return cargo_tier(ttb, policy), "PROJECTED_CARGO_BREACH", ttb
