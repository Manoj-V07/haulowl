"""Agent 3. Spatial discovery, hard compatibility, and truck ETA."""

import asyncio
import math
from datetime import datetime, timedelta, timezone
from typing import Protocol

from haulowl.infra.observed import observed

from haulowl.policy.profile_policy import ProfilePolicy
from haulowl.schemas.incident import IncidentDomain, ResourceCategory as Category

from .models import DiscoveryCatalog, Provider


def distance_km(lat1, lon1, lat2, lon2):
    phi1, phi2 = map(math.radians, (lat1, lat2))
    dphi, dlambda = map(math.radians, (lat2 - lat1, lon2 - lon1))
    arc = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(min(1.0, max(0.0, arc))))


def loaded_dimensions(provider, profile):
    truck = provider.operating_dimensions
    vehicle = profile.dimensions_weight
    height, width, length, weight = truck.max_height_m, truck.max_width_m, truck.max_length_m, truck.max_gvw_kg
    if provider.category == Category.TOW_TRUCK:
        height = max(height, vehicle.height_m + provider.tow_deck_height_m)
        width = max(width, vehicle.width_m)
        if provider.tow_deck_height_m or provider.supports_ev_flatbed:
            length = max(length, vehicle.length_m)
        else:
            length += vehicle.length_m
        weight += vehicle.loaded_gvw_kg
    elif provider.category in (Category.TRANSFER_VEHICLE, Category.REPLACEMENT_TRUCK):
        weight += profile.cargo.payload_weight_kg
    return height, width, length, weight


class Registry(Protocol):
    async def nearby(self, latitude: float, longitude: float, radius_km: float) -> list[Provider]: ...


class MemoryRegistry:
    def __init__(self, providers):
        self.providers = {item.resource_id: item for item in providers}
        if len(self.providers) != len(providers):
            raise ValueError("Provider resource IDs must be unique")

    async def nearby(self, latitude, longitude, radius_km):
        return [
            item for item in self.providers.values()
            if distance_km(latitude, longitude, item.latitude, item.longitude) <= radius_km
        ]


class PostGISRegistry:
    def __init__(self, dsn):
        self.dsn = dsn

    @observed("registry.recovery_query")
    def query(self, latitude, longitude, radius_km):
        from psycopg import connect

        with connect(self.dsn, client_encoding="UTF8") as connection:
            rows = connection.execute(
                """SELECT specs || jsonb_build_object('available', available)
                   FROM corridor_resources
                   WHERE ST_DWithin(location, ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography, %s)
                   ORDER BY resource_id""",
                (longitude, latitude, radius_km * 1000),
            ).fetchall()
        return [Provider.model_validate(row[0]) for row in rows]

    async def nearby(self, latitude, longitude, radius_km):
        return await asyncio.to_thread(self.query, latitude, longitude, radius_km)


class CorridorRouting:
    """Deterministic route fixture with truck limits and configurable road distance and speed."""

    def __init__(self, road_factor=1.25, speed_kmh=45, dispatch_minutes=5):
        if road_factor < 1 or speed_kmh <= 0 or dispatch_minutes < 0:
            raise ValueError("Invalid route fixture configuration")
        self.road_factor = road_factor
        self.speed_kmh = speed_kmh
        self.dispatch_minutes = dispatch_minutes

    @observed("routing.recovery_eta")
    async def eta(self, provider, incident, profile):
        if provider.category not in (Category.COLD_STORAGE, Category.CROSS_DOCK_WAREHOUSE) and not (
            provider.road_access.fits(*loaded_dimensions(provider, profile))
        ):
            return None
        distance = distance_km(provider.latitude, provider.longitude, incident.latitude, incident.longitude)
        return self.dispatch_minutes + math.ceil(distance * self.road_factor * 60 / self.speed_kmh)


def within_hours(provider, start, end):
    if provider.operating_start_utc is None:
        return True
    start, end = start.astimezone(timezone.utc), end.astimezone(timezone.utc)
    day = start.date()
    opening = datetime.combine(day, provider.operating_start_utc, timezone.utc)
    closing = datetime.combine(day, provider.operating_end_utc, timezone.utc)
    if closing < opening:
        closing += timedelta(days=1)
        if start < opening:
            opening -= timedelta(days=1)
            closing -= timedelta(days=1)
    return opening <= start <= end <= closing


class ResourceDiscoveryAgent:
    def __init__(self, registry, routing, *, radius_km=100):
        self.registry, self.routing, self.radius_km = registry, routing, radius_km

    @observed("agent3.discover_resources")
    async def discover(self, incident, profile, risk, now, excluded=frozenset()):
        catalog = DiscoveryCatalog()
        if incident.latitude is None or incident.longitude is None:
            catalog.rejected["location"] = ["INCIDENT_LOCATION_UNKNOWN"]
            return catalog
        candidates = await self.registry.nearby(incident.latitude, incident.longitude, self.radius_km)
        resolved = ProfilePolicy.resolve(profile)
        for provider in candidates:
            reason = self.incompatibility(provider, profile, resolved, risk, excluded)
            if reason is None:
                eta = await self.routing.eta(provider, incident, profile)
                if eta is None:
                    reason = "TRUCK_ROUTE_RESTRICTIONS"
                elif not within_hours(provider, now, now + timedelta(minutes=eta + provider.duration_min)):
                    reason = "PROVIDER_OPERATING_HOURS"
                else:
                    catalog.providers.append(provider.model_copy(update={"eta_minutes": eta}))
            if reason is not None:
                catalog.rejected[provider.resource_id] = [reason]
        return catalog

    @staticmethod
    def incompatibility(provider, profile, resolved, risk, excluded):
        category = provider.category
        if not provider.available or provider.resource_id in excluded:
            return "PROVIDER_UNAVAILABLE"
        if category == Category.MECHANIC:
            if risk.incident_domain == IncidentDomain.ENERGY_RANGE_RISK:
                return "RECHARGE_OR_RECOVERY_REQUIRED"
            if profile.powertrain not in provider.powertrains:
                return "MECHANIC_POWERTRAIN_CERTIFICATION"
        if category == Category.TOW_TRUCK:
            dims = profile.dimensions_weight
            if provider.rated_gvw_kg is None or provider.rated_gvw_kg < resolved.min_tow_capacity_kg:
                return "TOW_GVW_CAPACITY"
            if provider.max_towed_axles is None or dims.axle_count > provider.max_towed_axles:
                return "TOW_AXLE_CAPACITY"
            if provider.max_vehicle_dimensions is None or not provider.max_vehicle_dimensions.fits(
                dims.height_m, dims.width_m, dims.length_m, dims.loaded_gvw_kg,
            ):
                return "TOW_DIMENSION_CAPACITY"
            if resolved.requires_ev_flatbed_towing and not provider.supports_ev_flatbed:
                return "EV_TOW_COMPATIBILITY"
        if category == Category.MOBILE_EV_CHARGER:
            if risk.incident_domain != IncidentDomain.ENERGY_RANGE_RISK or not provider.charger_connectors.intersection(
                resolved.required_charger_connectors
            ):
                return "CHARGER_CONNECTOR_OR_DOMAIN"
        if category in {
            Category.REPLACEMENT_TRUCK, Category.TRANSFER_VEHICLE, Category.COLD_STORAGE, Category.CROSS_DOCK_WAREHOUSE,
        }:
            cargo = profile.cargo
            if category == Category.REPLACEMENT_TRUCK and profile.body_type not in provider.body_types:
                return "REPLACEMENT_BODY_COMPATIBILITY"
            if cargo.category not in provider.cargo_categories:
                return "CARGO_HANDLING_COMPATIBILITY"
            if provider.available_capacity_kg is None or provider.available_capacity_kg < cargo.payload_weight_kg:
                return "CARGO_PAYLOAD_CAPACITY"
            if resolved.requires_cargo_ttb_check:
                temp = provider.temperature_setpoint_c
                if temp is None or (cargo.max_temp_c is not None and temp > cargo.max_temp_c) or (
                    cargo.min_temp_c is not None and temp < cargo.min_temp_c
                ):
                    return "CARGO_TEMPERATURE_CAPABILITY"
        return None
