"""Repeatable mixed-fleet workload against an isolated HaulOwl HTTP deployment."""

import argparse
import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from time import perf_counter

import httpx

from haulowl.phase3.models import TripRoute
from haulowl.schemas.events import GeoLocation
from haulowl.simulators.telemetry_simulator import TelemetrySimulator

ORIGIN = GeoLocation(latitude=10.3673, longitude=77.9803)
END = GeoLocation(latitude=9.86, longitude=77.9803)


def fleet(now, copies=1):
    modes = [
        ("dry", TelemetrySimulator.diesel_dry_van_dindigul(now)),
        ("bev", TelemetrySimulator.bev_range_drop(now)),
        ("reefer", TelemetrySimulator.reefer_cooling_loss_with_tamper(now)),
    ]
    for index in range(copies):
        for kind, scenario in modes:
            vehicle = f"phase5-{kind}-{index}"
            profile = scenario.profile.model_copy(update={"vehicle_id": vehicle, "profile_id": f"trip-{vehicle}"})
            ticks = []
            for number, tick in enumerate(scenario.ticks):
                update = {"vehicle_id": vehicle, "timestamp": now - timedelta(seconds=20 * (len(scenario.ticks)-number))}
                if kind == "dry" and number == 1:
                    update["remaining_transit_minutes"] = 220
                    update["door_tamper_alarm"] = True
                ticks.append(tick.model_copy(update=update))
            yield kind, profile, ticks


def summary(samples):
    ordered = sorted(samples)
    if not ordered:
        return None
    return {
        "count": len(ordered), "p50_ms": round(1000 * ordered[(len(ordered)-1)//2], 2),
        "max_ms": round(1000 * ordered[-1], 2),
    }


async def run_fleet(http, now, *, copies=1, fleet_token="", dispatcher_token="", driver_token="", observer=None):
    """Send ordered telemetry per vehicle and concurrent trips across the fleet."""
    headers = {"Authorization": f"Bearer {fleet_token}"} if fleet_token else {}
    dispatcher = {"Authorization": f"Bearer {dispatcher_token}"}
    driver = {"Authorization": f"Bearer {driver_token}"}
    scenario = list(fleet(now, copies))
    latency = []

    async def drive(profile, ticks):
        result = await http.put(f"/profiles/{profile.vehicle_id}", headers=headers, json=profile.model_dump(mode="json"))
        result.raise_for_status()
        if driver_token:
            trip = TripRoute(route_id="dindigul-madurai", polyline=[ORIGIN, END], full_range_km=320,
                             tank_capacity_liters=100, battery_capacity_kwh=180)
            result = await http.put(f"/driver/{profile.vehicle_id}/route", headers=driver, json=trip.model_dump(mode="json"))
            result.raise_for_status()
        for tick in ticks:
            start = perf_counter()
            result = await http.post("/telemetry", headers=headers, json=tick.model_dump(mode="json", exclude_unset=True))
            result.raise_for_status()
            if result.json()["disposition"] != "processed":
                raise AssertionError(f"Tick did not process for {profile.vehicle_id}")
            latency.append(perf_counter() - start)

    await asyncio.gather(*(drive(profile, ticks) for _, profile, ticks in scenario))
    result = await http.get("/dispatcher/risks", headers=dispatcher)
    result.raise_for_status()
    selected = {profile.vehicle_id: set() for _, profile, _ in scenario}
    for risk in result.json():
        if risk["vehicle_id"] in selected:
            selected[risk["vehicle_id"]].add(risk["incident_domain"])
    expected = {
        "dry": {"MECHANICAL_BREAKDOWN", "SECURITY_TAMPER"}, "bev": {"ENERGY_RANGE_RISK"},
        "reefer": {"CARGO_THERMAL_FAULT", "SECURITY_TAMPER"},
    }
    for kind, profile, _ in scenario:
        if not expected[kind] <= selected[profile.vehicle_id]:
            raise AssertionError(f"Expected fleet risks missing for {profile.vehicle_id}: {selected[profile.vehicle_id]}")
    copilot = None
    if driver_token:
        vehicle = next(profile.vehicle_id for kind, profile, _ in scenario if kind == "dry")
        start = perf_counter()
        result = await http.post(f"/driver/{vehicle}/stops/text", headers=driver,
                                 json={"text": "டீசல் மற்றும் சைவ சாப்பாடு வேண்டும்", "language": "ta"})
        result.raise_for_status()
        copilot = summary([perf_counter() - start])
        nav = await http.get(f"/driver/{vehicle}/navigation", headers=driver)
        nav.raise_for_status()
        if nav.json()["alerts"]:
            if observer:
                observer.alert_quality.add(len(nav.json()["alerts"]), {"outcome": "unexpected", "scenario": "on_route"})
            raise AssertionError("Unexpected navigation alert for the on-route fixture")
        if observer:
            observer.alert_quality.add(1, {"outcome": "expected", "scenario": "on_route"})
    return {"vehicles": len(scenario), "incident_domains": {vehicle: sorted(domains) for vehicle, domains in selected.items()},
            "telemetry_response": summary(latency), "tamil_stop_text_response": copilot}


async def run(args):
    from .journal import Journal
    from .observability import TelemetryObserver

    journal = Journal(":memory:")
    observer = TelemetryObserver(journal, os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"))
    try:
        async with httpx.AsyncClient(base_url=args.url, timeout=30) as http:
            report = await run_fleet(
                http, datetime.now(timezone.utc), copies=args.copies,
                fleet_token=os.getenv("HAULOWL_FLEET_INGEST_TOKEN", ""),
                driver_token=os.getenv("HAULOWL_SCENARIO_DRIVER_TOKEN", ""),
                dispatcher_token=os.environ["HAULOWL_DISPATCHER_TOKEN"], observer=observer,
            )
    finally:
        await asyncio.to_thread(observer.close)
        journal.close()
    print(json.dumps(report, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--copies", type=int, choices=range(1, 11), default=1)
    asyncio.run(run(parser.parse_args()))


if __name__ == "__main__":
    main()
