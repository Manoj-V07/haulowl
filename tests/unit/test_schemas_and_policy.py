"""Unit tests for Phase 0 schemas, profile policy resolution, and saga closure rules."""

from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from haulowl.policy import ProfilePolicy
from haulowl.schemas import (
    BodyType,
    CargoCategory,
    CargoSpec,
    ChargerConnector,
    ClosureMilestones,
    DimensionsWeight,
    ExecutionSaga,
    Powertrain,
    RecoveryPlan,
    RecoveryWorkflowType,
    SafetyReserveConfig,
    VehicleShipmentProfile,
)
from haulowl.simulators import TelemetrySimulator


def test_diesel_dry_van_profile_needs_no_cargo_sensors() -> None:
    scenario = TelemetrySimulator.diesel_dry_van_dindigul()
    policy = ProfilePolicy.resolve(scenario.profile)

    assert policy.requires_cargo_ttb_check is False
    assert policy.requires_ev_flatbed_towing is False
    assert policy.active_risk_evaluators == ("sla_breakdown",)
    assert policy.min_tow_capacity_kg == 18500.0
    assert "cargo_temp_c" not in policy.required_telemetry


def test_reefer_profile_requires_max_temp_and_valid_bounds() -> None:
    deadline = datetime(2026, 12, 8, 20, 0, tzinfo=timezone.utc)
    dims = DimensionsWeight(height_m=4.0, width_m=2.5, length_m=10.0, loaded_gvw_kg=20000.0)

    with pytest.raises(ValidationError):
        VehicleShipmentProfile(
            profile_id="BAD-REEFER-1",
            vehicle_id="TN-01-RF-1",
            body_type=BodyType.REEFER,
            powertrain=Powertrain.DIESEL,
            cargo=CargoSpec(category=CargoCategory.FROZEN_FOOD, payload_weight_kg=8000.0),
            dimensions_weight=dims,
            delivery_deadline=deadline,
        )

    with pytest.raises(ValidationError):
        CargoSpec(
            category=CargoCategory.FROZEN_FOOD,
            payload_weight_kg=8000.0,
            min_temp_c=-10.0,
            max_temp_c=-15.0,
        )

    scenario = TelemetrySimulator.reefer_cooling_loss_with_tamper()
    policy = ProfilePolicy.resolve(scenario.profile)
    assert policy.requires_cargo_ttb_check is True
    assert "cargo_thermal_ttb" in policy.active_risk_evaluators
    assert "cargo_temp_c" in policy.required_telemetry
    assert policy.theft_sensitivity_high is True


def test_bev_profile_requires_connectors_and_reserve() -> None:
    deadline = datetime(2026, 12, 8, 20, 0, tzinfo=timezone.utc)
    dims = DimensionsWeight(height_m=3.6, width_m=2.4, length_m=8.5, loaded_gvw_kg=15000.0)

    with pytest.raises(ValidationError):
        VehicleShipmentProfile(
            profile_id="BAD-BEV-1",
            vehicle_id="TN-01-EV-1",
            body_type=BodyType.DRY_VAN,
            powertrain=Powertrain.BEV,
            cargo=CargoSpec(payload_weight_kg=5000.0),
            dimensions_weight=dims,
            delivery_deadline=deadline,
            charger_connectors=[],
        )

    with pytest.raises(ValidationError):
        VehicleShipmentProfile(
            profile_id="BAD-BEV-2",
            vehicle_id="TN-01-EV-2",
            body_type=BodyType.DRY_VAN,
            powertrain=Powertrain.BEV,
            cargo=CargoSpec(payload_weight_kg=5000.0),
            dimensions_weight=dims,
            delivery_deadline=deadline,
            charger_connectors=[ChargerConnector.CCS2],
            safety_reserve=SafetyReserveConfig(min_soc_reserve_pct=None, min_range_reserve_km=0.0),
        )

    scenario = TelemetrySimulator.bev_range_drop()
    policy = ProfilePolicy.resolve(scenario.profile)
    assert policy.requires_ev_flatbed_towing is True
    assert "bev_reachability" in policy.active_risk_evaluators
    assert policy.required_charger_connectors == (ChargerConnector.CCS2, ChargerConnector.MCS)


def test_recovery_plan_validation_flag_required() -> None:
    with pytest.raises(ValidationError):
        RecoveryPlan(
            plan_id="PLN-BAD",
            incident_id="INC-1",
            workflow_type=RecoveryWorkflowType.ROADSIDE_REPAIR,
            assigned_resource_ids=["MECH-1"],
            estimated_arrival_min=30,
            estimated_transfer_or_repair_min=45,
            total_estimated_cost_inr=3500.0,
            validated_against_cargo_ttb=False,
            validated_against_sla_window=False,
            rationale="Unvalidated",
        )


def test_execution_saga_workflow_specific_closure_rules() -> None:
    now = datetime.now(timezone.utc)

    roadside = ExecutionSaga(
        saga_id="SAG-1",
        incident_id="INC-1",
        plan_id="PLN-1",
        workflow_type=RecoveryWorkflowType.ROADSIDE_REPAIR,
        milestones=ClosureMilestones(repair_or_charge_completed=True, trip_resumed_confirmed=False),
        updated_at=now,
    )
    assert roadside.can_close() is False
    roadside.milestones.trip_resumed_confirmed = True
    assert roadside.can_close() is True

    tow_transfer = ExecutionSaga(
        saga_id="SAG-2",
        incident_id="INC-2",
        plan_id="PLN-2",
        workflow_type=RecoveryWorkflowType.TOW_AND_TRANSFER,
        milestones=ClosureMilestones(
            cargo_handed_over_or_delivered=True, disabled_vehicle_recovered=False
        ),
        updated_at=now,
    )
    assert tow_transfer.can_close() is False
    tow_transfer.milestones.disabled_vehicle_recovered = True
    assert tow_transfer.can_close() is True
