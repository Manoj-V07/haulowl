"""Per-vehicle coordination, proactive triggers, and the confirmation gate."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

from haulowl.infra.observed import observed

from haulowl.phase1.monitor import InputError
from haulowl.schemas.events import TelemetryTick
from haulowl.schemas.profile import Powertrain

from .language import explanation_lines
from .models import DriverRouteAssigned, DriverWaypointsConfirmed, StopCard, StopIntent, TripRoute
from .planning import energy_state

log = logging.getLogger(__name__)


class StopConflict(RuntimeError):
    """The current trip, telemetry, or available stops no longer match a proposal."""


class StopDependencyUnavailable(RuntimeError):
    """An inventory, routing, or delivery dependency failed."""


@dataclass
class DriverSession:
    route: TripRoute
    profile_id: str
    card: StopCard | None = None
    low: bool = False
    last_intent: StopIntent | None = None
    last_language: str | None = None
    confirmation: DriverWaypointsConfirmed | None = None


class CorridorChargerLookup:
    def __init__(self, routes, fallback, clock):
        self.routes, self.fallback, self.clock = routes, fallback, clock
        self.agent = None

    async def candidates(self, profile, location):
        session = self.routes.get(profile.vehicle_id)
        if self.agent and session and session.profile_id == profile.profile_id:
            return await self.agent.charger_lookup(profile, session.route, location, self.clock())
        return await self.fallback.candidates(profile, location)


class DriverStopService:
    def __init__(self, bus, monitor, fuel, food, policy, clock, routes, formatter=None):
        self.bus, self.monitor, self.fuel, self.food = bus, monitor, fuel, food
        self.policy, self.clock, self.sessions, self.formatter = policy, clock, routes, formatter
        self.locks = {}
        bus.subscribe("TelemetryAccepted", self.on_telemetry)

    def lock_for(self, vehicle):
        return self.locks.setdefault(vehicle, asyncio.Lock())

    async def profile(self, vehicle):
        profile = await asyncio.to_thread(self.monitor.incidents.get_profile, vehicle)
        if profile is None:
            raise KeyError(vehicle)
        if profile.powertrain not in (Powertrain.DIESEL, Powertrain.BEV):
            raise InputError("Stop planning supports diesel and battery electric trucks")
        return profile

    async def assign(self, vehicle, route):
        async with self.lock_for(vehicle):
            profile = await self.profile(vehicle)
            current = self.sessions.get(vehicle)
            if current is None or current.profile_id != profile.profile_id or current.route != route:
                await self.bus.publish(DriverRouteAssigned(
                    event_id=str(uuid4()), emitted_at=self.clock(), vehicle_id=vehicle,
                    profile_id=profile.profile_id, route=route,
                ), raise_on_error=True)
                self.sessions[vehicle] = DriverSession(route, profile.profile_id)
            return route

    async def context(self, vehicle):
        profile = await self.profile(vehicle)
        session = self.sessions.get(vehicle)
        if session is None or session.profile_id != profile.profile_id:
            raise StopConflict("Assign the active shipment route before requesting stops")
        return profile, session

    def snapshot(self, profile, now):
        state = self.monitor.vehicles.get(profile.vehicle_id)
        policy = self.monitor.policy_for(profile)
        if state is None or state.profile_id != profile.profile_id or state.last_tick is None:
            return None
        if not self.monitor.fresh_gps(state, now, policy):
            return None
        fields = ("estimated_range_km", "fuel_level_liters", "battery_soc_pct")
        return TelemetryTick(
            vehicle_id=profile.vehicle_id, timestamp=state.last_tick, location=state.gps[1],
            **{name: self.monitor.reading(state, name, now, policy) for name in fields},
        )

    def low_range(self, profile, tick, state):
        if state and state.safe_reach <= self.policy.low_range_km:
            return True
        if profile.powertrain == Powertrain.BEV:
            return tick.battery_soc_pct is not None and tick.battery_soc_pct <= self.policy.low_soc_pct
        return tick.fuel_level_liters is not None and tick.fuel_level_liters <= self.policy.low_fuel_liters

    async def on_telemetry(self, event):
        if event.replay:
            return
        vehicle = event.tick.vehicle_id
        if vehicle not in self.sessions:
            return
        async with self.lock_for(vehicle):
            try:
                profile, session = await self.context(vehicle)
            except (KeyError, InputError, StopConflict):
                return
            now = self.clock()
            tick = self.snapshot(profile, now)
            if tick is None or tick.timestamp != event.tick.timestamp:
                return
            state = energy_state(profile, session.route, tick)
            if not self.low_range(profile, tick, state):
                if state is not None:
                    session.low = False
                return
            if not session.low:
                previous = session.last_intent or StopIntent()
                request = self.with_rest_requirement(previous.model_copy(update={"energy": "auto"}), session.route)
                language = session.last_language or ("ta" if profile.preferred_language.startswith("ta") else "en")
                session.card = await self.build(profile, session, tick, request, language, "low_range", now)
                session.confirmation = None
                session.low = True

    async def calculate(self, profile, route, tick, intent, now):
        state = energy_state(profile, route, tick)
        if state is None:
            return 0.0, [], self.food.plans(profile, route, [], {}, now, state, intent, [])
        try:
            async with asyncio.timeout(self.monitor.policy_for(profile).dependency_timeout_seconds):
                pois, positions = await self.fuel.corridor(profile, route, tick.location)
        except Exception as exc:
            raise StopDependencyUnavailable("Corridor inventory or truck routing is temporarily unavailable") from exc
        candidates = self.fuel.candidates(profile, route, pois, positions, now, state) if intent.energy else []
        plan = self.food.plans(profile, route, pois, positions, now, state, intent, candidates)
        return state.safe_reach, candidates, plan

    async def build(self, profile, session, tick, intent, language, trigger, now):
        route = session.route
        safe_reach, candidates, plan = await self.calculate(profile, route, tick, intent, now)
        lines = explanation_lines(plan, language)
        explanation = " ".join(lines)
        if self.formatter:
            try:
                async with asyncio.timeout(2):
                    explanation = await self.formatter.format(lines, language)
            except Exception:
                log.warning("stop_explanation_fallback", exc_info=True)
        return StopCard(
            proposal_id=str(uuid4()), route_id=route.route_id, language=language, intent=intent, trigger=trigger,
            safe_reach_km=safe_reach, candidates=candidates, plan=plan, explanation=explanation,
            expires_at=now + timedelta(seconds=self.policy.proposal_seconds),
            status="awaiting_confirmation" if plan.waypoints else "unavailable",
        )

    async def request(self, vehicle, intent, language):
        async with self.lock_for(vehicle):
            profile, session = await self.context(vehicle)
            expected = "charge" if profile.powertrain == Powertrain.BEV else "diesel"
            if intent.energy not in (None, "auto", expected):
                raise InputError("Requested energy type does not match the truck powertrain")
            now = self.clock()
            tick = self.snapshot(profile, now)
            if tick is None:
                raise StopConflict("Fresh truck telemetry and GPS are required")
            intent = self.with_rest_requirement(intent, session.route)
            card = await self.build(profile, session, tick, intent, language, "driver", now)
            session.last_intent, session.last_language = intent, language
            session.card, session.confirmation = card, None
            return card

    @staticmethod
    def with_rest_requirement(intent, route):
        duration = max(intent.rest_minutes, route.minimum_rest_minutes, 30 if route.mandatory_rest_by else 0)
        return intent.model_copy(update={"rest_minutes": duration})

    async def inspect(self, vehicle):
        async with self.lock_for(vehicle):
            _, session = await self.context(vehicle)
            card = session.card
            if card is None:
                raise KeyError(vehicle)
            if session.confirmation is None and card.status == "awaiting_confirmation" and self.clock() >= card.expires_at:
                session.card = card = card.model_copy(update={"status": "expired"})
            return card

    @observed("driver.confirm_stop", kind="decision")
    async def confirm(self, vehicle, proposal_id, accepted):
        async with self.lock_for(vehicle):
            profile, session = await self.context(vehicle)
            card = session.card
            if card is None or card.proposal_id != proposal_id:
                raise StopConflict("Stop proposal was superseded or is unavailable")
            final_state = "confirmed" if accepted else "declined"
            if card.status == final_state:
                return card
            now = self.clock()
            if card.status != "awaiting_confirmation" or (session.confirmation is None and now >= card.expires_at):
                raise StopConflict("Stop proposal is no longer awaiting confirmation")
            if accepted:
                if session.confirmation is None:
                    tick = self.snapshot(profile, now)
                    if tick is None:
                        raise StopConflict("Fresh truck telemetry and GPS are required")
                    _, _, updated = await self.calculate(profile, session.route, tick, card.intent, now)
                    if self.snapshot(profile, self.clock()) != tick:
                        raise StopConflict("Truck telemetry changed. Retry this confirmation")
                    if self.selection(card.plan) != self.selection(updated):
                        raise StopConflict("Stop feasibility changed. Request a fresh proposal")
                    session.confirmation = DriverWaypointsConfirmed(
                        event_id=f"driver-waypoints:{proposal_id}", proposal_id=proposal_id, vehicle_id=vehicle,
                        route_id=card.route_id, profile_id=profile.profile_id, emitted_at=now, waypoints=updated.waypoints,
                    )
                try:
                    await self.bus.publish(session.confirmation, raise_on_error=True)
                except Exception as exc:
                    raise StopDependencyUnavailable("Confirmed waypoints could not be delivered. Retry this confirmation") from exc
                card = card.model_copy(update={
                    "plan": card.plan.model_copy(update={"waypoints": session.confirmation.waypoints}),
                })
            elif session.confirmation is not None:
                raise StopConflict("Confirmation delivery is already in progress")
            session.card = card.model_copy(update={"status": final_state})
            return session.card

    @staticmethod
    def selection(plan):
        return plan.kind, plan.dining_name, [(point.poi_id, point.action, point.location) for point in plan.waypoints]
