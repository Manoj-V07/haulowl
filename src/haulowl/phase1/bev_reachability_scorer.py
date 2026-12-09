"""Configured corridor lookup and reserve calculation."""

from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from haulowl.schemas.events import GeoLocation
from haulowl.schemas.profile import ChargerConnector, VehicleShipmentProfile


class CorridorCharger(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    charger_id: str = Field(min_length=1)
    connectors: frozenset[ChargerConnector]
    route_distance_km: float = Field(ge=0)
    available: bool = True
    max_height_m: float | None = Field(default=None, gt=0)
    max_length_m: float | None = Field(default=None, gt=0)
    max_gvw_kg: float | None = Field(default=None, gt=0)


class ChargerLookup(Protocol):
    async def candidates(
        self, profile: VehicleShipmentProfile, location: GeoLocation
    ) -> list[CorridorCharger]: ...


class ConfiguredCorridorLookup:
    """Fixed road-distance fixtures by vehicle. Replace with a routing adapter for live use."""

    def __init__(self, by_vehicle: dict[str, list[CorridorCharger]] | None = None):
        self.by_vehicle = by_vehicle or {}

    async def candidates(self, profile, location):
        if profile.vehicle_id not in self.by_vehicle:
            raise LookupError("Vehicle has no configured corridor data")
        return self.by_vehicle[profile.vehicle_id]


def nearest_compatible(candidates, connectors, dimensions):
    return min(
        (
            station for station in candidates
            if station.available and station.connectors.intersection(connectors)
            and (station.max_height_m is None or dimensions.height_m <= station.max_height_m)
            and (station.max_length_m is None or dimensions.length_m <= station.max_length_m)
            and (station.max_gvw_kg is None or dimensions.loaded_gvw_kg <= station.max_gvw_kg)
        ),
        key=lambda station: (station.route_distance_km, station.charger_id),
        default=None,
    )


def reserve_margin(remaining, soc, distance, reserve):
    """Apply the stricter of the configured kilometer and SoC reserves."""
    km_reserve = reserve.min_range_reserve_km
    if reserve.min_soc_reserve_pct is not None and soc:
        km_reserve = max(km_reserve, remaining * (reserve.min_soc_reserve_pct / soc))
    return remaining - distance - km_reserve
