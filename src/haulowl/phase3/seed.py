"""Illustrative corridor inventory and an administrative POI/OCPI snapshot importer."""

import argparse
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx

from haulowl.phase2.models import RouteLimits
from haulowl.schemas.events import GeoLocation

from .corridor import PostGISCorridor, poi_adapter
from .models import ChargePort, Dining, EnergyStation, Hours, Review, TruckParking


def corridor_pois(now):
    limits = RouteLimits(max_height_m=4.8, max_width_m=3.5, max_length_m=25, max_gvw_kg=55_000)
    hours = Hours(always_open=True)

    def point(latitude):
        return GeoLocation(latitude=latitude, longitude=77.9803)

    return [
        EnergyStation(poi_id="bunk-1", name="Bunk 1", location=point(10.2054), hours=hours,
                      access=limits, diesel_lpm=60),
        EnergyStation(poi_id="bunk-2", name="Bunk 2", location=point(9.9626), hours=hours,
                      access=limits, diesel_lpm=65),
        EnergyStation(poi_id="charger-1", name="Corridor CCS2", location=point(10.199), hours=hours,
                      access=limits, ports=[ChargePort(connector="CCS2", power_kw=180)]),
        TruckParking(poi_id="lot-1", name="Bunk 1 parking", location=point(10.2053), hours=hours,
                     access=limits, verified=False, spaces=10),
        TruckParking(poi_id="lot-2", name="Bunk 2 parking", location=point(9.9625), hours=hours,
                     access=limits, verified=True, spaces=20, lit=True, staffed=True),
        Dining(poi_id="hotel-1", name="Bunk 1 hotel", location=point(10.2053), hours=hours,
               diets={"vegetarian", "nonvegetarian"}, parking_ids={"lot-1"}, reviews=[
                   Review(review_id="review-1", created_at=now - timedelta(days=1), text="Dirty kitchen"),
                   Review(review_id="review-2", created_at=now - timedelta(days=3), text="Unclean dining area"),
               ]),
        Dining(poi_id="hotel-2", name="Bunk 2 hotel", location=point(9.9625), hours=hours,
               diets={"vegetarian", "nonvegetarian"}, parking_ids={"lot-2"}),
    ]


def load_ocpi(payload, truck_sites, valid_until):
    """Map a full Locations response page using separately verified site access and hours."""
    if payload["status_code"] != 1000:
        raise ValueError("OCPI provider returned an unsuccessful status")
    stations = []
    standard = {"IEC_62196_T2_COMBO": "CCS2", "MCS": "MCS"}
    for location in payload["data"]:
        key = f"{location['country_code']}:{location['party_id']}:{location['id']}".upper()
        if key not in truck_sites:
            continue
        site = truck_sites[key]
        site_hours = Hours.model_validate(site["hours"])
        network = location.get("opening_times")
        network_hours = None
        if network:
            network_hours = Hours(
                always_open=network["twentyfourseven"], utc_offset_minutes=site_hours.utc_offset_minutes,
                weekly=[{"weekday": period["weekday"] - 1, "start": period["period_begin"],
                         "end": period["period_end"]} for period in network.get("regular_hours", [])],
                open_intervals=[
                    (period["period_begin"], period["period_end"]) for period in network.get("exceptional_openings", [])
                ],
                closed_intervals=[
                    (period["period_begin"], period["period_end"]) for period in network.get("exceptional_closings", [])
                ],
            )
        ports = []
        for evse in location.get("evses", []):
            for connector in evse.get("connectors", []):
                kind = standard.get(connector["standard"])
                if kind is None or connector["power_type"] != "DC":
                    continue
                watts = connector.get("max_electric_power")
                if watts is None:
                    watts = connector["max_voltage"] * connector["max_amperage"]
                if watts > 0:
                    ports.append(ChargePort(
                        connector=kind, power_kw=watts / 1000, available=evse["status"] == "AVAILABLE",
                    ))
        stations.append(EnergyStation(
            poi_id=f"ocpi:{key}", name=location.get("name") or key, location=location["coordinates"],
            access=site["access"], hours=site_hours, network_hours=network_hours, available=location["publish"],
            ports=ports, valid_until=valid_until,
        ))
    return stations


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def fetch_ocpi(client, url, token):
    """Fetch the configured Locations endpoint and its same-origin pagination links."""
    origin = httpx.URL(url)
    if origin.scheme != "https" or not origin.host or origin.userinfo:
        raise ValueError("OCPI feed must be an HTTPS URL without embedded credentials")
    seen = set()
    locations = []
    page = origin
    while page is not None:
        if (page.scheme, page.host, page.port) != (origin.scheme, origin.host, origin.port) or page.userinfo:
            raise ValueError("OCPI pagination must stay on the configured HTTPS origin")
        if page in seen or len(seen) >= 1000:
            raise ValueError("Invalid or excessive OCPI pagination")
        seen.add(page)
        response = client.get(page, headers={"Authorization": f"Token {token}"})
        response.raise_for_status()
        payload = response.json()
        if payload["status_code"] != 1000 or not isinstance(payload["data"], list):
            raise ValueError("OCPI provider returned an unsuccessful Locations response")
        locations.extend(payload["data"])
        next_link = response.links.get("next")
        page = page.join(next_link["url"]) if next_link else None
    return {"status_code": 1000, "data": locations}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--inventory", help="JSON array of normalized energy, dining and parking POIs")
    inputs.add_argument("--ocpi", help="OCPI Locations JSON response")
    inputs.add_argument("--ocpi-url", help="HTTPS OCPI Locations endpoint")
    parser.add_argument("--truck-sites", help="JSON map of OCPI COUNTRY:PARTY:ID to verified access and hours")
    parser.add_argument("--valid-minutes", type=int, default=30)
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    if args.ocpi or args.ocpi_url:
        if not args.truck_sites or not 0 < args.valid_minutes <= 1440:
            parser.error("OCPI imports require --truck-sites and a freshness window of 1–1440 minutes")
        if args.ocpi_url:
            with httpx.Client(timeout=10) as client:
                payload = fetch_ocpi(client, args.ocpi_url, os.environ["HAULOWL_OCPI_TOKEN"])
        else:
            payload = read_json(args.ocpi)
        pois = load_ocpi(payload, read_json(args.truck_sites), now + timedelta(minutes=args.valid_minutes))
    elif args.inventory:
        pois = [poi_adapter.validate_python(item) for item in read_json(args.inventory)]
    else:
        pois = corridor_pois(now)
    PostGISCorridor(os.environ["HAULOWL_POSTGRES_DSN"]).load(
        pois, replace=bool(args.inventory or args.ocpi or args.ocpi_url),
    )


if __name__ == "__main__":
    main()
