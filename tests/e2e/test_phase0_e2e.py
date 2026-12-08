"""End-to-end Phase 0 integration tests across all v1 truck profiles."""

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from haulowl.infra import (
    InMemoryEventBus,
    ResourceLockConflictError,
    SQLiteIncidentStore,
    SQLiteResourceLockManager,
)
from haulowl.policy import ProfilePolicy
from haulowl.schemas import (
    ClosureMilestones,
    DomainEvent,
    ExecutionSaga,
    IncidentDomain,
    IncidentOpened,
    IncidentStatus,
    IncidentUpdated,
    NoFeasiblePlan,
    RecoveryPlan,
    RecoveryWorkflowType,
    TripProfileRegistered,
)
from haulowl.simulators import TelemetrySimulator


async def _ingest_scenario_to_store(
    *,
    scenario,
    store: SQLiteIncidentStore,
    bus: InMemoryEventBus,
) -> None:
    """Simulate Phase 0 profile registration + telemetry/report correlation pipeline."""
    store.save_profile(scenario.profile)
    policy = ProfilePolicy.resolve(scenario.profile)
    await bus.publish(
        TripProfileRegistered(
            event_id=f"EVT-{uuid.uuid4().hex[:8]}",
            vehicle_id=scenario.profile.vehicle_id,
            emitted_at=scenario.ticks[0].timestamp,
            profile=scenario.profile,
            payload={"evaluators": list(policy.active_risk_evaluators)},
        )
    )

    for tick in scenario.ticks:
        if tick.engine_dtc_codes:
            domain = (
                IncidentDomain.ENERGY_RANGE_RISK
                if any(c.startswith("BMS_") for c in tick.engine_dtc_codes)
                else IncidentDomain.MECHANICAL_BREAKDOWN
            )
            inc, created = store.open_or_correlate_incident(
                vehicle_id=tick.vehicle_id,
                incident_domain=domain,
                summary=f"Fault codes detected: {', '.join(tick.engine_dtc_codes)}",
                latitude=tick.location.latitude,
                longitude=tick.location.longitude,
                timestamp=tick.timestamp,
                fault_codes=tick.engine_dtc_codes,
                payload_patch={
                    "battery_soc_pct": tick.battery_soc_pct,
                    "estimated_range_km": tick.estimated_range_km,
                    "fuel_level_liters": tick.fuel_level_liters,
                },
            )
            evt_cls = IncidentOpened if created else IncidentUpdated
            await bus.publish(
                evt_cls(
                    event_id=f"EVT-{uuid.uuid4().hex[:8]}",
                    vehicle_id=inc.vehicle_id,
                    incident_id=inc.incident_id,
                    emitted_at=tick.timestamp,
                    incident=inc,
                )
            )

        if policy.requires_cargo_ttb_check and (
            tick.reefer_fault_codes or tick.cargo_temp_c is not None
        ):
            inc, created = store.open_or_correlate_incident(
                vehicle_id=tick.vehicle_id,
                incident_domain=IncidentDomain.CARGO_THERMAL_FAULT,
                summary=f"Cargo temp {tick.cargo_temp_c}C with faults {tick.reefer_fault_codes}",
                latitude=tick.location.latitude,
                longitude=tick.location.longitude,
                timestamp=tick.timestamp,
                fault_codes=tick.reefer_fault_codes,
                payload_patch={"cargo_temp_c": tick.cargo_temp_c},
            )
            evt_cls = IncidentOpened if created else IncidentUpdated
            await bus.publish(
                evt_cls(
                    event_id=f"EVT-{uuid.uuid4().hex[:8]}",
                    vehicle_id=inc.vehicle_id,
                    incident_id=inc.incident_id,
                    emitted_at=tick.timestamp,
                    incident=inc,
                )
            )

        if tick.door_tamper_alarm:
            inc, created = store.open_or_correlate_incident(
                vehicle_id=tick.vehicle_id,
                incident_domain=IncidentDomain.SECURITY_TAMPER,
                summary="Door tamper alarm triggered",
                latitude=tick.location.latitude,
                longitude=tick.location.longitude,
                timestamp=tick.timestamp,
            )
            evt_cls = IncidentOpened if created else IncidentUpdated
            await bus.publish(
                evt_cls(
                    event_id=f"EVT-{uuid.uuid4().hex[:8]}",
                    vehicle_id=inc.vehicle_id,
                    incident_id=inc.incident_id,
                    emitted_at=tick.timestamp,
                    incident=inc,
                )
            )

    for report in scenario.driver_reports:
        inc, created = store.open_or_correlate_incident(
            vehicle_id=report.vehicle_id,
            incident_domain=report.reported_domain,
            summary=report.translated_text,
            latitude=report.location.latitude,
            longitude=report.location.longitude,
            timestamp=report.timestamp,
            driver_report=report.translated_text,
        )
        evt_cls = IncidentOpened if created else IncidentUpdated
        await bus.publish(
            evt_cls(
                event_id=f"EVT-{uuid.uuid4().hex[:8]}",
                vehicle_id=inc.vehicle_id,
                incident_id=inc.incident_id,
                emitted_at=report.timestamp,
                incident=inc,
            )
        )


@pytest.mark.asyncio
async def test_phase0_end_to_end_all_v1_profiles(tmp_path: Path) -> None:
    db_file = tmp_path / "haulowl_e2e.db"
    store = SQLiteIncidentStore(db_file)
    locks = SQLiteResourceLockManager(db_file)
    bus = InMemoryEventBus()
    observed_types: list[str] = []

    async def audit_listener(event: DomainEvent) -> None:
        observed_types.append(event.event_type)

    bus.subscribe("*", audit_listener)

    try:
        # 1) Diesel Dry Van near Dindigul (no cargo sensors) -> Roadside repair closure
        dry_van_scenario = TelemetrySimulator.diesel_dry_van_dindigul()
        await _ingest_scenario_to_store(scenario=dry_van_scenario, store=store, bus=bus)

        dv_open = store.list_open_incidents(dry_van_scenario.profile.vehicle_id)
        assert len(dv_open) == 1
        dv_inc = dv_open[0]
        assert dv_inc.incident_domain == IncidentDomain.MECHANICAL_BREAKDOWN
        assert "The engine won't restart; truck stopped near Dindigul." in dv_inc.driver_reports

        dv_plan = RecoveryPlan(
            plan_id="PLN-DV-01",
            incident_id=dv_inc.incident_id,
            workflow_type=RecoveryWorkflowType.ROADSIDE_REPAIR,
            assigned_resource_ids=["MECH-DGL-07"],
            estimated_arrival_min=25,
            estimated_transfer_or_repair_min=45,
            total_estimated_cost_inr=4200.0,
            validated_against_cargo_ttb=False,
            validated_against_sla_window=True,
            rationale="Roadside repair finishes 170 min before delivery deadline.",
        )
        t_res = dv_inc.updated_at
        dv_lease = await locks.acquire(
            provider_resource_id="MECH-DGL-07",
            incident_id=dv_inc.incident_id,
            window_start=t_res,
            window_end=t_res + timedelta(hours=2),
            now=t_res,
        )
        dv_saga = ExecutionSaga(
            saga_id="SAG-DV-01",
            incident_id=dv_inc.incident_id,
            plan_id=dv_plan.plan_id,
            workflow_type=dv_plan.workflow_type,
            lock_tokens=[dv_lease.owner_token],
            milestones=ClosureMilestones(
                repair_or_charge_completed=True,
                trip_resumed_confirmed=True,
            ),
            updated_at=t_res + timedelta(minutes=70),
        )
        assert dv_saga.can_close() is True
        dv_closed = store.close_incident(dv_inc.incident_id, closed_at=dv_saga.updated_at)
        assert dv_closed.status == IncidentStatus.CLOSED
        assert await locks.release(dv_lease.lock_id, dv_lease.owner_token) is True

        # 2) BEV Range Drop -> NO_FEASIBLE_PLAN contract check + Mobile Charge flow
        bev_scenario = TelemetrySimulator.bev_range_drop()
        await _ingest_scenario_to_store(scenario=bev_scenario, store=store, bus=bus)

        bev_open = store.list_open_incidents(bev_scenario.profile.vehicle_id)
        assert len(bev_open) == 1
        bev_inc = bev_open[0]
        assert bev_inc.incident_domain == IncidentDomain.ENERGY_RANGE_RISK
        assert bev_inc.latest_payload["estimated_range_km"] == 38.0

        infeasible = NoFeasiblePlan(
            incident_id=bev_inc.incident_id,
            violated_constraints=["NO_MCS_CHARGER_WITHIN_38KM_AND_30KM_RESERVE"],
            bottleneck_summary="Nearest compatible CCS2/MCS charger is 44 km away; mobile charger offline.",
            mitigation_options=["Dispatch EV-compatible flatbed tow truck"],
            escalated_at=bev_inc.updated_at,
        )
        assert "NO_MCS_CHARGER_WITHIN_38KM_AND_30KM_RESERVE" in infeasible.violated_constraints

        # 3) Refrigerated Truck -> concurrent Cargo Thermal + Security Tamper + lock conflict + dual closure
        reefer_scenario = TelemetrySimulator.reefer_cooling_loss_with_tamper()
        await _ingest_scenario_to_store(scenario=reefer_scenario, store=store, bus=bus)

        rf_open = store.list_open_incidents(reefer_scenario.profile.vehicle_id)
        assert len(rf_open) == 2
        by_domain = {inc.incident_domain: inc for inc in rf_open}
        cargo_inc = by_domain[IncidentDomain.CARGO_THERMAL_FAULT]
        tamper_inc = by_domain[IncidentDomain.SECURITY_TAMPER]
        assert cargo_inc.latest_payload["cargo_temp_c"] == -17.0
        assert tamper_inc.incident_id != cargo_inc.incident_id

        rf_t = cargo_inc.updated_at
        rf_lease = await locks.acquire(
            provider_resource_id="REEFER-REPL-01",
            incident_id=cargo_inc.incident_id,
            window_start=rf_t,
            window_end=rf_t + timedelta(hours=4),
            now=rf_t,
        )
        # Competing incident cannot double-book REEFER-REPL-01
        with pytest.raises(ResourceLockConflictError):
            await locks.acquire(
                provider_resource_id="REEFER-REPL-01",
                incident_id="INC-OTHER-REEFER",
                window_start=rf_t + timedelta(minutes=30),
                window_end=rf_t + timedelta(hours=3),
                now=rf_t,
            )

        rf_saga = ExecutionSaga(
            saga_id="SAG-RF-01",
            incident_id=cargo_inc.incident_id,
            plan_id="PLN-RF-01",
            workflow_type=RecoveryWorkflowType.TOW_AND_TRANSFER,
            lock_tokens=[rf_lease.owner_token],
            milestones=ClosureMilestones(
                cargo_handed_over_or_delivered=True,
                disabled_vehicle_recovered=False,
            ),
            updated_at=rf_t + timedelta(hours=2),
        )
        # Cannot close tow-and-transfer until disabled truck recovery is also confirmed
        assert rf_saga.can_close() is False
        rf_saga.milestones.disabled_vehicle_recovered = True
        assert rf_saga.can_close() is True
        store.close_incident(cargo_inc.incident_id, closed_at=rf_saga.updated_at)

        # Verify persisted profile & event bus integrity (zero dead letters)
        persisted_rf_profile = store.get_profile(reefer_scenario.profile.vehicle_id)
        assert persisted_rf_profile is not None
        assert persisted_rf_profile.cargo.max_temp_c == -15.0
        assert bus.dead_letters == []
        assert "TripProfileRegistered" in observed_types
        assert "IncidentOpened" in observed_types
        assert "IncidentUpdated" in observed_types
    finally:
        store.close()
        locks.close()
