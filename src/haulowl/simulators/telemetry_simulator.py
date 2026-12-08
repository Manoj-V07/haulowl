"""Synthetic telemetry and driver report simulator for Phase 0 v1 truck profiles."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from haulowl.schemas.events import DriverReport, GeoLocation, TelemetryTick
from haulowl.schemas.incident import IncidentDomain
from haulowl.schemas.profile import (
    BodyType,
    CargoCategory,
    CargoSpec,
    ChargerConnector,
    DimensionsWeight,
    Powertrain,
    SafetyReserveConfig,
    VehicleShipmentProfile,
)


@dataclass(frozen=True)
class SimulatedScenario:
    """Bundled trip profile, telemetry sequence, and driver reports."""

    name: str
    profile: VehicleShipmentProfile
    ticks: list[TelemetryTick]
    driver_reports: list[DriverReport]


class TelemetrySimulator:
    """Produces deterministic test scenarios for v1 truck profiles."""

    @staticmethod
    def diesel_dry_van_dindigul(
        base_time: datetime | None = None,
    ) -> SimulatedScenario:
        """Diesel dry van breakdown near Dindigul without cargo sensors."""
        t0 = base_time or datetime(2026, 12, 8, 14, 0, tzinfo=timezone.utc)
        profile = VehicleShipmentProfile(
            profile_id="PROF-DRYVAN-001",
            vehicle_id="TN-57-DV-1042",
            body_type=BodyType.DRY_VAN,
            powertrain=Powertrain.DIESEL,
            cargo=CargoSpec(
                category=CargoCategory.GENERAL_DRY,
                description="Packaged retail textiles",
                payload_weight_kg=9500.0,
            ),
            dimensions_weight=DimensionsWeight(
                height_m=3.8,
                width_m=2.5,
                length_m=9.6,
                loaded_gvw_kg=18500.0,
                axle_count=3,
            ),
            delivery_deadline=t0 + timedelta(hours=4),
            safety_reserve=SafetyReserveConfig(
                min_fuel_reserve_liters=30.0,
                min_range_reserve_km=35.0,
            ),
            has_cargo_sensors=False,
        )
        dindigul = GeoLocation(
            latitude=10.3673, longitude=77.9803, speed_kmh=0.0, heading_deg=182.0
        )
        ticks = [
            TelemetryTick(
                vehicle_id=profile.vehicle_id,
                timestamp=t0,
                location=GeoLocation(
                    latitude=10.3820, longitude=77.9750, speed_kmh=62.0, heading_deg=180.0
                ),
                ignition_on=True,
                fuel_level_liters=110.0,
                estimated_range_km=380.0,
            ),
            TelemetryTick(
                vehicle_id=profile.vehicle_id,
                timestamp=t0 + timedelta(minutes=3),
                location=dindigul,
                ignition_on=False,
                engine_dtc_codes=["P0335"],
                fuel_level_liters=109.2,
                estimated_range_km=377.0,
            ),
        ]
        reports = [
            DriverReport(
                report_id="RPT-DV-01",
                vehicle_id=profile.vehicle_id,
                timestamp=t0 + timedelta(minutes=4),
                language="ta",
                raw_transcript="வண்டி ஸ்டார்ட் ஆகல, திண்டுக்கல் பக்கம் நின்னுடுச்சு",
                translated_text="The engine won't restart; truck stopped near Dindigul.",
                reported_domain=IncidentDomain.MECHANICAL_BREAKDOWN,
                location=dindigul,
            )
        ]
        return SimulatedScenario(
            name="diesel_dry_van_dindigul",
            profile=profile,
            ticks=ticks,
            driver_reports=reports,
        )

    @staticmethod
    def bev_range_drop(base_time: datetime | None = None) -> SimulatedScenario:
        """Battery electric truck losing estimated range mid-corridor."""
        t0 = base_time or datetime(2026, 12, 8, 15, 0, tzinfo=timezone.utc)
        profile = VehicleShipmentProfile(
            profile_id="PROF-BEV-002",
            vehicle_id="TN-58-EV-2209",
            body_type=BodyType.DRY_VAN,
            powertrain=Powertrain.BEV,
            cargo=CargoSpec(
                category=CargoCategory.GENERAL_DRY,
                description="E-commerce parcels",
                payload_weight_kg=6200.0,
            ),
            dimensions_weight=DimensionsWeight(
                height_m=3.6,
                width_m=2.45,
                length_m=8.5,
                loaded_gvw_kg=15500.0,
                axle_count=2,
            ),
            delivery_deadline=t0 + timedelta(hours=5),
            safety_reserve=SafetyReserveConfig(
                min_soc_reserve_pct=15.0,
                min_range_reserve_km=30.0,
            ),
            charger_connectors=[ChargerConnector.CCS2, ChargerConnector.MCS],
            has_cargo_sensors=False,
        )
        ticks = [
            TelemetryTick(
                vehicle_id=profile.vehicle_id,
                timestamp=t0,
                location=GeoLocation(
                    latitude=10.5200, longitude=77.9100, speed_kmh=58.0, heading_deg=175.0
                ),
                battery_soc_pct=28.0,
                estimated_range_km=92.0,
            ),
            TelemetryTick(
                vehicle_id=profile.vehicle_id,
                timestamp=t0 + timedelta(minutes=10),
                location=GeoLocation(
                    latitude=10.4400, longitude=77.9400, speed_kmh=48.0, heading_deg=178.0
                ),
                battery_soc_pct=14.0,
                estimated_range_km=38.0,
                engine_dtc_codes=["BMS_DERATE_04"],
            ),
        ]
        return SimulatedScenario(
            name="bev_range_drop",
            profile=profile,
            ticks=ticks,
            driver_reports=[],
        )

    @staticmethod
    def reefer_cooling_loss_with_tamper(
        base_time: datetime | None = None,
    ) -> SimulatedScenario:
        """Refrigerated box truck losing cooling near Dindigul plus concurrent tamper alert."""
        t0 = base_time or datetime(2026, 12, 8, 16, 0, tzinfo=timezone.utc)
        profile = VehicleShipmentProfile(
            profile_id="PROF-REEFER-003",
            vehicle_id="TN-59-RF-8811",
            body_type=BodyType.REEFER,
            powertrain=Powertrain.DIESEL,
            cargo=CargoSpec(
                category=CargoCategory.FROZEN_FOOD,
                description="Frozen seafood export",
                payload_weight_kg=11200.0,
                min_temp_c=-24.0,
                max_temp_c=-15.0,
                max_exposure_minutes=45,
                high_value_theft_sensitive=True,
            ),
            dimensions_weight=DimensionsWeight(
                height_m=4.0,
                width_m=2.55,
                length_m=10.2,
                loaded_gvw_kg=22000.0,
                axle_count=3,
            ),
            delivery_deadline=t0 + timedelta(hours=3),
            safety_reserve=SafetyReserveConfig(
                min_fuel_reserve_liters=35.0,
                min_range_reserve_km=40.0,
            ),
            has_cargo_sensors=True,
        )
        pos = GeoLocation(
            latitude=10.3510, longitude=77.9880, speed_kmh=0.0, heading_deg=176.0
        )
        ticks = [
            TelemetryTick(
                vehicle_id=profile.vehicle_id,
                timestamp=t0,
                location=pos,
                ignition_on=False,
                cargo_temp_c=-19.0,
                reefer_fault_codes=["RF_COMP_TRIP"],
                fuel_level_liters=90.0,
            ),
            TelemetryTick(
                vehicle_id=profile.vehicle_id,
                timestamp=t0 + timedelta(minutes=8),
                location=pos,
                ignition_on=False,
                cargo_temp_c=-17.0,
                reefer_fault_codes=["RF_COMP_TRIP"],
                door_tamper_alarm=True,
            ),
        ]
        reports = [
            DriverReport(
                report_id="RPT-RF-01",
                vehicle_id=profile.vehicle_id,
                timestamp=t0 + timedelta(minutes=1),
                language="ta",
                raw_transcript="கூலிங் ஆஃப் ஆயிடுச்சு, இன்ஜினும் ஸ்டார்ட் ஆகல",
                translated_text="Cooling stopped and the engine won't restart.",
                reported_domain=IncidentDomain.CARGO_THERMAL_FAULT,
                location=pos,
            )
        ]
        return SimulatedScenario(
            name="reefer_cooling_loss_with_tamper",
            profile=profile,
            ticks=ticks,
            driver_reports=reports,
        )
