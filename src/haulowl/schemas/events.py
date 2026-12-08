"""Telemetry, driver report, and typed domain event schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, Optional

from pydantic import BaseModel, Field

from haulowl.schemas.incident import IncidentDomain, IncidentRecord, RiskAssessment
from haulowl.schemas.profile import VehicleShipmentProfile


class GeoLocation(BaseModel):
    """WGS84 coordinate with optional speed and heading."""

    latitude: float = Field(ge=-90.0, le=90.0)
    longitude: float = Field(ge=-180.0, le=180.0)
    speed_kmh: float = Field(default=0.0, ge=0.0)
    heading_deg: Optional[float] = Field(default=None, ge=0.0, le=360.0)


class TelemetryTick(BaseModel):
    """Normalized vehicle & optional cargo telemetry frame."""

    vehicle_id: str = Field(min_length=1)
    timestamp: datetime
    location: GeoLocation
    ignition_on: bool = True
    engine_dtc_codes: list[str] = Field(default_factory=list)
    fuel_level_liters: Optional[float] = Field(default=None, ge=0.0)
    battery_soc_pct: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    estimated_range_km: Optional[float] = Field(default=None, ge=0.0)
    cargo_temp_c: Optional[float] = None
    reefer_fault_codes: list[str] = Field(default_factory=list)
    door_tamper_alarm: bool = False


class DriverReport(BaseModel):
    """Voice-transcribed or text driver report from the in-cab assistant."""

    report_id: str = Field(min_length=1)
    vehicle_id: str = Field(min_length=1)
    timestamp: datetime
    language: str = "ta"
    raw_transcript: str = Field(min_length=1)
    translated_text: str = Field(min_length=1)
    reported_domain: IncidentDomain
    location: GeoLocation


class DomainEvent(BaseModel):
    """Envelope published onto the HaulOwl async event bus."""

    event_id: str = Field(min_length=1)
    event_type: str = Field(min_length=1)
    vehicle_id: Optional[str] = None
    incident_id: Optional[str] = None
    emitted_at: datetime
    payload: dict[str, Any] = Field(default_factory=dict)


class TripProfileRegistered(DomainEvent):
    """Emitted when a vehicle trip profile is initialized."""

    event_type: Literal["TripProfileRegistered"] = "TripProfileRegistered"
    profile: VehicleShipmentProfile


class IncidentOpened(DomainEvent):
    """Emitted when Agent 1 creates a new incident record."""

    event_type: Literal["IncidentOpened"] = "IncidentOpened"
    incident: IncidentRecord


class IncidentUpdated(DomainEvent):
    """Emitted when Agent 1 correlates new data onto an open incident."""

    event_type: Literal["IncidentUpdated"] = "IncidentUpdated"
    incident: IncidentRecord


class RiskUpdated(DomainEvent):
    """Emitted when Agent 2 updates risk urgency for an incident."""

    event_type: Literal["RiskUpdated"] = "RiskUpdated"
    assessment: RiskAssessment
