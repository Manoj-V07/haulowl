from datetime import datetime, time
from enum import StrEnum

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, computed_field, model_validator

from haulowl.schemas.incident import CandidateResource, ExecutionSaga, NoFeasiblePlan, RecoveryPlan, ResourceCategory
from haulowl.schemas.profile import BodyType, CargoCategory, ChargerConnector, Powertrain


class RouteLimits(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, frozen=True)

    max_height_m: float = Field(gt=0)
    max_width_m: float = Field(gt=0)
    max_length_m: float = Field(gt=0)
    max_gvw_kg: float = Field(gt=0)

    def fits(self, height, width, length, weight):
        return (height <= self.max_height_m and width <= self.max_width_m
                and length <= self.max_length_m and weight <= self.max_gvw_kg)


class Provider(CandidateResource):
    model_config = ConfigDict(allow_inf_nan=False, frozen=True)

    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    duration_min: int = Field(gt=0)
    available: bool = True
    reliability: int = Field(default=100, ge=0, le=100)
    operating_start_utc: time | None = None
    operating_end_utc: time | None = None
    body_types: frozenset[BodyType] = frozenset()
    powertrains: frozenset[Powertrain] = frozenset()
    cargo_categories: frozenset[CargoCategory] = frozenset()
    charger_connectors: frozenset[ChargerConnector] = frozenset()
    temperature_setpoint_c: float | None = None
    max_towed_axles: int | None = Field(default=None, ge=2)
    max_vehicle_dimensions: RouteLimits | None = None
    road_access: RouteLimits
    operating_dimensions: RouteLimits
    tow_deck_height_m: float = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_provider(self):
        if (self.operating_start_utc is None) != (self.operating_end_utc is None):
            raise ValueError("Both operating hours must be supplied")
        if self.operating_start_utc is not None and self.operating_start_utc == self.operating_end_utc:
            raise ValueError("Equal operating hours are ambiguous")
        return self


class DiscoveryCatalog(BaseModel):
    providers: list[Provider] = Field(default_factory=list)
    rejected: dict[str, list[str]] = Field(default_factory=dict)


class WorkOrder(BaseModel):
    resource_id: str
    category: ResourceCategory
    eta_minutes: int
    service_minutes: int
    service_after: str | None = None


class RecoveryOption(RecoveryPlan):
    work_orders: list[WorkOrder]
    staged_storage: bool = False
    commitment_minutes: int = Field(gt=0)
    cargo_safe_minutes: int | None = Field(default=None, gt=0)
    reliability: int = Field(ge=0, le=100)
    deadline_margin_min: float
    cargo_margin_min: float | None = None


class PlanInspection(BaseModel):
    recommendation: RecoveryOption | None = None
    alternatives: list[RecoveryOption] = Field(default_factory=list)
    escalation: NoFeasiblePlan | None = None

    @computed_field
    @property
    def status(self) -> str:
        if self.recommendation:
            return "READY_FOR_APPROVAL"
        if self.escalation:
            return "NO_FEASIBLE_PLAN"
        return "AWAITING_ASSESSMENT"


class BookingState(StrEnum):
    RESERVED = "RESERVED"
    REQUESTED = "REQUESTED"
    ACCEPTED = "ACCEPTED"
    CANCELLED = "CANCELLED"


class ProviderSignal(StrEnum):
    ACCEPTED = "ACCEPTED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    ETA_UPDATED = "ETA_UPDATED"
    REPAIR_COMPLETE = "REPAIR_COMPLETE"
    TOW_PICKED_UP = "TOW_PICKED_UP"
    TOW_DROPPED_OFF = "TOW_DROPPED_OFF"
    LOAD_HANDOFF = "LOAD_HANDOFF"
    CARGO_HANDOVER = "CARGO_HANDOVER"
    CARGO_DELIVERED = "CARGO_DELIVERED"
    STORAGE_INTAKE = "STORAGE_INTAKE"


class ProviderUpdate(BaseModel):
    event_id: str = Field(min_length=1, max_length=160)
    booking_id: str = Field(min_length=1)
    resource_id: str = Field(min_length=1)
    signal: ProviderSignal
    evidence_ref: str | None = Field(default=None, min_length=1, max_length=512)
    eta_minutes: int | None = Field(default=None, ge=0)


class Booking(BaseModel):
    booking_id: str
    resource_id: str
    lock_id: str
    owner_token: str = Field(repr=False)
    state: BookingState = BookingState.RESERVED


class RescueExecution(ExecutionSaga):
    option: RecoveryOption
    vehicle_id: str
    bookings: list[Booking] = Field(default_factory=list)
    providers: dict[str, Provider]
    approved_backups: dict[str, float] = Field(default_factory=dict)
    excluded_resources: set[str] = Field(default_factory=set)
    received_events: dict[str, ProviderUpdate] = Field(default_factory=dict)
    workstream_evidence: dict[ProviderSignal, str] = Field(default_factory=dict)
    acceptance_deadline: AwareDatetime
    execution_deadline: AwareDatetime
    cargo_deadline: AwareDatetime | None = None
    service_completed_at: datetime | None = None
    latitude: float
    longitude: float
    failure_reason: str | None = None
