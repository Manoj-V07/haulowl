"""Agents 6 and 7. Deterministic reachability, review scoring, and stop sequencing."""

from dataclasses import dataclass
from datetime import timedelta

from haulowl.infra.observed import observed

from haulowl.phase1.bev_reachability_scorer import CorridorCharger, reserve_margin
from haulowl.phase2.discovery import distance_km
from haulowl.schemas.profile import ChargerConnector, Powertrain

from .models import Dining, EnergyCandidate, EnergyStation, RoutePosition, StopPlan, TruckParking, Waypoint
from .reviews import review_patterns

CURRENT = ""  # Inventory IDs are nonempty.
FOOD_MINUTES = 30
TRUCK_CONNECTORS = {ChargerConnector.CCS2, ChargerConnector.MCS}


@dataclass(frozen=True)
class EnergyState:
    remaining: float
    reserve: float
    full_range: float | None
    diesel_km_per_liter: float | None
    soc: float | None

    @property
    def safe_reach(self):
        return self.remaining - self.reserve


def energy_state(profile, route, tick):
    bev = profile.powertrain == Powertrain.BEV
    soc = tick.battery_soc_pct if bev else None
    liters = tick.fuel_level_liters if not bev else None
    fraction = (soc / 100 if soc is not None else None) if bev else (
        min(1.0, liters / route.tank_capacity_liters)
        if liters is not None and route.tank_capacity_liters else None
    )
    reported = tick.estimated_range_km
    full_range = route.full_range_km
    if fraction and reported is not None:
        inferred = reported / fraction
        full_range = min(inferred, full_range) if full_range is not None else inferred
    calibrated = full_range * fraction if full_range is not None and fraction is not None else None
    ranges = [value for value in (reported, calibrated) if value is not None]
    if not ranges:
        return None
    remaining = 0.0 if soc == 0 or liters == 0 else min(ranges)
    config = profile.safety_reserve
    diesel_rate = None
    if not bev:
        if full_range is not None and route.tank_capacity_liters:
            diesel_rate = full_range / route.tank_capacity_liters
        elif liters:
            diesel_rate = remaining / liters
    if bev and config.min_soc_reserve_pct:
        if full_range is None:
            return None
        reserve = full_range - reserve_margin(full_range, 100, 0, config)
    elif not bev and config.min_fuel_reserve_liters:
        if diesel_rate is None:
            return None
        reserve = max(config.min_range_reserve_km, config.min_fuel_reserve_liters * diesel_rate)
    else:
        reserve = config.min_range_reserve_km
    return EnergyState(remaining, reserve, full_range, diesel_rate, soc)


def truck_fits(limits, profile):
    dims = profile.dimensions_weight
    return limits.fits(dims.height_m, dims.width_m, dims.length_m, dims.loaded_gvw_kg)


def via_route(origin, destination):
    return origin.outbound_km + abs(destination.along_km - origin.along_km) + destination.inbound_km


def detour(position):
    return position.inbound_km + position.outbound_km


def travel_minutes(origin, destination):
    return origin.outbound_minutes + abs(destination.along_minutes - origin.along_minutes) + destination.inbound_minutes


def detour_minutes(position):
    return position.inbound_minutes + position.outbound_minutes


def separation(left, right):
    a, b = left.location, right.location
    return distance_km(a.latitude, a.longitude, b.latitude, b.longitude)


class FuelChargingAgent:
    def __init__(self, inventory, routing, policy):
        self.inventory, self.routing, self.policy = inventory, routing, policy

    @observed("agent6.corridor_inventory")
    async def corridor(self, profile, route, location):
        pois = await self.inventory.along(route, self.policy.corridor_km)
        points = {poi.poi_id: poi.location for poi in pois}
        points[CURRENT] = location
        positions = await self.routing.positions(route, profile, points)
        return pois, positions

    def station_power(self, station, profile):
        if profile.powertrain != Powertrain.BEV:
            return None
        return max((
            port.power_kw for port in station.ports
            if port.available and port.connector in TRUCK_CONNECTORS and port.connector in profile.charger_connectors
        ), default=0)

    def compatible(self, profile, route, pois, positions, now):
        current = positions.get(CURRENT)
        if current is None:
            return
        for station in pois:
            if not isinstance(station, EnergyStation) or not truck_fits(station.access, profile):
                continue
            position = positions.get(station.poi_id)
            if position is None or position.along_km < current.along_km or detour(position) > route.max_detour_km:
                continue
            power = self.station_power(station, profile)
            if power is None:
                if profile.powertrain != Powertrain.DIESEL or (station.diesel_lpm or 0) < self.policy.min_diesel_lpm:
                    continue
            elif power < self.policy.min_charge_kw:
                continue
            distance = via_route(current, position)
            eta = now + timedelta(minutes=travel_minutes(current, position))
            if station.open_at(eta, station.service_minutes):
                yield station, position, distance, eta, power

    @observed("agent6.reachable_candidates")
    def candidates(self, profile, route, pois, positions, now, state):
        candidates = [
            EnergyCandidate(
                station=station, position=position, eta=eta, travel_km=distance,
                remaining_range_km=state.remaining - distance, detour_km=detour(position),
                detour_minutes=detour_minutes(position), charge_kw=power,
            )
            for station, position, distance, eta, power in self.compatible(profile, route, pois, positions, now)
            if distance <= state.safe_reach
        ]
        return sorted(candidates, key=lambda item: (item.travel_km + item.detour_km, item.station.poi_id))[
            :self.policy.top_k
        ]

    async def charger_lookup(self, profile, route, location, now):
        """Expose the same compatible corridor inventory to the Phase 1 range scorer."""
        pois, positions = await self.corridor(profile, route, location)
        return [
            CorridorCharger(
                charger_id=station.poi_id, route_distance_km=distance,
                connectors=frozenset(
                    port.connector for port in station.ports
                    if port.available and port.power_kw >= self.policy.min_charge_kw
                    and port.connector in TRUCK_CONNECTORS
                ),
            )
            for station, _, distance, _, _ in self.compatible(profile, route, pois, positions, now)
        ]


@dataclass(frozen=True)
class Amenity:
    parking: TruckParking
    position: RoutePosition
    dining: Dining | None
    complaints: dict


def waypoint(poi, action, arrival, stay=0):
    return Waypoint(poi_id=poi.poi_id, name=poi.name, location=poi.location, action=action, eta=arrival,
                    stay_minutes=stay)


def replenish(candidate, route, state):
    """Return target range and visit duration when the top-up can be quantified."""
    minutes = candidate.station.service_minutes
    full = state.full_range
    if not full:
        return None
    if candidate.charge_kw is None:
        if state.diesel_km_per_liter:
            liters = max(0, full - candidate.remaining_range_km) / state.diesel_km_per_liter
            minutes += liters / candidate.station.diesel_lpm
        return max(full, candidate.remaining_range_km), minutes
    if not route.battery_capacity_kwh:
        return None
    target = max(full * route.charge_target_pct / 100, candidate.remaining_range_km)
    energy_kwh = (target - candidate.remaining_range_km) * route.battery_capacity_kwh / full
    effective_kw = min(candidate.charge_kw, route.charge_acceptance_kw) * 0.75
    return target, minutes + 60 * energy_kwh / effective_kw


class FoodRestAgent:
    def __init__(self, policy):
        self.policy = policy

    @observed("agent7.find_secure_parking")
    def secure_parking(self, pois, positions, profile, route, state, now, previous, safe, before=None):
        current, old = positions.get(CURRENT), positions.get(previous.poi_id)
        if current is None or old is None or state is None:
            return None
        choices = []
        for lot in pois:
            if not isinstance(lot, TruckParking) or not (lot.verified and lot.staffed and lot.secure and lot.spaces):
                continue
            position = positions.get(lot.poi_id)
            if (position is None or position.along_km <= max(current.along_km, old.along_km)
                    or (before is not None and position.along_km >= before.along_km)
                    or not truck_fits(lot.access, profile) or detour(position) > route.max_detour_km):
                continue
            distance = via_route(current, position)
            arrival = now + timedelta(minutes=travel_minutes(current, position))
            stay = previous.stay_minutes or 30
            if (distance + position.outbound_km > state.safe_reach or not lot.open_at(arrival, stay)
                    or (route.mandatory_rest_by and arrival > route.mandatory_rest_by)
                    or not safe(lot, arrival, stay)):
                continue
            penalty = review_patterns(lot.reviews, now)
            choices.append((sum(penalty.values()), not lot.lit, arrival, lot.poi_id,
                            waypoint(lot, "rest", arrival, stay)))
        return min(choices)[-1] if choices else None

    def amenities(self, pois, positions, profile, intent, now):
        parking = {
            item.poi_id: item for item in pois
            if isinstance(item, TruckParking) and item.verified and item.spaces and item.poi_id in positions
            and truck_fits(item.access, profile)
        }
        if not intent.food:
            return [Amenity(site, positions[key], None, review_patterns(site.reviews, now))
                    for key, site in parking.items()]
        return [
            Amenity(site, positions[key], dining, review_patterns([*dining.reviews, *site.reviews], now))
            for dining in pois if isinstance(dining, Dining) and (not intent.diet or intent.diet in dining.diets)
            for key in sorted(dining.parking_ids & parking.keys())
            if separation(dining, site := parking[key]) <= self.policy.max_walk_km
        ]

    @observed("agent7.rank_stop_pairs")
    def plans(self, profile, route, pois, positions, now, state, intent, energy):
        current = positions.get(CURRENT)
        wants_amenity = intent.food or intent.rest_minutes > 0
        if state is None or current is None:
            return StopPlan(kind="unavailable", unmet_food_rest=bool(wants_amenity))
        action = "charge" if profile.powertrain == Powertrain.BEV else "diesel"
        options = []
        for amenity in self.amenities(pois, positions, profile, intent, now) if wants_amenity else ():
            if amenity.position.along_km < current.along_km:
                continue
            if intent.energy is None:
                plan = self.pair(route, current, now, state, intent, action, amenity, None)
                if plan:
                    options.append(plan)
                continue
            for candidate in energy:
                plan = self.pair(route, current, now, state, intent, action, amenity, candidate)
                if plan:
                    options.append(plan)
        if options:
            best = min(options, key=self.rank)
            selected = best.waypoints[-1]
            chosen = next(poi for poi in pois if poi.poi_id == selected.poi_id)
            nearby_first = energy[0].station if energy else None
            if nearby_first and separation(chosen, nearby_first) > self.policy.pairing_km:
                nearby = [
                    poi for poi in pois if isinstance(poi, (Dining, TruckParking))
                    and separation(poi, nearby_first) <= self.policy.pairing_km
                ]
                best.avoided_complaints = review_patterns([review for poi in nearby for review in poi.reviews], now)
                lots = [poi for poi in nearby if isinstance(poi, TruckParking)]
                best.avoided_unverified_parking = bool(lots and all(not lot.verified for lot in lots))
            return best
        if energy and intent.energy is not None:
            for candidate in energy:
                service = replenish(candidate, route, state)
                post_range, duration = service or (candidate.remaining_range_km, candidate.station.service_minutes)
                if candidate.station.open_at(candidate.eta, duration) and (
                    post_range - state.reserve >= candidate.position.outbound_km
                ):
                    return StopPlan(
                        kind="energy_only", waypoints=[waypoint(candidate.station, action, candidate.eta)],
                        unmet_food_rest=bool(wants_amenity), detour_km=candidate.detour_km,
                        detour_minutes=candidate.detour_minutes,
                        post_service_range_km=service[0] if service else None,
                    )
        return StopPlan(kind="unavailable", unmet_food_rest=bool(wants_amenity))

    def pair(self, route, current, now, state, intent, action, amenity, candidate):
        parking = amenity.parking
        position = amenity.position
        direct_distance = via_route(current, position)
        budget_used = detour(position)
        waypoints = []
        post_range = None
        kind = "rest_only"
        final_range = state.remaining - direct_distance
        arrival = now + timedelta(minutes=travel_minutes(current, position))
        time_detour = detour_minutes(position)
        if candidate:
            if position.along_km < candidate.position.along_km:
                return None
            budget_used += candidate.detour_km
            time_detour += candidate.detour_minutes
            leg = via_route(candidate.position, position)
            driving = candidate.travel_km + leg
            attached = separation(candidate.station, parking) <= self.policy.pairing_km
            directly_reachable = driving + position.outbound_km <= state.safe_reach
            if attached and directly_reachable:
                kind = "combined"
            elif position.along_km > candidate.position.along_km and (
                direct_distance + position.outbound_km > state.safe_reach
            ):
                kind = "split"
            else:
                return None
            service = replenish(candidate, route, state)
            if kind == "split" and service is None:
                return None
            filled_range, duration = service or (candidate.remaining_range_km, candidate.station.service_minutes)
            if not candidate.station.open_at(candidate.eta, duration):
                return None
            post_range = service[0] if service else None
            final_range = filled_range - leg
            arrival = candidate.eta + timedelta(minutes=duration + travel_minutes(candidate.position, position))
            waypoints.append(waypoint(candidate.station, action, candidate.eta))
        stay = max(intent.rest_minutes, FOOD_MINUTES if amenity.dining else 0)
        if budget_used > route.max_detour_km or final_range - position.outbound_km < state.reserve:
            return None
        if route.mandatory_rest_by and arrival > route.mandatory_rest_by:
            return None
        if not parking.open_at(arrival, stay) or (amenity.dining and not amenity.dining.open_at(arrival, FOOD_MINUTES)):
            return None
        amenity_action = ("food_rest" if intent.rest_minutes else "food") if amenity.dining else "rest"
        waypoints.append(waypoint(parking, amenity_action, arrival, stay))
        return StopPlan(
            kind=kind, waypoints=waypoints, dining=amenity.dining,
            dining_name=amenity.dining.name if amenity.dining else None, verified_parking=True,
            parking_lit=parking.lit, parking_staffed=parking.staffed, complaints=amenity.complaints,
            detour_km=budget_used, detour_minutes=time_detour, post_service_range_km=post_range,
        )

    @staticmethod
    def rank(plan):
        complaints = plan.complaints
        penalty = 10 * complaints.get("hygiene", 0) + 12 * complaints.get("parking", 0) + 20 * complaints.get("safety", 0)
        penalty += plan.detour_km + 0.25 * plan.detour_minutes + (3 if plan.kind == "split" else 0)
        penalty -= int(plan.parking_lit) + int(plan.parking_staffed)
        return penalty, plan.waypoints[-1].eta, tuple(item.poi_id for item in plan.waypoints), (
            plan.dining.poi_id if plan.dining else ""
        )
