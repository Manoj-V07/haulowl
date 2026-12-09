"""Vehicle, powertrain, cargo, and dimension profile schemas."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class BodyType(str, Enum):
    """Supported commercial truck body configurations."""

    DRY_VAN = "DRY_VAN"
    REEFER = "REEFER"
    # Planned future integrations (schema-ready)
    FLATBED = "FLATBED"
    TANKER = "TANKER"
    CONTAINER_CHASSIS = "CONTAINER_CHASSIS"
    TIPPER = "TIPPER"


class Powertrain(str, Enum):
    """Supported commercial truck powertrains."""

    DIESEL = "DIESEL"
    BEV = "BEV"
    # Planned future integrations (schema-ready)
    CNG = "CNG"
    LNG = "LNG"
    HYBRID = "HYBRID"
    HYDROGEN = "HYDROGEN"


class CargoCategory(str, Enum):
    """Cargo classifications driving risk thresholds and handling rules."""

    GENERAL_DRY = "GENERAL_DRY"
    FROZEN_FOOD = "FROZEN_FOOD"
    CHILLED_FOOD = "CHILLED_FOOD"
    PHARMA = "PHARMA"
    HAZMAT = "HAZMAT"
    LIVESTOCK = "LIVESTOCK"
    INDUSTRIAL = "INDUSTRIAL"


class ChargerConnector(str, Enum):
    """High-power EV charger connector standards."""

    CCS2 = "CCS2"
    MCS = "MCS"
    CHADEMO = "CHADEMO"


class CargoSpec(BaseModel):
    """Shipment cargo requirements and optional threshold limits."""

    model_config = ConfigDict(allow_inf_nan=False)

    category: CargoCategory = CargoCategory.GENERAL_DRY
    description: str = Field(default="General freight", min_length=1)
    payload_weight_kg: float = Field(gt=0)
    min_temp_c: Optional[float] = Field(default=None, ge=-273.15)
    max_temp_c: Optional[float] = Field(default=None, ge=-273.15)
    max_exposure_minutes: Optional[int] = Field(default=None, gt=0)
    high_value_theft_sensitive: bool = False
    hazmat_class: Optional[str] = None

    @model_validator(mode="after")
    def validate_thermal_bounds(self) -> "CargoSpec":
        """Validate thermal range ordering when both bounds are provided."""
        if (
            self.min_temp_c is not None
            and self.max_temp_c is not None
            and self.min_temp_c >= self.max_temp_c
        ):
            raise ValueError("min_temp_c must be strictly lower than max_temp_c")
        return self


class DimensionsWeight(BaseModel):
    """Physical truck dimensions and loaded gross weight."""

    height_m: float = Field(gt=0, le=5.5)
    width_m: float = Field(gt=0, le=3.5)
    length_m: float = Field(gt=0, le=25.0)
    loaded_gvw_kg: float = Field(gt=0, le=80000.0)
    axle_count: int = Field(default=2, ge=2, le=10)


class SafetyReserveConfig(BaseModel):
    """Energy safety buffer required before reaching fuel or charging stations."""

    model_config = ConfigDict(allow_inf_nan=False)

    min_fuel_reserve_liters: Optional[float] = Field(default=None, ge=0)
    min_soc_reserve_pct: Optional[float] = Field(default=None, ge=0, le=50.0)
    min_range_reserve_km: float = Field(default=25.0, ge=0)


class VehicleShipmentProfile(BaseModel):
    """Unified profile injected into all HaulOwl agents for a trip."""

    profile_id: str = Field(min_length=1)
    vehicle_id: str = Field(min_length=1)
    body_type: BodyType
    powertrain: Powertrain
    cargo: CargoSpec
    dimensions_weight: DimensionsWeight
    delivery_deadline: datetime
    safety_reserve: SafetyReserveConfig = Field(default_factory=SafetyReserveConfig)
    charger_connectors: list[ChargerConnector] = Field(default_factory=list)
    preferred_language: str = Field(default="ta")
    has_cargo_sensors: bool = False

    @model_validator(mode="after")
    def validate_profile_consistency(self) -> "VehicleShipmentProfile":
        """Enforce v1 profile invariants without blocking sensor-free dry vans."""
        thermal_cargo = self.cargo.category in {
            CargoCategory.FROZEN_FOOD,
            CargoCategory.CHILLED_FOOD,
            CargoCategory.PHARMA,
        }
        if self.body_type == BodyType.REEFER or thermal_cargo:
            if self.cargo.max_temp_c is None:
                raise ValueError(
                    "Refrigerated body types or temperature-controlled cargo require cargo.max_temp_c"
                )
        if self.powertrain == Powertrain.BEV:
            if not self.charger_connectors:
                raise ValueError(
                    "Battery electric (BEV) profiles require at least one charger_connectors entry"
                )
            if (
                self.safety_reserve.min_soc_reserve_pct is None
                and self.safety_reserve.min_range_reserve_km <= 0
            ):
                raise ValueError(
                    "BEV profiles require min_soc_reserve_pct or positive min_range_reserve_km"
                )
        return self
