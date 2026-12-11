"""Event-driven Loop A recovery pipeline and dispatcher approval gate."""

import asyncio
import logging
from typing import Literal
from uuid import uuid4

from haulowl.infra.observed import observed

from haulowl.schemas.events import DomainEvent, RiskUpdated
from haulowl.schemas.incident import IncidentStatus, UrgencyTier

from .models import PlanInspection, RescueExecution
from .saga import HELD_STATES, RecoveryConflict

log = logging.getLogger(__name__)


class RecoveryPlanningUpdated(DomainEvent):
    event_type: Literal["RecoveryPlanningUpdated"] = "RecoveryPlanningUpdated"
    inspection: PlanInspection


class RescueExecutionUpdated(DomainEvent):
    event_type: Literal["RescueExecutionUpdated"] = "RescueExecutionUpdated"
    state: str
    saga_id: str


class RecoveryService:
    def __init__(self, bus, incidents, discovery, planner, saga, clock):
        self.bus, self.incidents, self.discovery, self.planner, self.saga = bus, incidents, discovery, planner, saga
        self.clock = clock
        self.lock = asyncio.Lock()
        self.risks = {}
        self.plans = {}
        self.catalogs = {}
        self.listeners = {}
        bus.subscribe("RiskUpdated", self.on_risk)

    async def on_risk(self, event):
        if not isinstance(event, RiskUpdated):
            return
        risk = event.assessment
        async with self.lock:
            previous = self.risks.get(risk.incident_id)
            if previous is not None and previous.assessed_at > risk.assessed_at:
                return
            self.risks[risk.incident_id] = risk
            try:
                execution = await self.saga.get(risk.incident_id)
                if execution and execution.state in HELD_STATES:
                    state = execution.state
                    execution = await self.saga.verify_motion(execution, risk)
                    execution = await self.saga.check_risk_window(execution, risk)
                    if state != execution.state:
                        await self.after_execution(execution)
                        return
                if execution and execution.state == "REPLAN_REQUIRED" and execution.approved_backups:
                    await self.after_execution(execution)
                else:
                    await self.replan()
                if risk.incident_domain.value == "ROUTE_SAFETY_DELAY" or risk.evidence.get("loop_b_signals"):
                    await self.notify(risk.incident_id)
            except Exception:
                log.exception("recovery_risk_processing_failed", extra={"incident_id": risk.incident_id})

    @observed("agent4.replan")
    async def replan(self):
        now = self.clock()
        open_incidents = await asyncio.to_thread(self.incidents.list_open_incidents)
        live_ids = {item.incident_id for item in open_incidents}
        self.risks = {key: risk for key, risk in self.risks.items() if key in live_ids}
        active = await self.saga.locks.active(now)

        def occupied(resource_id, start, end, incident_id):
            return any(
                lease.provider_resource_id == resource_id and lease.incident_id != incident_id
                and lease.window_start < end and start < lease.window_end
                for lease in active
            )

        cases, catalogs, exceptional = [], {}, {}
        executions = {case.incident_id: await self.saga.get(case.incident_id) for case in open_incidents}
        busy_vehicles = {item.vehicle_id for item in executions.values() if item and item.state in HELD_STATES}
        for incident in open_incidents:
            key = incident.incident_id
            risk = self.risks.get(key)
            execution = executions[key]
            if execution and execution.state in HELD_STATES:
                if execution.state == "MANUAL_RECONCILIATION":
                    exceptional[key] = PlanInspection(escalation=self.planner.escalate(
                        key, {execution.failure_reason, "PROVIDER_RECONCILIATION_REQUIRED"} - {None}, now,
                    ))
                continue
            if risk is None or (not execution and risk.urgency_tier not in (UrgencyTier.HIGH, UrgencyTier.URGENT)):
                continue
            if not execution and risk.incident_domain.value == "ROUTE_SAFETY_DELAY" and risk.evidence.get("loop_b_signals"):
                exceptional[key] = PlanInspection(escalation=self.planner.escalate(
                    key, {"ROUTE_RISK_REQUIRES_DISPATCH_REVIEW"}, now,
                ))
                continue
            if incident.vehicle_id in busy_vehicles:
                exceptional[key] = PlanInspection(escalation=self.planner.escalate(
                    key, {"VEHICLE_HAS_ACTIVE_RESCUE"}, now,
                ))
                continue
            profile = await asyncio.to_thread(self.incidents.get_profile, incident.vehicle_id)
            if profile is None or risk.evidence.get("profile_id", profile.profile_id) != profile.profile_id:
                exceptional[key] = PlanInspection(escalation=self.planner.escalate(key, {"PROFILE_MISMATCH"}, now))
                continue
            excluded = execution.excluded_resources if execution else frozenset()
            cases.append((incident, risk, profile))
            try:
                catalogs[key] = await self.discovery.discover(incident, profile, risk, now, excluded)
            except Exception:
                log.exception("resource_discovery_failed", extra={"incident_id": key})
                cases.pop()
                exceptional[key] = PlanInspection(escalation=self.planner.escalate(
                    key, {"RESOURCE_REGISTRY_UNAVAILABLE"}, now,
                ))
        plans = await asyncio.to_thread(self.planner.optimize, cases, catalogs, now, occupied) if cases else {}
        old_plans = self.plans
        self.catalogs, self.plans = catalogs, plans | exceptional
        planning_ids = {item.incident_id for item in open_incidents if item.status != IncidentStatus.PLANNING}
        for key in plans.keys() & planning_ids:
            await asyncio.to_thread(self.incidents.set_recovery_status, key, IncidentStatus.PLANNING)
        for key in old_plans.keys() | self.plans.keys():
            current = self.plans.get(key, PlanInspection())
            if current != old_plans.get(key):
                await self.bus.publish(RecoveryPlanningUpdated(
                    event_id=uuid4().hex, incident_id=key, emitted_at=now, inspection=current,
                ))
                await self.notify(key)

    async def require_open(self, incident_id):
        incident = await asyncio.to_thread(self.incidents.get_incident, incident_id)
        if incident is None:
            raise KeyError(incident_id)
        if incident.status == IncidentStatus.CLOSED:
            raise RecoveryConflict("Incident is already closed")
        return incident

    @observed("dispatcher.approve_recovery", kind="decision")
    async def approve(self, incident_id, plan_id, backup_ids):
        async with self.lock:
            incident = await self.require_open(incident_id)
            execution = await self.saga.get(incident_id)
            if execution and execution.state in HELD_STATES:
                if execution.plan_id == plan_id:
                    return execution
                raise RecoveryConflict("This incident already has an active recovery")
            await self.replan()
            inspection = self.plans.get(incident_id)
            all_options = [
                *([inspection.recommendation] if inspection and inspection.recommendation else []),
                *(inspection.alternatives if inspection else []),
            ]
            plan = next((item for item in all_options if item.plan_id == plan_id), None)
            if plan is None:
                raise RecoveryConflict("Selected plan changed or is no longer feasible")
            available_backups = {
                item.plan_id: item.total_estimated_cost_inr
                for item in all_options
                if item.plan_id != plan.plan_id
            }
            if set(backup_ids) - available_backups.keys():
                raise RecoveryConflict("One or more backup plans are no longer available")
            approved = {key: available_backups[key] for key in backup_ids}
            execution = await self.saga.start(incident, plan, approved, self.catalogs[incident_id], execution)
            return await self.after_execution(execution)

    @observed("agent5.provider_update", kind="handoff")
    async def provider_update(self, incident_id, update):
        async with self.lock:
            execution = await self.saga.get(incident_id)
            if execution is None:
                raise KeyError(incident_id)
            if update.event_id in execution.received_events:
                if execution.received_events[update.event_id] != update:
                    raise RecoveryConflict("Provider event ID already used for different evidence")
                return execution
            before = execution.state
            execution = await self.saga.signal(execution, update)
            if update.signal.value in ("ACCEPTED", "REJECTED", "CANCELLED"):
                delivery_receipt = getattr(self.saga.gateway, "delivery_receipt", None)
                if delivery_receipt:
                    try:
                        await delivery_receipt(update.booking_id, update.resource_id, update.signal.value)
                    except Exception:
                        log.exception("provider_delivery_receipt_failed", extra={"incident_id": incident_id})
            if execution.state == "REPLAN_REQUIRED" or execution.state != before:
                return await self.after_execution(execution)
            await self.execution_changed(execution)
            return execution

    async def after_execution(self, execution):
        while True:
            try:
                await self.execution_changed(execution)
                await self.replan()
            except Exception:
                log.exception("recovery_replan_after_execution_failed", extra={"incident_id": execution.incident_id})
                return execution
            if execution.state != "REPLAN_REQUIRED":
                return execution
            inspection = self.plans.get(execution.incident_id)
            option = inspection.recommendation if inspection else None
            if option is None or option.total_estimated_cost_inr > execution.approved_backups.get(option.plan_id, -1):
                return execution
            remaining = dict(execution.approved_backups)
            del remaining[option.plan_id]
            incident = await self.require_open(execution.incident_id)
            execution = await self.saga.start(
                incident, option, remaining, self.catalogs[execution.incident_id], execution,
            )

    @observed("agent5.watch")
    async def watch(self):
        async with self.lock:
            for incident in await asyncio.to_thread(self.incidents.list_open_incidents):
                execution = await self.saga.get(incident.incident_id)
                if execution is None:
                    continue
                try:
                    before = execution.state
                    updated = await self.saga.watchdog(execution)
                    if updated.state != before:
                        await self.after_execution(updated)
                except Exception:
                    log.exception("recovery_watchdog_failed", extra={"incident_id": incident.incident_id})

    async def inspection(self, incident_id):
        incident = await asyncio.to_thread(self.incidents.get_incident, incident_id)
        if incident is None:
            raise KeyError(incident_id)
        execution = await self.saga.get(incident_id)
        risk = self.risks.get(incident_id)
        return {
            "incident_status": incident.status.value,
            "risk": risk.model_dump(mode="json") if risk else None,
            "planning": self.plans.get(incident_id, PlanInspection()).model_dump(mode="json"),
            "execution": self.public_execution(execution),
        }

    @staticmethod
    def public_execution(execution: RescueExecution | None):
        if execution is None:
            return None
        return execution.model_dump(mode="json", exclude={
            "bookings": {"__all__": {"owner_token", "lock_id"}},
            "providers": True, "received_events": True, "lock_tokens": True,
        })

    async def execution_changed(self, execution):
        if execution.state in HELD_STATES:
            await asyncio.to_thread(self.incidents.set_recovery_status, execution.incident_id, IncidentStatus.EXECUTING)
        elif execution.state == "REPLAN_REQUIRED":
            await asyncio.to_thread(self.incidents.set_recovery_status, execution.incident_id, IncidentStatus.PLANNING)
        log.info("rescue_execution_updated", extra={
            "incident_id": execution.incident_id, "saga_id": execution.saga_id, "state": execution.state,
        })
        await self.bus.publish(RescueExecutionUpdated(
            event_id=uuid4().hex, incident_id=execution.incident_id, vehicle_id=execution.vehicle_id,
            emitted_at=self.clock(), state=execution.state, saga_id=execution.saga_id,
        ))
        await self.notify(execution.incident_id)

    async def notify(self, incident_id):
        listeners = self.listeners.get(incident_id, ())
        if listeners:
            snapshot = await self.inspection(incident_id)
            for queue in tuple(listeners):
                if queue.full():
                    queue.get_nowait()
                queue.put_nowait(snapshot)
