"""Agent 8 GPS hysteresis and confirmed navigation state transitions."""

import asyncio
import logging
from datetime import timedelta
from uuid import uuid4

from haulowl.infra.observed import observed

from haulowl.phase3.corridor import RouteProjection
from haulowl.phase3.service import StopConflict, StopDependencyUnavailable

from .models import GPSFix, NavigationAlert, NavigationProposal, NavigationState, NavigationView
from .routing import active_polyline, bearing, divergence, separation

log = logging.getLogger(__name__)

MESSAGES = {
    "deviation": ("வழித்தடத்திலிருந்து விலகியுள்ளீர்கள். பாதுகாப்பான திரும்பும் வழியைத் தேர்வு செய்யலாமா?",
                  "You are off route. Use the truck route back?"),
    "no_return": ("வழித்தடத்திலிருந்து விலகியுள்ளீர்கள். லாரிக்கான திரும்பும் வழி இன்னும் கிடைக்கவில்லை.",
                  "You are off route. A verified truck route back is unavailable."),
    "theft": ("அடுத்த நிறுத்தம் அருகே சரக்கு திருட்டு பதிவாகியுள்ளது.",
              "Cargo theft was reported near your stop."),
    "relocate": ("வேறு பாதுகாப்பான லாரி நிறுத்தத்திற்கு செல்லலாமா?", "Move to the secure truck parking ahead?"),
    "blackspot": ("முன்னால் விபத்து அபாயப் பகுதி. கவனமாக ஓட்டுங்கள்.", "Crash hotspot ahead. Drive with care."),
    "crash": ("முன்னால் விபத்து. கவனமாக ஓட்டுங்கள்.", "Crash ahead. Drive with care."),
    "closure": ("முன்னால் சாலை மூடப்பட்டுள்ளது.", "Road closure ahead."),
    "traffic": ("முன்னால் போக்குவரத்து தாமதம்.", "Traffic delay ahead."),
    "stranding": ("பாதுகாப்பான தூரத்துக்குள் எரிபொருள் அல்லது சார்ஜிங் நிலையம் கிடைக்கவில்லை.",
                  "No fuel or charging stop is within safe range."),
}


def localized(key, language):
    return MESSAGES[key][language != "ta"]


def advance_hysteresis(state, fix, matched, previous, policy):
    """Update deviation evidence using a matched server fix or cached offline geometry."""
    if matched is None:
        state.off_streak, state.on_streak = 0, 0
        if not state.confirmed_deviation:
            state.off_since = None
        return False
    assigned = RouteProjection(state.route.polyline)
    active = RouteProjection(active_polyline(state)) if state.approved_path else assigned
    if not active.segments:
        return False
    offset, _, index = active.locate(matched)
    state.route_progress_km = assigned.project(matched)[1]
    state.last_match_at = fix.at
    start, end, _, _ = active.segments[index]
    heading = fix.location.heading_deg
    difference = divergence(heading, bearing(start, end)) if heading is not None else None
    state.last_offset_m, state.last_divergence = offset * 1000, difference
    gap = previous is None or (fix.at - previous).total_seconds() > policy.max_gap_seconds
    nearby_stop = any(separation(matched, stop.location) <= 0.12 for stop in state.waypoints)
    off = (not nearby_stop and offset * 1000 > policy.off_route_m
           and difference is not None and difference > policy.heading_degrees
           and fix.location.speed_kmh >= policy.minimum_speed_kmh)
    if off:
        state.on_streak = 0
        if gap or state.off_since is None or state.off_streak == 0:
            if not state.confirmed_deviation or state.off_since is None:
                state.off_since = fix.at
            state.off_streak = 0
        state.off_streak += 1
        if state.off_streak >= policy.samples and (fix.at - state.off_since).total_seconds() >= policy.sustain_seconds:
            state.confirmed_deviation = True
        return False
    state.off_streak = 0
    if not state.confirmed_deviation:
        state.off_since = None
    if nearby_stop or offset * 1000 <= policy.rejoin_m:
        state.on_streak = 1 if gap else state.on_streak + 1
        if state.on_streak >= 2:
            state.confirmed_deviation, state.off_since = False, None
            return True
    else:
        state.on_streak = 0
    return False


class RouteGuidanceAgent:
    def __init__(self, bus, drivers, store, routing, policy, clock):
        self.bus, self.drivers, self.store, self.routing, self.policy, self.clock = bus, drivers, store, routing, policy, clock
        self.locks = {}
        self.listeners = {}
        self.scanner = None
        bus.subscribe("DriverRouteAssigned", self.assign)
        bus.subscribe("DriverWaypointsConfirmed", self.phase3_waypoints)
        bus.subscribe("TelemetryAccepted", self.on_telemetry)

    def lock(self, vehicle):
        return self.locks.setdefault(vehicle, asyncio.Lock())

    async def assign(self, event):
        async with self.lock(event.vehicle_id):
            current = await self.store.get(event.vehicle_id)
            if current is None or current.route != event.route or current.profile_id != event.profile_id:
                await self.save(NavigationState(
                    vehicle_id=event.vehicle_id, profile_id=event.profile_id, route=event.route,
                ))

    async def restore(self):
        for state in await self.store.all():
            try:
                profile = await self.drivers.profile(state.vehicle_id)
            except (ValueError, KeyError):
                continue
            if profile.profile_id == state.profile_id:
                await self.drivers.assign(state.vehicle_id, state.route)

    async def context(self, vehicle):
        profile = await self.drivers.profile(vehicle)
        try:
            state = await self.store.get(vehicle)
        except Exception as exc:
            raise StopDependencyUnavailable("Navigation state storage is unavailable") from exc
        if state is None or state.profile_id != profile.profile_id:
            raise StopConflict("Assign the active shipment route before using navigation")
        return profile, state

    def language(self, profile):
        driver = self.drivers.sessions.get(profile.vehicle_id)
        return (driver.last_language if driver and driver.last_language else
                ("ta" if profile.preferred_language.startswith("ta") else "en"))

    async def phase3_waypoints(self, event):
        async with self.lock(event.vehicle_id):
            profile, state = await self.context(event.vehicle_id)
            if profile.profile_id != event.profile_id or state.route.route_id != event.route_id:
                raise StopConflict("The confirmed stop belongs to a different trip")
            if state.last_phase3_proposal_id == event.proposal_id:
                return
            tick = self.drivers.snapshot(profile, self.clock())
            path = await self.through(profile, state, tick.location if tick else None, event.waypoints)
            state.last_phase3_proposal_id = event.proposal_id
            state.waypoints, state.approved_path, state.proposal = event.waypoints, path, None
            await self.save(state)

    async def through(self, profile, state, location, waypoints):
        if location is None:
            return None
        points = [location, *(waypoint.location for waypoint in waypoints), state.route.polyline[-1]]
        try:
            async with asyncio.timeout(self.policy.dependency_seconds):
                return await self.routing.through(profile, points, self.language(profile))
        except Exception as exc:
            raise StopDependencyUnavailable("Truck route calculation is temporarily unavailable") from exc

    @observed("routing.return_path")
    async def return_path(self, profile, state, location):
        try:
            async with asyncio.timeout(self.policy.dependency_seconds):
                return await self.routing.return_path(
                    profile, location, state.route, state.route_progress_km, self.language(profile),
                )
        except Exception:
            log.warning("return_route_unavailable", exc_info=True)
            return None

    async def on_telemetry(self, event):
        vehicle = event.tick.vehicle_id
        if event.replay or vehicle not in self.drivers.sessions or event.tick.location is None:
            return
        async with self.lock(vehicle):
            profile, state = await self.context(vehicle)
            fix = GPSFix(at=event.tick.timestamp, location=event.tick.location)
            now = self.clock()
            if now - fix.at > timedelta(seconds=self.policy.gps_fresh_seconds):
                return
            if state.last_sample_at and (fix.at - state.last_sample_at).total_seconds() < self.policy.min_sample_seconds:
                return
            deviated = state.confirmed_deviation
            await self.track(state, profile, fix, now)
            await self.save(state)
        if self.scanner:
            await self.scanner.scan_vehicle(vehicle, force=deviated != state.confirmed_deviation)

    @observed("agent8.map_match_and_track")
    async def track(self, state, profile, fix, now):
        previous = state.last_sample_at
        state.last_sample_at = fix.at
        state.fixes = [item for item in state.fixes if (fix.at - item.at).total_seconds() <= self.policy.window_seconds]
        state.fixes.append(fix)
        try:
            async with asyncio.timeout(self.policy.dependency_seconds):
                matched = await self.routing.matched(state.fixes, profile)
        except Exception:
            log.warning("map_matching_unavailable", exc_info=True)
            matched = None
        if advance_hysteresis(state, fix, matched, previous, self.policy):
            self.rejoined(state, matched, RouteProjection(state.route.polyline))
        if matched is not None and state.confirmed_deviation:
            await self.offer_return(state, profile, fix.location, now)

    @staticmethod
    def rejoined(state, point, assigned):
        if state.proposal and state.proposal.kind == "return":
            if state.proposal.status in ("pending", "declined"):
                state.proposal.status = "expired"
            if state.proposal.status == "confirmed" and (
                separation(point, state.proposal.path.polyline[-1]) <= 0.12
                or (assigned.project(point)[0] <= 0.05 and
                    assigned.project(point)[1] >= assigned.project(state.proposal.path.polyline[-1])[1])
            ):
                state.approved_path = None
                state.proposal = None

    async def offer_return(self, state, profile, location, now):
        if state.proposal and state.proposal.kind == "return" and state.proposal.status in ("pending", "confirmed", "declined"):
            if state.proposal.status != "pending" or state.proposal.expires_at > now:
                return
            state.proposal.status = "expired"
        if state.proposal and state.proposal.status == "pending" and state.proposal.expires_at > now:
            return
        if state.last_route_attempt_at and now - state.last_route_attempt_at < timedelta(seconds=10):
            return
        state.last_route_attempt_at = now
        path = await self.return_path(profile, state, location)
        language = self.language(profile)
        if path:
            state.proposal = NavigationProposal(
                proposal_id=str(uuid4()), kind="return", expires_at=now + timedelta(seconds=self.policy.proposal_seconds),
                path=path,
            )
        self.alert(state, "deviation", "return-route" if path else "deviation-unroutable", language,
                   localized("deviation" if path else "no_return", language), now)

    def alert(self, state, kind, key, language, text, now, **details):
        horizon = now - timedelta(seconds=self.policy.cooldown_seconds)
        state.cooldowns = {key: value for key, value in state.cooldowns.items() if value > horizon}
        if key in state.cooldowns:
            return False
        state.cooldowns[key] = now
        state.alerts = [*state.alerts[-49:], NavigationAlert(
            alert_id=str(uuid4()), kind=kind, language=language, text=text, created_at=now, **details,
        )]
        return True

    async def inspect(self, vehicle):
        async with self.lock(vehicle):
            _, state = await self.context(vehicle)
            proposal = state.proposal
            if proposal and proposal.status == "pending" and proposal.expires_at <= self.clock():
                proposal.status = "expired"
                await self.save(state)
            return self.view(state)

    @staticmethod
    def view(state):
        return NavigationView(
            route_id=state.route.route_id, waypoints=state.waypoints, approved_path=state.approved_path,
            confirmed_deviation=state.confirmed_deviation, lateral_offset_m=state.last_offset_m,
            heading_divergence=state.last_divergence, proposal=state.proposal, alerts=state.alerts,
        )

    @observed("driver.confirm_navigation", kind="decision")
    async def decide(self, vehicle, proposal_id, accepted):
        async with self.lock(vehicle):
            profile, state = await self.context(vehicle)
            pending = state.proposal
            decision = "confirmed" if accepted else "declined"
            now = self.clock()
            if pending is None or pending.proposal_id != proposal_id:
                raise StopConflict("Navigation proposal was superseded or is unavailable")
            if pending.status == decision:
                return self.view(state)
            if pending.status != "pending" or pending.expires_at <= now:
                raise StopConflict("Navigation proposal is no longer awaiting confirmation")
            if accepted:
                tick = self.drivers.snapshot(profile, now)
                if tick is None or not self.fresh_match(state, now):
                    raise StopConflict("Fresh matched GPS is required for guidance")
                if pending.kind == "return":
                    path = await self.return_path(profile, state, tick.location) if state.confirmed_deviation else None
                    if path is None:
                        raise StopConflict("The suggested truck return route is no longer available")
                    pending.path = path
                    state.approved_path = path
                else:
                    updated = await self.scanner.revalidate(state, profile, tick, pending, now)
                    if updated is None:
                        raise StopConflict("The safer stop is no longer available. Request a fresh proposal")
                    path = await self.through(profile, state, tick.location, updated)
                    pending.waypoints, pending.path = updated, path
                    state.waypoints, state.approved_path = updated, path
                if self.drivers.snapshot(profile, self.clock()) != tick:
                    raise StopConflict("Truck telemetry changed. Retry this confirmation")
            pending.status = decision
            await self.save(state)
            return self.view(state)

    async def save(self, state):
        try:
            await self.store.save(state)
        except Exception as exc:
            raise StopDependencyUnavailable("Navigation state storage is unavailable") from exc
        for queue in self.listeners.get(state.vehicle_id, ()):
            if queue.full():
                queue.get_nowait()
            queue.put_nowait(self.view(state).model_dump(mode="json"))

    def fresh_match(self, state, now):
        return state.last_match_at is not None and now - state.last_match_at <= timedelta(seconds=self.policy.gps_fresh_seconds)
