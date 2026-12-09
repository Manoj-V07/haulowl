"""Trip inputs, corridor inventory, and the Agent 6–8 handoff contracts."""

from datetime import datetime, time, timedelta, timezone
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator

from haulowl.phase2.models import RouteLimits
from haulowl.schemas.events import DomainEvent, GeoLocation
from haulowl.schemas.profile import ChargerConnector

Language = Literal["ta", "en"]
Diet = Literal["vegetarian", "nonvegetarian", "vegan"]
Complaint = Literal["hygiene", "parking", "safety"]


class StopModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class TripRoute(StopModel):
    route_id: str = Field(min_length=1, max_length=128)
    polyline: list[GeoLocation] = Field(min_length=2, max_length=10_000)
    full_range_km: float | None = Field(default=None, gt=0)
    tank_capacity_liters: float | None = Field(default=None, gt=0)
    battery_capacity_kwh: float | None = Field(default=None, gt=0)
    charge_target_pct: float = Field(default=80, gt=0, le=100)
    charge_acceptance_kw: float = Field(default=150, gt=0)
    max_detour_km: float = Field(default=8, ge=0, le=100)
    mandatory_rest_by: AwareDatetime | None = None
    minimum_rest_minutes: int = Field(default=0, ge=0, le=1440)

    @model_validator(mode="after")
    def route_has_length(self):
        if len({(point.latitude, point.longitude) for point in self.polyline}) < 2:
            raise ValueError("Route must contain distinct coordinates")
        return self


class StopPolicy(StopModel):
    top_k: int = Field(default=5, ge=1, le=100)
    low_range_km: float = Field(default=30, ge=0)
    low_fuel_liters: float = Field(default=20, ge=0)
    low_soc_pct: float = Field(default=15, ge=0, le=100)
    min_charge_kw: float = Field(default=100, gt=0)
    min_diesel_lpm: float = Field(default=40, gt=0)
    corridor_km: float = Field(default=4, gt=0, le=50)
    pairing_km: float = Field(default=2, gt=0, le=10)
    max_walk_km: float = Field(default=0.5, gt=0, le=2)
    proposal_seconds: int = Field(default=120, gt=0, le=3600)


class StopIntent(StopModel):
    energy: Literal["diesel", "charge", "auto"] | None = None
    food: bool = False
    rest_minutes: int = Field(default=0, ge=0, le=1440)
    diet: Diet | None = None


class OpeningWindow(StopModel):
    weekday: int = Field(ge=0, le=6)
    start: time
    end: time

    @model_validator(mode="after")
    def local_times(self):
        if self.start.tzinfo or self.end.tzinfo or self.start == self.end:
            raise ValueError("Use distinct local opening and closing times")
        return self


class Hours(StopModel):
    always_open: bool = False
    utc_offset_minutes: int = Field(default=330, ge=-720, le=840)
    weekly: list[OpeningWindow] = Field(default_factory=list)
    open_intervals: list[tuple[AwareDatetime, AwareDatetime]] = Field(default_factory=list)
    closed_intervals: list[tuple[AwareDatetime, AwareDatetime]] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_intervals(self):
        if any(start >= end for start, end in [*self.closed_intervals, *self.open_intervals]):
            raise ValueError("Exceptions must have a positive duration")
        return self

    def covers(self, arrival, minutes=0):
        departure = arrival + timedelta(minutes=minutes)
        if any(arrival < end and (departure > start or start <= arrival)
               for start, end in self.closed_intervals):
            return False
        if self.always_open or any(start <= arrival < end and departure <= end for start, end in self.open_intervals):
            return True
        zone = timezone(timedelta(minutes=self.utc_offset_minutes))
        local = arrival.astimezone(zone)
        for day in (local.date(), local.date() - timedelta(days=1)):
            for window in self.weekly:
                if window.weekday != day.weekday():
                    continue
                start = datetime.combine(day, window.start, zone)
                end = datetime.combine(day, window.end, zone)
                if end < start:
                    end += timedelta(days=1)
                if start <= arrival < end and departure <= end:
                    return True
        return False


class PointOfInterest(StopModel):
    poi_id: str = Field(min_length=1, max_length=200)
    name: str = Field(min_length=1, max_length=200)
    location: GeoLocation
    hours: Hours
    available: bool = True
    valid_until: AwareDatetime | None = None

    def open_at(self, arrival, minutes=0):
        return self.available and (self.valid_until is None or arrival < self.valid_until) and (
            self.hours.covers(arrival, minutes)
        )


class ChargePort(StopModel):
    connector: ChargerConnector
    power_kw: float = Field(gt=0)
    available: bool = True


class EnergyStation(PointOfInterest):
    kind: Literal["energy"] = "energy"
    access: RouteLimits
    diesel_lpm: float | None = Field(default=None, gt=0)
    ports: list[ChargePort] = Field(default_factory=list)
    service_minutes: int = Field(default=5, ge=1, le=120)
    network_hours: Hours | None = None

    def open_at(self, arrival, minutes=0):
        return super().open_at(arrival, minutes) and (
            self.network_hours is None or self.network_hours.covers(arrival, minutes)
        )


class Review(StopModel):
    review_id: str = Field(min_length=1, max_length=200)
    created_at: AwareDatetime
    text: str = Field(min_length=1, max_length=4000)


class Dining(PointOfInterest):
    kind: Literal["dining"] = "dining"
    diets: frozenset[Diet] = frozenset()
    parking_ids: frozenset[str] = frozenset()
    reviews: list[Review] = Field(default_factory=list)


class TruckParking(PointOfInterest):
    kind: Literal["parking"] = "parking"
    access: RouteLimits
    verified: bool
    spaces: int = Field(ge=0)
    lit: bool = False
    staffed: bool = False
    secure: bool = False
    reviews: list[Review] = Field(default_factory=list)


POI = Annotated[EnergyStation | Dining | TruckParking, Field(discriminator="kind")]


class RoutePosition(StopModel):
    along_km: float = Field(ge=0)
    inbound_km: float = Field(ge=0)
    outbound_km: float = Field(ge=0)
    along_minutes: float = Field(ge=0)
    inbound_minutes: float = Field(ge=0)
    outbound_minutes: float = Field(ge=0)


class EnergyCandidate(StopModel):
    station: EnergyStation
    position: RoutePosition
    eta: AwareDatetime
    travel_km: float
    remaining_range_km: float
    detour_km: float
    detour_minutes: float
    charge_kw: float | None = None


class Waypoint(StopModel):
    poi_id: str
    name: str
    location: GeoLocation
    action: Literal["diesel", "charge", "food", "rest", "food_rest"]
    eta: AwareDatetime
    stay_minutes: int = Field(default=0, ge=0, le=1440)


class StopPlan(StopModel):
    kind: Literal["combined", "split", "energy_only", "rest_only", "unavailable"]
    waypoints: list[Waypoint] = Field(default_factory=list)
    dining: Dining | None = Field(default=None, exclude=True)
    dining_name: str | None = None
    complaints: dict[Complaint, float] = Field(default_factory=dict)
    avoided_complaints: dict[Complaint, float] = Field(default_factory=dict)
    avoided_unverified_parking: bool = False
    verified_parking: bool = False
    parking_lit: bool = False
    parking_staffed: bool = False
    unmet_food_rest: bool = False
    detour_km: float = 0
    detour_minutes: float = 0
    post_service_range_km: float | None = None


class StopCard(StopModel):
    proposal_id: str
    route_id: str
    language: Language
    trigger: Literal["driver", "low_range"]
    intent: StopIntent
    safe_reach_km: float
    candidates: list[EnergyCandidate]
    plan: StopPlan
    explanation: str
    expires_at: AwareDatetime
    status: Literal["awaiting_confirmation", "unavailable", "confirmed", "declined", "expired"]


class DriverWaypointsConfirmed(DomainEvent):
    event_type: Literal["DriverWaypointsConfirmed"] = "DriverWaypointsConfirmed"
    proposal_id: str
    route_id: str
    profile_id: str
    waypoints: list[Waypoint] = Field(min_length=1)


class DriverRouteAssigned(DomainEvent):
    event_type: Literal["DriverRouteAssigned"] = "DriverRouteAssigned"
    profile_id: str
    route: TripRoute
