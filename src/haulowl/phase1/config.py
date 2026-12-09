from pydantic import BaseModel, ConfigDict, Field, model_validator

from haulowl.schemas.incident import IncidentDomain


class MonitoringPolicy(BaseModel):
    """Fleet defaults with optional overrides per shipment profile."""

    model_config = ConfigDict(frozen=True, allow_inf_nan=False, extra="forbid")

    telemetry_max_age_seconds: float = Field(default=300, gt=0)
    report_max_age_seconds: float = Field(default=1800, gt=0)
    future_tolerance_seconds: float = Field(default=30, ge=0)
    stationary_kmh: float = Field(default=1, ge=0)
    stop_duration_seconds: float = Field(default=120, gt=0)
    stop_sample_gap_seconds: float = Field(default=90, gt=0)
    range_drop_km: float = Field(default=20, gt=0)
    range_drop_window_minutes: float = Field(default=15, gt=0)
    thermal_window_minutes: int = Field(default=30, ge=15, le=60)
    thermal_trigger_minutes: float = Field(default=30, gt=0)
    thermal_high_minutes: float = Field(default=20, gt=0)
    thermal_urgent_minutes: float = Field(default=10, gt=0)
    sla_high_minutes: float = Field(default=60, gt=0)
    sla_urgent_minutes: float = Field(default=15, ge=0)
    dependency_timeout_seconds: float = Field(default=5, gt=0)
    low_score: int = Field(default=15, ge=0, le=100)
    medium_score: int = Field(default=45, ge=0, le=100)
    high_score: int = Field(default=75, ge=0, le=100)
    urgent_score: int = Field(default=95, ge=0, le=100)
    ignored_engine_dtc_codes: frozenset[str] = frozenset()
    body_fault_domains: dict[str, IncidentDomain] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_order(self):
        if not self.thermal_urgent_minutes <= self.thermal_high_minutes <= self.thermal_trigger_minutes:
            raise ValueError("thermal windows must increase with decreasing urgency")
        if self.sla_urgent_minutes > self.sla_high_minutes:
            raise ValueError("urgent SLA window must fit within high SLA window")
        if not self.low_score < self.medium_score < self.high_score < self.urgent_score:
            raise ValueError("scores must increase with urgency")
        return self
