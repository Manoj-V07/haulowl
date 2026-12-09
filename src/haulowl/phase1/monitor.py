"""Agent 1. Correlate telemetry and driver evidence into open dossiers."""

import asyncio
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from haulowl.infra.observed import observed

from haulowl.policy.profile_policy import ProfilePolicy
from haulowl.schemas.events import (
    DriverReportReceived, GeoLocation, IncidentOpened, IncidentUpdated, LoopBRiskSignal, TelemetryReceived,
)
from haulowl.schemas.incident import IncidentDomain as Domain

from .bev_reachability_scorer import nearest_compatible, reserve_margin
from .cargo_ttb_scorer import thermal_projection

log = logging.getLogger(__name__)


class InputError(ValueError):
    """An input cannot be accepted by the monitoring service."""


def utcnow():
    return datetime.now(timezone.utc)


def age_seconds(now, observed):
    return (now - observed).total_seconds()


@dataclass
class VehicleState:
    profile_id: str
    last_tick: datetime | None = None
    gps: tuple[datetime, GeoLocation] | None = None
    readings: dict[str, tuple[datetime, Any]] = field(default_factory=dict)
    moving_at: datetime | None = None
    stopped_at: datetime | None = None
    last_motion_sample: datetime | None = None
    reports: dict[str, datetime] = field(default_factory=dict)


class VehicleMonitoringAgent:
    def __init__(self, bus, incidents, temperatures, chargers, policy_for, clock=utcnow):
        self.bus = bus
        self.incidents = incidents
        self.temperatures = temperatures
        self.chargers = chargers
        self.policy_for = policy_for
        self.clock = clock
        self.vehicles: dict[str, VehicleState] = {}
        self.locks: dict[str, asyncio.Lock] = {}
        bus.subscribe("TelemetryTick", self.handle)
        bus.subscribe("DriverReport", self.handle)
        bus.subscribe("LoopBRiskSignal", self.handle_loop_b)

    async def handle_loop_b(self, event: LoopBRiskSignal):
        vehicle = event.vehicle_id
        async with self.locks.setdefault(vehicle, asyncio.Lock()):
            profile = await asyncio.to_thread(self.incidents.get_profile, vehicle)
            now = self.clock()
            if profile is None or profile.profile_id != event.profile_id or event.expires_at <= now:
                return
            domain = (Domain.ENERGY_RANGE_RISK if event.reason == "NO_REACHABLE_ENERGY_STOP"
                      else Domain.ROUTE_SAFETY_DELAY)
            existing = next((case for case in await asyncio.to_thread(self.incidents.list_open_incidents, vehicle)
                             if case.incident_domain == domain), None)
            if existing is None and not event.active:
                return
            state = self.vehicles.get(vehicle, VehicleState(profile.profile_id))
            if state.profile_id != profile.profile_id:
                state = VehicleState(profile.profile_id)
            await self.correlate(
                domain, (event.reason, []) if event.active else None, existing, profile, ProfilePolicy.resolve(profile),
                self.policy_for(profile), state, now, None, source_id=event.event_id, loop_signal=event,
            )

    async def refresh_open_cases(self):
        """Advance SLA and thermal assessments and expire sensor readings during silence."""
        cases = await asyncio.to_thread(self.incidents.list_open_incidents)
        async with asyncio.TaskGroup() as tasks:
            for vehicle in {case.vehicle_id for case in cases}:
                tasks.create_task(self.refresh_vehicle(vehicle))

    async def refresh_vehicle(self, vehicle):
        async with self.locks.setdefault(vehicle, asyncio.Lock()):
            try:
                profile = await asyncio.to_thread(self.incidents.get_profile, vehicle)
                if profile is None:
                    return
                state = self.vehicles.get(vehicle)
                if state is None or state.profile_id != profile.profile_id:
                    state = VehicleState(profile.profile_id)
                policy = self.policy_for(profile)
                resolved = ProfilePolicy.resolve(profile)
                now = self.clock()
                for case in await asyncio.to_thread(self.incidents.list_open_incidents, vehicle):
                    await self.correlate(
                        case.incident_domain, None, case, profile, resolved, policy, state, now, None,
                    )
            except Exception:
                log.exception("incident_refresh_failed", extra={"vehicle_id": vehicle})

    async def handle(self, event):
        if isinstance(event, TelemetryReceived):
            message = event.tick
        elif isinstance(event, DriverReportReceived):
            message = event.report
        else:
            raise TypeError("Expected typed telemetry or driver report")
        vehicle = message.vehicle_id
        async with self.locks.setdefault(vehicle, asyncio.Lock()):
            profile = await asyncio.to_thread(self.incidents.get_profile, vehicle)
            if profile is None:
                raise InputError("Vehicle has no registered shipment profile")
            now = self.clock()
            stamp = message.timestamp
            if stamp.utcoffset() is None:
                raise InputError("An explicit timestamp offset is required")
            policy = self.policy_for(profile)
            telemetry = isinstance(event, TelemetryReceived)
            max_age = policy.telemetry_max_age_seconds if telemetry else policy.report_max_age_seconds
            age = age_seconds(now, stamp)
            if age < -policy.future_tolerance_seconds:
                raise InputError("Timestamp exceeds allowed future skew")
            if age > max_age:
                if not telemetry:
                    raise InputError("Driver report exceeds the allowed age")
                event.payload["disposition"] = "stale"
                return
            previous = self.vehicles.get(vehicle)
            if previous is None or previous.profile_id != profile.profile_id:
                previous = VehicleState(profile.profile_id)
            updated = VehicleState(
                profile_id=profile.profile_id, last_tick=previous.last_tick, gps=previous.gps,
                readings=previous.readings.copy(), moving_at=previous.moving_at,
                stopped_at=previous.stopped_at, last_motion_sample=previous.last_motion_sample,
                reports={
                    key: time for key, time in previous.reports.items()
                    if age_seconds(now, time) <= policy.report_max_age_seconds
                },
            )
            if telemetry and previous.last_tick is not None and stamp <= previous.last_tick:
                event.payload["disposition"] = "duplicate_or_out_of_order"
                return
            if not telemetry and message.report_id in updated.reports:
                event.payload["disposition"] = "duplicate_report"
                return
            if message.location is not None and (updated.gps is None or stamp >= updated.gps[0]):
                updated.gps = stamp, message.location
            resolved = ProfilePolicy.resolve(profile)
            open_cases = {
                item.incident_domain: item for item in await asyncio.to_thread(
                    self.incidents.list_open_incidents, vehicle
                )
            }
            if telemetry:
                anomalies = await self.detect(message, updated, profile, resolved, policy, now)
                domains = dict.fromkeys((*anomalies, *open_cases))
            else:
                anomalies = {message.reported_domain: ("DRIVER_REPORT", [])}
                domains = anomalies
                updated.reports[message.report_id] = stamp

            failures = []
            for domain in domains:
                try:
                    await self.correlate(
                        domain, anomalies.get(domain), open_cases.get(domain), profile,
                        resolved, policy, updated, now, None if telemetry else message,
                        source_id=(
                            f"telemetry:{stamp.astimezone(timezone.utc).isoformat()}"
                            if telemetry else f"report:{message.report_id}"
                        ),
                    )
                except Exception as exc:
                    failures.append(exc)
                    log.exception("incident_correlation_failed", extra={
                        "vehicle_id": vehicle, "domain": domain.value,
                    })
            if failures:
                raise failures[0]
            self.vehicles[vehicle] = updated
            event.payload["disposition"] = "processed"

    @observed("agent1.detect")
    async def detect(self, tick, state, profile, resolved, policy, now):
        stamp = tick.timestamp
        old_range = state.readings.get("estimated_range_km")
        fields = tick.model_dump(exclude_unset=True, exclude={"vehicle_id", "timestamp", "location"})
        for name, value in fields.items():
            if value is None:
                state.readings.pop(name, None)
            else:
                state.readings[name] = stamp, value

        speed_known = tick.location is not None and "speed_kmh" in tick.location.model_fields_set
        if speed_known:
            if tick.location.speed_kmh > policy.stationary_kmh:
                state.moving_at, state.stopped_at = stamp, None
            elif self.reading(state, "ignition_on", now, policy) and state.moving_at is not None:
                if state.last_motion_sample and age_seconds(stamp, state.last_motion_sample) > policy.stop_sample_gap_seconds:
                    state.moving_at, state.stopped_at = None, None
                else:
                    state.stopped_at = state.stopped_at or stamp
            else:
                state.moving_at, state.stopped_at = None, None
            state.last_motion_sample = stamp
        elif tick.ignition_on is False:
            state.moving_at, state.stopped_at = None, None
        state.last_tick = stamp

        anomalies = {}
        faults = [code for code in tick.engine_dtc_codes if code not in policy.ignored_engine_dtc_codes]
        if "bev_reachability" in resolved.active_risk_evaluators:
            faults.extend(tick.bms_fault_codes)
        if faults:
            anomalies[Domain.MECHANICAL_BREAKDOWN] = "POWERTRAIN_FAULT", faults
        elif speed_known and state.stopped_at and age_seconds(stamp, state.stopped_at) >= policy.stop_duration_seconds:
            anomalies[Domain.MECHANICAL_BREAKDOWN] = "UNEXPECTED_STOP", []

        if "bev_reachability" in resolved.active_risk_evaluators:
            remaining = tick.estimated_range_km
            reserve = profile.safety_reserve
            soc = self.reading(state, "battery_soc_pct", now, policy)
            at_reserve = (remaining is not None and remaining <= reserve.min_range_reserve_km)
            low_soc = (soc is not None and reserve.min_soc_reserve_pct is not None
                       and soc <= reserve.min_soc_reserve_pct)
            low_soc = low_soc or soc == 0
            dropped = (remaining is not None and old_range is not None
                       and age_seconds(stamp, old_range[0]) <= policy.range_drop_window_minutes * 60
                       and old_range[1] - remaining >= policy.range_drop_km)
            unsafe = False
            if remaining is not None and not (at_reserve or low_soc or dropped) and self.fresh_gps(state, now, policy):
                try:
                    candidates = await asyncio.wait_for(
                        self.chargers.candidates(profile, state.gps[1]), policy.dependency_timeout_seconds
                    )
                    charger = nearest_compatible(
                        candidates, resolved.required_charger_connectors, profile.dimensions_weight
                    )
                    unsafe = charger is None or reserve_margin(
                        remaining, soc, charger.route_distance_km, reserve
                    ) < 0
                except Exception:
                    log.warning("charger_detection_lookup_failed", extra={"vehicle_id": profile.vehicle_id}, exc_info=True)
            if at_reserve or low_soc or dropped or unsafe:
                anomalies[Domain.ENERGY_RANGE_RISK] = "BEV_RANGE_ANOMALY", []

        if resolved.requires_cargo_ttb_check:
            ttb = None
            if tick.cargo_temp_c is not None:
                try:
                    await asyncio.wait_for(
                        self.temperatures.append(profile.vehicle_id, profile.profile_id, stamp, tick.cargo_temp_c),
                        policy.dependency_timeout_seconds,
                    )
                    samples = await self.temperature_series(profile, policy, stamp)
                except Exception:
                    log.warning("temperature_detection_history_unavailable", extra={"vehicle_id": profile.vehicle_id}, exc_info=True)
                    samples = [(stamp, tick.cargo_temp_c)]
                _, ttb = thermal_projection(samples, profile.cargo)
            if tick.reefer_fault_codes or (ttb is not None and ttb <= policy.thermal_trigger_minutes):
                anomalies[Domain.CARGO_THERMAL_FAULT] = "CARGO_THERMAL_ALARM", tick.reefer_fault_codes
        if tick.door_tamper_alarm:
            anomalies[Domain.SECURITY_TAMPER] = "DOOR_TAMPER_ALARM", []
        for code in tick.body_fault_codes:
            domain = policy.body_fault_domains.get(code, Domain.SECURITY_TAMPER)
            signal, existing_codes = anomalies.get(domain, ("CARGO_BODY_ALARM", []))
            anomalies[domain] = signal, [*existing_codes, code]
        return anomalies

    async def temperature_series(self, profile, policy, stamp):
        return await asyncio.wait_for(
            self.temperatures.recent(
                profile.vehicle_id, profile.profile_id,
                stamp - timedelta(minutes=policy.thermal_window_minutes), stamp,
            ),
            policy.dependency_timeout_seconds,
        )

    @staticmethod
    def reading(state, name, now, policy):
        sample = state.readings.get(name)
        if sample and age_seconds(now, sample[0]) <= policy.telemetry_max_age_seconds:
            return sample[1]
        return None

    @staticmethod
    def fresh_gps(state, now, policy):
        return state.gps is not None and age_seconds(now, state.gps[0]) <= policy.telemetry_max_age_seconds

    async def correlate(
        self, domain, anomaly, existing, profile, resolved, policy, state, now, report, *, source_id=None,
        loop_signal=None,
    ):
        evidence = {
            name: self.reading(state, name, now, policy)
            for name in ("battery_soc_pct", "estimated_range_km", "cargo_temp_c",
                         "ignition_on", "roadside_hazard", "remaining_transit_minutes", "reefer_fault_codes")
        }
        fresh_gps = self.fresh_gps(state, now, policy)
        gps = state.gps[1] if state.gps else None
        previous_evidence = existing.latest_payload.get("evidence", {}) if existing else {}
        signals = {
            reason: data for reason, data in previous_evidence.get("loop_b_signals", {}).items()
            if data["profile_id"] == profile.profile_id and datetime.fromisoformat(data["expires_at"]) > now
        }
        if loop_signal and loop_signal.active:
            signals[loop_signal.reason] = loop_signal.model_dump(mode="json")
        elif loop_signal and signals.get(loop_signal.reason, {}).get("route_id") == loop_signal.route_id:
            signals.pop(loop_signal.reason, None)
        if signals:
            evidence["loop_b_signals"] = signals
        if gps is None and loop_signal:
            gps = loop_signal.location
        has_cached_position = gps is not None or (existing is not None and existing.latitude is not None)
        evidence["gps_source"] = "recent" if fresh_gps else ("last_known" if has_cached_position else "missing")
        evidence["gps_observed_at"] = (
            state.gps[0].isoformat() if state.gps else previous_evidence.get("gps_observed_at")
        )
        evidence["diagnostics_available"] = any(
            self.reading(state, name, now, policy) is not None
            for name in ("engine_dtc_codes", "bms_fault_codes")
        )
        previous_facts = existing.latest_payload.get("driver_facts", {}) if existing else {}
        if report and (not previous_facts or report.timestamp >= datetime.fromisoformat(previous_facts["timestamp"])):
            facts = {
                "report_id": report.report_id, "timestamp": report.timestamp.isoformat(),
                "language": report.language, "raw_transcript": report.raw_transcript,
                "immobilized": report.immobilized, "roadside_hazard": report.roadside_hazard,
            }
        else:
            facts = previous_facts
        if gps and fresh_gps and "speed_kmh" in gps.model_fields_set:
            evidence["speed_kmh"] = gps.speed_kmh
        speed = evidence.get("speed_kmh")
        latest_motion = state.moving_at
        immobilized = facts.get("immobilized")
        if facts and latest_motion and latest_motion > datetime.fromisoformat(facts["timestamp"]):
            immobilized = None
        if immobilized is None and speed is not None:
            immobilized = speed <= policy.stationary_kmh and domain == Domain.MECHANICAL_BREAKDOWN
        evidence["immobilized"] = immobilized
        if evidence["roadside_hazard"] is None:
            evidence["roadside_hazard"] = facts.get("roadside_hazard")
        evidence["missing_required_telemetry"] = [
            name for name in resolved.required_telemetry
            if (not fresh_gps if name == "gps" else evidence.get(name) is None)
        ]
        summary, codes = anomaly or (existing.summary, [])
        evidence["signal"] = summary
        temperature = state.readings.get("cargo_temp_c")
        evidence["temperature_observed_at"] = temperature[0].isoformat() if temperature else None
        updated, opened = await asyncio.to_thread(
            self.incidents.open_or_correlate_incident,
            vehicle_id=profile.vehicle_id, incident_domain=domain, summary=summary,
            latitude=gps.latitude if gps else (existing.latitude if existing else None),
            longitude=gps.longitude if gps else (existing.longitude if existing else None),
            timestamp=now,
            driver_report=report.translated_text if report else None, fault_codes=codes,
            payload_patch={"evidence": evidence, "driver_facts": facts, "profile_id": profile.profile_id},
        )
        log.info("incident_opened" if opened else "incident_updated", extra={
            "vehicle_id": profile.vehicle_id, "incident_id": updated.incident_id, "domain": domain.value,
        })
        event_type = IncidentOpened if opened else IncidentUpdated
        event_id = uuid5(NAMESPACE_URL, json.dumps([
            updated.incident_id, source_id or f"refresh:{now.isoformat()}",
        ]))
        await self.bus.publish(event_type(
            event_id=str(event_id), vehicle_id=updated.vehicle_id, incident_id=updated.incident_id,
            emitted_at=now, incident=updated,
            payload={"profile": profile.model_dump(mode="json")},
        ), raise_on_error=True)
