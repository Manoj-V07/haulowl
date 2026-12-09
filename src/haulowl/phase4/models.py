"""Navigation state, safety-feed records, and driver confirmation contracts."""

from datetime import timedelta
from typing import Literal

from pydantic import AwareDatetime, Field, model_validator

from haulowl.phase3.models import Language, StopModel, TripRoute, Waypoint
from haulowl.schemas.events import GeoLocation

HazardKind = Literal["theft", "blackspot", "crash", "traffic", "closure"]


class NavigationPolicy(StopModel):
    off_route_m: float = Field(default=100, gt=0)
    rejoin_m: float = Field(default=60, gt=0)
    heading_degrees: float = Field(default=35, ge=0, lt=180)
    minimum_speed_kmh: float = Field(default=8, ge=0)
    samples: int = Field(default=3, ge=2, le=25)
    sustain_seconds: int = Field(default=15, ge=2)
    window_seconds: int = Field(default=90, ge=10, le=600)
    max_gap_seconds: int = Field(default=10, ge=5, le=60)
    min_sample_seconds: int = Field(default=2, ge=1, le=5)
    scan_seconds: int = Field(default=120, ge=1, le=1800)
    lookahead_km: float = Field(default=65, gt=0, le=300)
    hazard_buffer_km: float = Field(default=0.4, gt=0, le=5)
    stop_buffer_km: float = Field(default=1, gt=0, le=10)
    theft_age_hours: int = Field(default=72, ge=1, le=720)
    local_utc_offset_minutes: int = Field(default=330, ge=-720, le=840)
    cooldown_seconds: int = Field(default=900, ge=5, le=7200)
    proposal_seconds: int = Field(default=180, ge=10, le=3600)
    severe_slack_minutes: float = Field(default=15, ge=0, le=120)
    min_delay_minutes: float = Field(default=10, gt=0)
    speed_kmh: float = Field(default=50, gt=0, le=120)
    dependency_seconds: float = Field(default=5, gt=0, le=30)
    gps_fresh_seconds: int = Field(default=60, ge=5, le=300)

    @model_validator(mode="after")
    def consistent_thresholds(self):
        if self.rejoin_m >= self.off_route_m or self.sustain_seconds >= self.window_seconds:
            raise ValueError("Use separate hysteresis thresholds and a window longer than the sustain interval")
        if (self.samples - 1) * self.min_sample_seconds >= self.window_seconds:
            raise ValueError("The GPS window must hold the required sample count")
        return self


class GPSFix(StopModel):
    at: AwareDatetime
    location: GeoLocation


class RoutePath(StopModel):
    polyline: list[GeoLocation] = Field(min_length=2, max_length=100_000)
    distance_km: float = Field(ge=0)
    minutes: float = Field(ge=0)
    instructions: list[str] = Field(default_factory=list, max_length=500)


class SafetyHazard(StopModel):
    hazard_id: str = Field(min_length=1, max_length=160)
    kind: HazardKind
    observed_at: AwareDatetime
    expires_at: AwareDatetime
    point: GeoLocation | None = None
    polygon: list[GeoLocation] | None = Field(default=None, min_length=3, max_length=400)
    severity: int = Field(default=3, ge=1, le=5)
    delay_minutes: float = Field(default=0, ge=0, le=1440)

    @model_validator(mode="after")
    def valid_hazard(self):
        if (self.point is None) == (self.polygon is None) or self.observed_at >= self.expires_at:
            raise ValueError("Provide one hazard geometry and a positive validity interval")
        if self.polygon and len({(p.latitude, p.longitude) for p in self.polygon}) < 3:
            raise ValueError("A polygon requires at least three distinct vertices")
        return self

    def active(self, now, arrival, policy):
        return (self.observed_at <= now <= arrival < self.expires_at
                and (self.kind != "theft" or arrival - self.observed_at <= timedelta(hours=policy.theft_age_hours)))


class SafetyBatch(StopModel):
    hazards: list[SafetyHazard] = Field(min_length=1, max_length=500)


class NavigationAlert(StopModel):
    alert_id: str
    kind: Literal["deviation", "safety", "stranding"]
    language: Language
    text: str
    created_at: AwareDatetime
    hazard_id: str | None = None
    severity: int | None = None


class NavigationProposal(StopModel):
    proposal_id: str
    kind: Literal["return", "relocate_rest"]
    expires_at: AwareDatetime
    status: Literal["pending", "confirmed", "declined", "expired"] = "pending"
    path: RoutePath | None = None
    waypoints: list[Waypoint] = Field(default_factory=list)
    replaced_stop: str | None = None


class NavigationState(StopModel):
    vehicle_id: str
    profile_id: str
    route: TripRoute
    waypoints: list[Waypoint] = Field(default_factory=list)
    approved_path: RoutePath | None = None
    fixes: list[GPSFix] = Field(default_factory=list)
    last_sample_at: AwareDatetime | None = None
    off_since: AwareDatetime | None = None
    off_streak: int = 0
    on_streak: int = 0
    confirmed_deviation: bool = False
    last_offset_m: float | None = None
    last_divergence: float | None = None
    route_progress_km: float | None = None
    proposal: NavigationProposal | None = None
    alerts: list[NavigationAlert] = Field(default_factory=list)
    cooldowns: dict[str, AwareDatetime] = Field(default_factory=dict)
    last_scan_at: AwareDatetime | None = None
    last_match_at: AwareDatetime | None = None
    last_route_attempt_at: AwareDatetime | None = None
    last_phase3_proposal_id: str | None = None
    active_risks: dict[str, AwareDatetime] = Field(default_factory=dict)


class NavigationView(StopModel):
    route_id: str
    waypoints: list[Waypoint]
    approved_path: RoutePath | None
    confirmed_deviation: bool
    lateral_offset_m: float | None
    heading_divergence: float | None
    proposal: NavigationProposal | None
    alerts: list[NavigationAlert]
