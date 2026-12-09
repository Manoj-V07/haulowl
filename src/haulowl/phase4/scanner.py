"""Agent 9 orchestration and the Loop B to Loop A escalation bridge."""

import asyncio
import logging
from datetime import timedelta
from uuid import NAMESPACE_URL, uuid4, uuid5

from haulowl.infra.observed import observed

from haulowl.phase3.corridor import RouteProjection
from haulowl.phase3.models import TruckParking
from haulowl.phase3.planning import CURRENT, energy_state
from haulowl.phase3.service import StopConflict, StopDependencyUnavailable
from haulowl.schemas.events import LoopBRiskSignal

from .guidance import localized
from .models import NavigationProposal
from .safety import distance_to_hazard

log = logging.getLogger(__name__)


class RouteSafetyService:
    def __init__(self, guidance, agent):
        self.guidance, self.agent = guidance, agent
        self.drivers, self.policy, self.clock = guidance.drivers, guidance.policy, guidance.clock
        self.slots = asyncio.Semaphore(12)

    async def scan_all(self, *, force=False):
        async def inspect(vehicle):
            async with self.slots:
                try:
                    await self.scan_vehicle(vehicle, force=force)
                except Exception:
                    log.exception("route_safety_scan_failed", extra={"vehicle_id": vehicle})

        await asyncio.gather(*(inspect(vehicle) for vehicle in tuple(self.drivers.sessions)))

    async def scan_vehicle(self, vehicle, *, force=False):
        async with self.guidance.lock(vehicle):
            try:
                profile, state = await self.guidance.context(vehicle)
            except (KeyError, StopConflict):
                return
            now = self.clock()
            if not self.guidance.fresh_match(state, now):
                return
            if not force and state.last_scan_at and now - state.last_scan_at < timedelta(seconds=self.policy.scan_seconds):
                return
            tick = self.drivers.snapshot(profile, now)
            if tick is None:
                return
            state.last_scan_at = now
            language = self.guidance.language(profile)
            remaining = self.remaining_minutes(profile, state, tick, now)
            try:
                warnings, compromised = await self.scan(state, profile, tick, now)
            except StopDependencyUnavailable:
                log.warning("safety_feed_unavailable", exc_info=True)
            else:
                await self.handle_safety(state, profile, tick, now, warnings, compromised, language, remaining)
            await self.deviation_risk(state, profile, tick, now, remaining)
            await self.energy_risk(state, profile, tick, now, language, remaining)
            await self.guidance.save(state)

    async def scan(self, state, profile, tick, now):
        try:
            async with asyncio.timeout(self.policy.dependency_seconds):
                return await self.agent.scan(state, profile, now, tick.location, self.policy.speed_kmh)
        except Exception as exc:
            raise StopDependencyUnavailable("Safety inventory is temporarily unavailable") from exc

    def remaining_minutes(self, profile, state, tick, now):
        monitor = self.drivers.monitor
        readings = monitor.vehicles.get(profile.vehicle_id)
        if readings and readings.profile_id == profile.profile_id:
            value = monitor.reading(readings, "remaining_transit_minutes", now, monitor.policy_for(profile))
            if value is not None:
                return value
        corridor = RouteProjection(state.route.polyline)
        return max(0, corridor.length_km - state.route_progress_km) * 60 / self.policy.speed_kmh

    async def handle_safety(self, state, profile, tick, now, warnings, compromised, language, remaining):
        for score, hazard in warnings[:10]:
            if score >= 3:
                self.guidance.alert(state, "safety", f"hazard:{hazard.hazard_id}", language,
                                    localized(hazard.kind, language), now, hazard_id=hazard.hazard_id, severity=score)
        closures = [hazard for _, hazard in warnings if hazard.kind == "closure"]
        worst = max(closures, key=lambda item: item.delay_minutes, default=None)
        delay = worst.delay_minutes if worst else 0
        await self.bridge(state, tick, now, "TRAFFIC_CLOSURE",
                          self.severe(profile, now, remaining, delay), remaining,
                          delay=delay, source=worst.hazard_id if worst else None,
                          until=worst.expires_at if worst else None)
        if not compromised:
            return
        pending = state.proposal
        if pending and pending.status == "pending" and pending.expires_at > now and pending.kind == "relocate_rest":
            return
        stop, hazard = compromised[0]
        cooldown_key = f"relocate:{stop.poi_id}:{hazard.hazard_id}"
        last = state.cooldowns.get(cooldown_key)
        if last and (now - last).total_seconds() < self.policy.cooldown_seconds:
            return
        try:
            updated = await self.relocation(state, profile, tick, stop, now)
        except StopDependencyUnavailable:
            log.warning("secure_parking_lookup_failed", exc_info=True)
            return
        if updated:
            state.proposal = NavigationProposal(
                proposal_id=str(uuid4()), kind="relocate_rest", replaced_stop=stop.poi_id, waypoints=updated,
                expires_at=now + timedelta(seconds=self.policy.proposal_seconds),
            )
            self.guidance.alert(state, "safety", cooldown_key, language, localized("relocate", language), now,
                                hazard_id=hazard.hazard_id)

    async def relocation(self, state, profile, tick, previous, now):
        energy = energy_state(profile, state.route, tick)
        index = state.waypoints.index(previous)
        stop_ids = {stop.poi_id for stop in state.waypoints if stop.poi_id != previous.poi_id}
        try:
            async with asyncio.timeout(self.policy.dependency_seconds):
                pois, positions = await self.drivers.fuel.corridor(profile, state.route, tick.location)
                if previous.poi_id not in positions or any(stop.poi_id not in positions for stop in state.waypoints[index + 1:]):
                    extra = {stop.poi_id: stop.location for stop in state.waypoints[index:]}
                    positions.update(await self.drivers.fuel.routing.positions(state.route, profile, extra))
                lots = [poi for poi in pois if isinstance(poi, TruckParking) and poi.poi_id not in stop_ids]
                projection = RouteProjection(state.route.polyline)
                corridor = projection.slice(state.route_progress_km, projection.length_km)
                hazards = await self.agent.feed.query(now, corridor, lots, self.policy.stop_buffer_km)
        except Exception as exc:
            raise StopDependencyUnavailable("Secure parking inventory is temporarily unavailable") from exc
        before = positions.get(state.waypoints[index + 1].poi_id) if index + 1 < len(state.waypoints) else None
        if index + 1 < len(state.waypoints) and before is None:
            return None

        def safe(lot, arrival, stay):
            return not any(
                (hazard.kind in ("theft", "closure") or hazard.severity >= 5)
                and hazard.active(now, arrival, self.policy)
                and distance_to_hazard(lot.location, hazard) <= self.policy.stop_buffer_km
                for hazard in hazards
            )

        alternative = self.drivers.food.secure_parking(
            lots, positions, profile, state.route, energy, now, previous, safe, before=before,
        )
        return [*state.waypoints[:index], alternative, *state.waypoints[index + 1:]] if alternative else None

    async def revalidate(self, state, profile, tick, pending, now):
        _, compromised = await self.scan(state, profile, tick, now)
        previous = next((stop for stop, _ in compromised if stop.poi_id == pending.replaced_stop), None)
        if previous is None:
            return None
        updated = await self.relocation(state, profile, tick, previous, now)
        if updated and [(stop.poi_id, stop.location) for stop in updated] == [
            (stop.poi_id, stop.location) for stop in pending.waypoints
        ]:
            return updated
        return None

    def severe(self, profile, now, remaining, delay):
        return delay >= self.policy.min_delay_minutes and (
            (profile.delivery_deadline - now).total_seconds() / 60 - remaining - delay
            <= self.policy.severe_slack_minutes
        )

    async def deviation_risk(self, state, profile, tick, now, remaining):
        pending = state.proposal
        approved = pending and pending.kind == "return" and pending.status == "confirmed"
        delay = 0
        if state.confirmed_deviation and state.off_since and not approved:
            delay = max(0, (now - state.off_since).total_seconds() / 60)
            if pending and pending.kind == "return" and pending.path:
                route = RouteProjection(state.route.polyline)
                forward = max(0, route.project(pending.path.polyline[-1])[1] - state.route_progress_km)
                delay += max(0, pending.path.minutes - forward * 60 / self.policy.speed_kmh)
        await self.bridge(state, tick, now, "UNAPPROVED_DEVIATION",
                          self.severe(profile, now, remaining, delay), remaining, delay=delay)

    async def energy_risk(self, state, profile, tick, now, language, remaining):
        energy = energy_state(profile, state.route, tick)
        if energy is None:
            return
        stranded = False
        if self.drivers.low_range(profile, tick, energy):
            try:
                route = state.route.model_copy(update={"max_detour_km": 100})
                async with asyncio.timeout(self.policy.dependency_seconds):
                    pois, positions = await self.drivers.fuel.corridor(profile, route, tick.location)
                if CURRENT not in positions:
                    return
                stranded = not self.drivers.fuel.candidates(profile, route, pois, positions, now, energy)
            except Exception:
                log.warning("energy_escalation_lookup_failed", exc_info=True)
                return
        if stranded:
            self.guidance.alert(state, "stranding", "energy-stranding", language, localized("stranding", language), now)
        await self.bridge(state, tick, now, "NO_REACHABLE_ENERGY_STOP", stranded, remaining)

    @observed("agent9.escalate")
    async def bridge(self, state, tick, now, reason, active, remaining, *, delay=0, source=None, until=None):
        last = state.active_risks.get(reason)
        if not active and last is None:
            return
        if active and last and (now - last).total_seconds() < self.policy.scan_seconds:
            return
        expires = now + timedelta(seconds=3 * self.policy.scan_seconds)
        if until:
            expires = min(expires, until)
        event_key = f"{state.profile_id}:{state.route.route_id}:{reason}:{active}:{tick.timestamp.isoformat()}"
        event = LoopBRiskSignal(
            event_id=str(uuid5(NAMESPACE_URL, event_key)), vehicle_id=state.vehicle_id, profile_id=state.profile_id,
            route_id=state.route.route_id, emitted_at=now, reason=reason, source_ref=source, active=active,
            expires_at=expires, location=tick.location, delay_minutes=delay, remaining_transit_minutes=remaining,
        )
        try:
            await self.guidance.bus.publish(event, raise_on_error=True)
        except Exception:
            log.warning("loop_b_escalation_delivery_failed", exc_info=True)
            return
        if active:
            state.active_risks[reason] = now
        else:
            state.active_risks.pop(reason, None)
