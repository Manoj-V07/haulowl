"""Profile policy resolver translating truck profiles into agent behavior flags."""

from __future__ import annotations

from dataclasses import dataclass

from haulowl.schemas.profile import (
    BodyType,
    CargoCategory,
    ChargerConnector,
    Powertrain,
    VehicleShipmentProfile,
)


@dataclass(frozen=True)
class ResolvedProfilePolicy:
    """Computed operational policies consumed by Agents 1 through 9."""

    profile_id: str
    vehicle_id: str
    required_telemetry: tuple[str, ...]
    optional_telemetry: tuple[str, ...]
    active_risk_evaluators: tuple[str, ...]
    requires_cargo_ttb_check: bool
    requires_ev_flatbed_towing: bool
    required_charger_connectors: tuple[ChargerConnector, ...]
    min_tow_capacity_kg: float
    max_vehicle_height_m: float
    max_vehicle_length_m: float
    has_hazmat_route_restrictions: bool
    theft_sensitivity_high: bool


class ProfilePolicy:
    """Resolves a VehicleShipmentProfile into deterministic agent policy rules."""

    @staticmethod
    def resolve(profile: VehicleShipmentProfile) -> ResolvedProfilePolicy:
        """Compute active telemetry, risk models, and compatibility constraints."""
        required: list[str] = ["gps"]
        optional: list[str] = ["driver_voice_report", "engine_dtc"]
        risk_evaluators: list[str] = ["sla_breakdown"]

        if profile.powertrain == Powertrain.BEV:
            required.extend(["battery_soc_pct", "estimated_range_km"])
            risk_evaluators.append("bev_reachability")
        else:
            optional.append("fuel_level_liters")

        thermal_cargo = profile.cargo.category in {
            CargoCategory.FROZEN_FOOD,
            CargoCategory.CHILLED_FOOD,
            CargoCategory.PHARMA,
        }
        requires_cargo_ttb = (
            profile.body_type == BodyType.REEFER
            or (thermal_cargo and profile.cargo.max_temp_c is not None)
        )
        if requires_cargo_ttb:
            if profile.has_cargo_sensors:
                required.append("cargo_temp_c")
            else:
                optional.append("cargo_temp_c")
            optional.append("reefer_fault_codes")
            risk_evaluators.append("cargo_thermal_ttb")

        return ResolvedProfilePolicy(
            profile_id=profile.profile_id,
            vehicle_id=profile.vehicle_id,
            required_telemetry=tuple(required),
            optional_telemetry=tuple(optional),
            active_risk_evaluators=tuple(risk_evaluators),
            requires_cargo_ttb_check=requires_cargo_ttb,
            requires_ev_flatbed_towing=profile.powertrain == Powertrain.BEV,
            required_charger_connectors=tuple(profile.charger_connectors),
            min_tow_capacity_kg=profile.dimensions_weight.loaded_gvw_kg,
            max_vehicle_height_m=profile.dimensions_weight.height_m,
            max_vehicle_length_m=profile.dimensions_weight.length_m,
            has_hazmat_route_restrictions=(
                profile.cargo.category == CargoCategory.HAZMAT
                or profile.cargo.hazmat_class is not None
            ),
            theft_sensitivity_high=profile.cargo.high_value_theft_sensitive,
        )
