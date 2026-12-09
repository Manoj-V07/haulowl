"""Agent 5. Checkpointed reservations, bookings, and verified rescue milestones."""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import TypedDict
from uuid import uuid4

from langgraph.graph import END, START, StateGraph

from haulowl.infra.lock_manager import ResourceLockConflictError
from haulowl.infra.observed import observed
from haulowl.schemas.incident import ResourceCategory as Category, RecoveryWorkflowType as Workflow

from .booking import RetryableBookingError
from .discovery import distance_km
from .models import Booking, BookingState, ProviderSignal as Signal, RescueExecution

log = logging.getLogger(__name__)

EXECUTING = frozenset({"RESERVING", "BOOKING", "AWAITING_ACCEPTANCE", "IN_PROGRESS"})
HELD_STATES = EXECUTING | {"CANCELLATION_PENDING", "MANUAL_RECONCILIATION", "CLOSING"}
# Leave room for PostgreSQL to render the timestamp in any session time zone.
UNTIL_RECONCILED = datetime(9999, 1, 1, tzinfo=timezone.utc)


class RecoveryConflict(ValueError):
    """A request conflicts with the current incident or booking lifecycle."""


class Checkpoint(TypedDict, total=False):
    execution: dict


def checkpoint_node(state: Checkpoint) -> Checkpoint:
    return {}


class RescueCoordinationAgent:
    def __init__(
        self, incidents, locks, gateway, checkpointer, clock, *, acceptance_seconds=120,
        resume_speed_kmh=5, resume_distance_km=0.1,
    ):
        self.incidents, self.locks, self.gateway, self.clock = incidents, locks, gateway, clock
        self.acceptance_seconds = acceptance_seconds
        self.resume_speed_kmh, self.resume_distance_km = resume_speed_kmh, resume_distance_km
        graph = StateGraph(Checkpoint)
        graph.add_node("checkpoint", checkpoint_node)
        graph.add_edge(START, "checkpoint")
        graph.add_edge("checkpoint", END)
        self.graph = graph.compile(checkpointer=checkpointer)

    @staticmethod
    def config(incident_id):
        return {"configurable": {"thread_id": incident_id, "checkpoint_ns": ""}}

    async def get(self, incident_id):
        snapshot = await self.graph.aget_state(self.config(incident_id))
        values = snapshot.values
        return RescueExecution.model_validate(values["execution"]) if values.get("execution") else None

    async def save(self, execution):
        execution.updated_at = self.clock()
        await self.graph.aupdate_state(
            self.config(execution.incident_id), {"execution": execution.model_dump(mode="json")}, as_node="checkpoint",
        )

    async def start(self, incident, option, approved_backups, catalog, previous=None):
        if self.gateway is None:
            raise RecoveryConflict("A booking gateway must be configured before approving a plan")
        now = self.clock()
        duration = timedelta(minutes=option.commitment_minutes)
        saga = RescueExecution(
            saga_id=uuid4().hex, incident_id=incident.incident_id, plan_id=option.plan_id,
            workflow_type=option.workflow_type, vehicle_id=incident.vehicle_id,
            option=option, approved_backups=approved_backups,
            providers={p.resource_id: p for p in catalog.providers if p.resource_id in option.assigned_resource_ids},
            state="RESERVING", updated_at=now, acceptance_deadline=now + timedelta(seconds=self.acceptance_seconds),
            execution_deadline=now + duration, latitude=incident.latitude, longitude=incident.longitude,
            cargo_deadline=(
                now + timedelta(minutes=option.cargo_safe_minutes + option.cargo_margin_min)
                if option.cargo_margin_min is not None else None
            ),
            excluded_resources=set(previous.excluded_resources) if previous else set(),
            received_events=dict(previous.received_events) if previous else {},
        )
        await self.save(saga)
        try:
            for resource in sorted(option.assigned_resource_ids):
                booking_id = f"{saga.saga_id}-{resource}"
                # Deterministic ownership allows recovery of a lease committed immediately before a crash.
                lease = await self.locks.acquire(
                    provider_resource_id=resource, incident_id=incident.incident_id,
                    window_start=now, window_end=UNTIL_RECONCILED,
                    ttl_seconds=int((UNTIL_RECONCILED - now).total_seconds()), now=now,
                    owner_token=booking_id,
                )
                saga.bookings.append(Booking(
                    booking_id=booking_id, resource_id=resource, lock_id=lease.lock_id, owner_token=lease.owner_token,
                ))
                await self.save(saga)
        except ResourceLockConflictError:
            saga.excluded_resources.add(resource)
            return await self.fail(saga, "RESOURCE_RESERVATION_CONFLICT")
        except Exception:
            log.exception("rescue_reservation_failed", extra={"incident_id": incident.incident_id})
            return await self.fail(saga, "RESOURCE_RESERVATION_FAILED")
        saga.state = "BOOKING"
        await self.save(saga)
        return await self.dispatch(saga)

    @observed("agent5.dispatch_booking")
    async def dispatch(self, saga):
        try:
            for booking in saga.bookings:
                if booking.state in (BookingState.RESERVED, BookingState.REQUESTED):
                    deadline = min(saga.acceptance_deadline, saga.execution_deadline,
                                   saga.cargo_deadline or saga.acceptance_deadline)
                    if self.clock() >= deadline:
                        saga.excluded_resources.update(
                            item.resource_id for item in saga.bookings if item.state != BookingState.ACCEPTED
                        )
                        return await self.fail(saga, "PROVIDER_ACCEPTANCE_TIMEOUT")
                    booking.state = BookingState.REQUESTED
                    await self.save(saga)
                    await self.gateway.book(
                        booking.booking_id, booking.resource_id, saga.option.model_dump(mode="json"),
                    )
        except RetryableBookingError:
            # State and reservation are already durable. The watchdog rechecks all deadlines.
            return saga
        except Exception:
            log.exception("rescue_dispatch_failed", extra={"incident_id": saga.incident_id})
            saga.excluded_resources.add(booking.resource_id)
            return await self.fail(saga, "BOOKING_DELIVERY_FAILED")
        saga.state = "AWAITING_ACCEPTANCE"
        await self.save(saga)
        return saga

    async def fail(self, saga, reason, terminal_booking=None):
        saga.failure_reason = reason
        if terminal_booking is not None:
            terminal_booking.state = BookingState.CANCELLED
            saga.excluded_resources.add(terminal_booking.resource_id)
        irreversible = bool(set(saga.workstream_evidence) & {
            Signal.TOW_PICKED_UP, Signal.TOW_DROPPED_OFF, Signal.CARGO_HANDOVER,
            Signal.CARGO_DELIVERED, Signal.STORAGE_INTAKE, Signal.REPAIR_COMPLETE,
        })
        if irreversible:
            saga.state = "MANUAL_RECONCILIATION"
            await self.save(saga)
            if terminal_booking is not None:
                await self.release(terminal_booking)
            return saga
        saga.state = "CANCELLATION_PENDING"
        await self.save(saga)
        return await self.cancel_bookings(saga)

    async def release(self, booking):
        await self.locks.release(booking.lock_id, booking.owner_token)

    async def cancel_bookings(self, saga):
        known = {booking.lock_id for booking in saga.bookings}
        for lease in await self.locks.active(self.clock()):
            if (lease.incident_id == saga.incident_id and lease.owner_token.startswith(f"{saga.saga_id}-")
                    and lease.lock_id not in known):
                await self.locks.release(lease.lock_id, lease.owner_token)
        pending = False
        for booking in saga.bookings:
            if booking.state in (BookingState.REQUESTED, BookingState.ACCEPTED):
                try:
                    confirmed = await self.gateway.cancel(booking.booking_id, booking.resource_id)
                except Exception:
                    log.exception("provider_cancellation_unconfirmed", extra={"booking_id": booking.booking_id})
                    confirmed = False
                if not confirmed:
                    pending = True
                    continue
            booking.state = BookingState.CANCELLED
            await self.save(saga)
            await self.release(booking)
        if not pending:
            saga.state = "REPLAN_REQUIRED"
            await self.save(saga)
        return saga

    async def finish(self, saga):
        saga.state = "CLOSING"
        await self.save(saga)
        for booking in saga.bookings:
            await self.release(booking)
        incident = await asyncio.to_thread(self.incidents.get_incident, saga.incident_id)
        if incident.closed_at is None:
            await asyncio.to_thread(self.incidents.close_incident, saga.incident_id, self.clock())
        saga.state = "CLOSED"
        await self.save(saga)
        return saga

    async def signal(self, saga, update):
        if update.event_id in saga.received_events:
            if saga.received_events[update.event_id] != update:
                raise RecoveryConflict("Provider event ID already used for different evidence")
            return saga
        booking = next((item for item in saga.bookings if item.booking_id == update.booking_id), None)
        if booking is None or booking.resource_id != update.resource_id:
            raise RecoveryConflict("Signal does not match an active booking")
        provider = saga.providers[booking.resource_id]
        if saga.state == "CANCELLATION_PENDING" and update.signal in (Signal.REJECTED, Signal.CANCELLED):
            saga.received_events[update.event_id] = update
            return await self.fail(saga, saga.failure_reason or update.signal.value, booking)
        if (saga.state not in (EXECUTING | {"MANUAL_RECONCILIATION"})
                or booking.state not in (BookingState.REQUESTED, BookingState.ACCEPTED)):
            raise RecoveryConflict("Booking is no longer taking execution updates")
        if update.signal in (Signal.REJECTED, Signal.CANCELLED):
            saga.received_events[update.event_id] = update
            return await self.fail(saga, f"PROVIDER_{update.signal.value}", booking)
        now = self.clock()
        if update.signal == Signal.ACCEPTED:
            if booking.state == BookingState.REQUESTED and now >= min(saga.acceptance_deadline, saga.execution_deadline):
                saga.received_events[update.event_id] = update
                booking.state = BookingState.ACCEPTED
                saga.excluded_resources.add(booking.resource_id)
                return await self.fail(saga, "PROVIDER_ACCEPTANCE_TIMEOUT")
            booking.state = BookingState.ACCEPTED
            if saga.state != "MANUAL_RECONCILIATION" and all(item.state == BookingState.ACCEPTED for item in saga.bookings):
                saga.state = "IN_PROGRESS"
        elif update.signal == Signal.ETA_UPDATED:
            if update.eta_minutes is None:
                raise RecoveryConflict("An ETA update requires eta_minutes")
            limits = [saga.execution_deadline]
            if saga.cargo_deadline is not None and provider.category in (
                Category.MECHANIC, Category.REPLACEMENT_TRUCK, Category.TRANSFER_VEHICLE,
            ):
                limits.append(saga.cargo_deadline)
            predicted = now + timedelta(minutes=update.eta_minutes + provider.duration_min)
            thermal_late = len(limits) > 1 and predicted >= limits[-1]
            if predicted > limits[0] or thermal_late:
                saga.received_events[update.event_id] = update
                saga.excluded_resources.add(booking.resource_id)
                return await self.fail(saga, "PROVIDER_ETA_OUTSIDE_SAFE_WINDOW")
        else:
            if booking.state != BookingState.ACCEPTED:
                raise RecoveryConflict("Milestones require an accepted booking")
            self.record_milestone(saga, update, provider.category, now)
        saga.received_events[update.event_id] = update
        await self.save(saga)
        return await self.finish(saga) if saga.can_close() else saga

    @staticmethod
    def record_milestone(saga, update, category, now):
        signal = update.signal
        workflow = saga.workflow_type
        rules = {
            Signal.REPAIR_COMPLETE: {Category.MECHANIC, Category.MOBILE_EV_CHARGER},
            Signal.TOW_PICKED_UP: {Category.TOW_TRUCK},
            Signal.TOW_DROPPED_OFF: {Category.TOW_TRUCK},
            Signal.LOAD_HANDOFF: {Category.TOW_TRUCK},
            Signal.CARGO_HANDOVER: {Category.REPLACEMENT_TRUCK, Category.TRANSFER_VEHICLE},
            Signal.CARGO_DELIVERED: {Category.REPLACEMENT_TRUCK},
            Signal.STORAGE_INTAKE: {Category.COLD_STORAGE, Category.CROSS_DOCK_WAREHOUSE},
        }
        if category not in rules.get(signal, set()) or not (update.evidence_ref or "").strip():
            raise RecoveryConflict("Milestone requires a matching provider and evidence reference")
        if signal == Signal.LOAD_HANDOFF and workflow != Workflow.TOW_ONLY:
            raise RecoveryConflict("Load handoff is a tow-only milestone")
        if signal == Signal.CARGO_DELIVERED and saga.option.staged_storage:
            raise RecoveryConflict("Staged cargo requires storage intake")
        m = saga.milestones
        if signal == Signal.TOW_DROPPED_OFF and not m.tow_pickup_confirmed:
            raise RecoveryConflict("Tow pickup must precede drop-off")
        if signal in (Signal.CARGO_DELIVERED, Signal.STORAGE_INTAKE) and Signal.CARGO_HANDOVER not in saga.workstream_evidence:
            raise RecoveryConflict("Cargo handover must precede receipt")
        saga.workstream_evidence[signal] = update.evidence_ref
        if signal == Signal.REPAIR_COMPLETE:
            if not m.repair_or_charge_completed:
                saga.service_completed_at = now
            m.repair_or_charge_completed = True
        elif signal == Signal.TOW_PICKED_UP:
            m.tow_pickup_confirmed = True
        elif signal == Signal.TOW_DROPPED_OFF:
            m.disabled_vehicle_recovered = True
        elif signal == Signal.LOAD_HANDOFF:
            m.load_handoff_confirmed = True
        elif signal in (Signal.CARGO_DELIVERED, Signal.STORAGE_INTAKE):
            m.cargo_handed_over_or_delivered = True

    async def verify_motion(self, saga, risk):
        evidence = risk.evidence
        observed_at = evidence.get("gps_observed_at")
        if (
            saga.state not in EXECUTING or saga.service_completed_at is None
            or risk.vehicle_id != saga.vehicle_id or evidence.get("gps_source") != "recent"
            or not observed_at or datetime.fromisoformat(observed_at) <= saga.service_completed_at
            or evidence.get("ignition_on") is not True
            or (evidence.get("speed_kmh") or 0) < self.resume_speed_kmh
            or evidence.get("latitude") is None or evidence.get("longitude") is None
        ):
            return saga
        if distance_km(saga.latitude, saga.longitude, evidence["latitude"], evidence["longitude"]) < self.resume_distance_km:
            return saga
        saga.milestones.trip_resumed_confirmed = True
        await self.save(saga)
        return await self.finish(saga) if saga.can_close() else saga

    async def check_risk_window(self, saga, risk):
        if saga.state not in EXECUTING:
            return saga
        if risk.deadline_slack_min is not None and (
            risk.assessed_at + timedelta(minutes=risk.deadline_slack_min) < saga.execution_deadline
        ):
            return await self.fail(saga, "REVISED_DELIVERY_WINDOW")
        if not self.cargo_protected(saga) and risk.time_to_breach_min is not None:
            cutoff = risk.assessed_at + timedelta(minutes=risk.time_to_breach_min)
            if saga.cargo_deadline is None or cutoff < saga.cargo_deadline:
                saga.cargo_deadline = cutoff
                projected = (
                    saga.execution_deadline - timedelta(minutes=saga.option.commitment_minutes)
                    + timedelta(minutes=saga.option.cargo_safe_minutes or saga.option.commitment_minutes)
                )
                if projected >= cutoff:
                    return await self.fail(saga, "REVISED_CARGO_WINDOW")
                await self.save(saga)
        return saga

    @staticmethod
    def cargo_protected(saga):
        return Signal.CARGO_HANDOVER in saga.workstream_evidence or saga.milestones.repair_or_charge_completed

    async def watchdog(self, saga):
        now = self.clock()
        if saga.state == "RESERVING":
            return await self.fail(saga, "INTERRUPTED_RESERVATION")
        if saga.state == "CANCELLATION_PENDING":
            return await self.cancel_bookings(saga)
        if saga.state == "CLOSING":
            return await self.finish(saga)
        if saga.state in EXECUTING and saga.cargo_deadline and now >= saga.cargo_deadline and not self.cargo_protected(saga):
            return await self.fail(saga, "CARGO_SAFE_WINDOW_EXPIRED")
        if saga.state in ("BOOKING", "AWAITING_ACCEPTANCE") and now >= min(
            saga.acceptance_deadline, saga.execution_deadline,
        ):
            saga.excluded_resources.update(
                item.resource_id for item in saga.bookings if item.state != BookingState.ACCEPTED
            )
            return await self.fail(saga, "PROVIDER_ACCEPTANCE_TIMEOUT")
        if saga.state == "BOOKING":
            return await self.dispatch(saga)
        if saga.state == "IN_PROGRESS" and now >= saga.execution_deadline:
            return await self.fail(saga, "RECOVERY_EXECUTION_TIMEOUT")
        return saga
