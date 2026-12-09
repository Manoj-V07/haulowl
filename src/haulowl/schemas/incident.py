"""Incident, risk, resource, recovery plan, and execution saga schemas."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any, Optional

from pydantic import BaseModel, Field, model_validator


class IncidentDomain(str, Enum):
    """Independent incident domains allowing concurrent open incidents per truck."""

    MECHANICAL_BREAKDOWN = "MECHANICAL_BREAKDOWN"
    ENERGY_RANGE_RISK = "ENERGY_RANGE_RISK"
    CARGO_THERMAL_FAULT = "CARGO_THERMAL_FAULT"
    SECURITY_TAMPER = "SECURITY_TAMPER"
    ROUTE_SAFETY_DELAY = "ROUTE_SAFETY_DELAY"


class IncidentStatus(str, Enum):
    """Lifecycle states of an incident record."""

    OPEN = "OPEN"
    ASSESSED = "ASSESSED"
    PLANNING = "PLANNING"
    EXECUTING = "EXECUTING"
    CLOSED = "CLOSED"


class UrgencyTier(str, Enum):
    """Normalized risk assessment urgency tiers."""

    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    URGENT = "URGENT"


class ResourceCategory(str, Enum):
    """Types of recovery assets searched by Agent 3."""

    MECHANIC = "MECHANIC"
    TOW_TRUCK = "TOW_TRUCK"
    REPLACEMENT_TRUCK = "REPLACEMENT_TRUCK"
    TRANSFER_VEHICLE = "TRANSFER_VEHICLE"
    MOBILE_EV_CHARGER = "MOBILE_EV_CHARGER"
    COLD_STORAGE = "COLD_STORAGE"
    CROSS_DOCK_WAREHOUSE = "CROSS_DOCK_WAREHOUSE"


class RecoveryWorkflowType(str, Enum):
    """Workflow archetypes with profile-specific validation and closure criteria."""

    ROADSIDE_REPAIR = "ROADSIDE_REPAIR"
    MOBILE_CHARGE = "MOBILE_CHARGE"
    TOW_ONLY = "TOW_ONLY"
    TOW_AND_TRANSFER = "TOW_AND_TRANSFER"


class IncidentRecord(BaseModel):
    """Living incident dossier correlated by (vehicle_id, incident_domain)."""

    incident_id: str = Field(min_length=1)
    vehicle_id: str = Field(min_length=1)
    incident_domain: IncidentDomain
    status: IncidentStatus = IncidentStatus.OPEN
    summary: str = Field(min_length=1)
    latitude: float | None = Field(ge=-90.0, le=90.0)
    longitude: float | None = Field(ge=-180.0, le=180.0)
    driver_reports: list[str] = Field(default_factory=list)
    fault_codes: list[str] = Field(default_factory=list)
    latest_payload: dict[str, Any] = Field(default_factory=dict)
    opened_at: datetime
    updated_at: datetime
    closed_at: Optional[datetime] = None


class RiskAssessment(BaseModel):
    """Output emitted by Agent 2 for a specific incident."""

    incident_id: str
    vehicle_id: str
    incident_domain: IncidentDomain
    urgency_tier: UrgencyTier
    risk_score: int = Field(ge=0, le=100)
    reason_codes: list[str] = Field(min_length=1)
    time_to_breach_min: Optional[float] = Field(default=None, ge=0)
    deadline_slack_min: Optional[float] = None
    reserve_margin_km: Optional[float] = None
    assessed_at: datetime
    evidence: dict[str, Any] = Field(default_factory=dict)


class CandidateResource(BaseModel):
    """Compatible recovery option returned by Agent 3."""

    resource_id: str
    category: ResourceCategory
    provider_name: str
    eta_minutes: int = Field(ge=0)
    estimated_cost_inr: float = Field(ge=0)
    rated_gvw_kg: Optional[float] = Field(default=None, gt=0)
    supports_ev_flatbed: bool = False
    min_temp_c: Optional[float] = None
    available_capacity_kg: Optional[float] = Field(default=None, gt=0)


class RecoveryPlan(BaseModel):
    """Dispatcher-approvable recovery blueprint emitted by Agent 4."""

    plan_id: str
    incident_id: str
    workflow_type: RecoveryWorkflowType
    assigned_resource_ids: list[str] = Field(min_length=1)
    backup_resource_ids: list[str] = Field(default_factory=list)
    estimated_arrival_min: int = Field(ge=0)
    estimated_transfer_or_repair_min: int = Field(ge=0)
    total_estimated_cost_inr: float = Field(ge=0)
    validated_against_cargo_ttb: bool = False
    validated_against_sla_window: bool = False
    rationale: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_plan_checks(self) -> "RecoveryPlan":
        """Ensure every feasible plan declares at least one validation criterion."""
        if not (self.validated_against_cargo_ttb or self.validated_against_sla_window):
            raise ValueError(
                "RecoveryPlan must validate against cargo TTB and/or SLA/operational window"
            )
        return self


class NoFeasiblePlan(BaseModel):
    """Explicit infeasibility outcome when no candidate satisfies hard constraints."""

    incident_id: str
    violated_constraints: list[str] = Field(min_length=1)
    bottleneck_summary: str = Field(min_length=1)
    mitigation_options: list[str] = Field(default_factory=list)
    escalated_at: datetime


class ClosureMilestones(BaseModel):
    """Workstream evidence required before Agent 5 may close an incident."""

    repair_or_charge_completed: bool = False
    trip_resumed_confirmed: bool = False
    cargo_handed_over_or_delivered: bool = False
    disabled_vehicle_recovered: bool = False
    tow_pickup_confirmed: bool = False
    load_handoff_confirmed: bool = False


class ExecutionSaga(BaseModel):
    """Stateful execution tracker managed by Agent 5."""

    saga_id: str
    incident_id: str
    plan_id: str
    workflow_type: RecoveryWorkflowType
    lock_tokens: list[str] = Field(default_factory=list)
    milestones: ClosureMilestones = Field(default_factory=ClosureMilestones)
    state: str = "RESERVED"
    updated_at: datetime

    def can_close(self) -> bool:
        """Apply workflow-specific closure rules cleanly per incident type."""
        m = self.milestones
        if self.workflow_type in {
            RecoveryWorkflowType.ROADSIDE_REPAIR,
            RecoveryWorkflowType.MOBILE_CHARGE,
        }:
            return m.repair_or_charge_completed and m.trip_resumed_confirmed
        if self.workflow_type == RecoveryWorkflowType.TOW_ONLY:
            return m.tow_pickup_confirmed and m.disabled_vehicle_recovered and m.load_handoff_confirmed
        if self.workflow_type == RecoveryWorkflowType.TOW_AND_TRANSFER:
            return m.cargo_handed_over_or_delivered and m.disabled_vehicle_recovered
        return False
