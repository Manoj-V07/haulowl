"""Illustrative Dindigul–Madurai recovery registry. Providers and rates are synthetic."""

import os

from haulowl.schemas.incident import ResourceCategory as Category

from .models import Provider, RouteLimits

CORRIDOR_LIMITS = RouteLimits(max_height_m=5.5, max_width_m=3.5, max_length_m=24, max_gvw_kg=60000)
DRY = {"GENERAL_DRY", "INDUSTRIAL"}
COLD = {"FROZEN_FOOD", "CHILLED_FOOD", "PHARMA"}


def fixture(resource, category, lat, lon, cost, minutes, **details):
    return Provider(
        resource_id=resource, category=category, provider_name=f"Corridor fixture {resource}",
        latitude=lat, longitude=lon, eta_minutes=0, estimated_cost_inr=cost, duration_min=minutes,
        road_access=CORRIDOR_LIMITS,
        operating_dimensions=RouteLimits(max_height_m=3.2, max_width_m=2.5, max_length_m=10, max_gvw_kg=14000),
        **details,
    )


def corridor_providers():
    return [
        fixture("dindigul-diesel", Category.MECHANIC, 10.3668, 77.9750, 4800, 25,
                powertrains={"DIESEL", "CNG", "LNG", "HYBRID"}, operating_start_utc="01:30", operating_end_utc="16:30"),
        fixture("madurai-ev", Category.MECHANIC, 9.9630, 78.0630, 7600, 35, powertrains={"BEV"}),
        fixture("dindigul-flatbed", Category.TOW_TRUCK, 10.3595, 78.0025, 14000, 35,
                rated_gvw_kg=30000, max_vehicle_dimensions=CORRIDOR_LIMITS, max_towed_axles=5,
                supports_ev_flatbed=True, tow_deck_height_m=0.8),
        fixture("vadipatti-underlift", Category.TOW_TRUCK, 10.0850, 77.9660, 11500, 35,
                rated_gvw_kg=26000, max_vehicle_dimensions=CORRIDOR_LIMITS, max_towed_axles=4),
        fixture("dindigul-reefer", Category.REPLACEMENT_TRUCK, 10.3640, 77.9850, 18500, 14,
                available_capacity_kg=14000, body_types={"REEFER"}, cargo_categories=COLD,
                temperature_setpoint_c=-20),
        fixture("dindigul-dry-van", Category.REPLACEMENT_TRUCK, 10.3720, 77.9980, 12000, 18,
                available_capacity_kg=14000, body_types={"DRY_VAN"}, cargo_categories=DRY),
        fixture("ambathurai-cold-van", Category.TRANSFER_VEHICLE, 10.2700, 77.9340, 12500, 20,
                available_capacity_kg=12000, cargo_categories=COLD, temperature_setpoint_c=-20),
        fixture("dindigul-cold-store", Category.COLD_STORAGE, 10.3550, 77.9890, 5500, 12,
                available_capacity_kg=14000, cargo_categories=COLD, temperature_setpoint_c=-20),
        fixture("madurai-cross-dock", Category.CROSS_DOCK_WAREHOUSE, 9.9635, 78.1010, 4300, 15,
                available_capacity_kg=15000, cargo_categories=DRY),
        fixture("vadipatti-mobile-ccs", Category.MOBILE_EV_CHARGER, 10.0825, 77.9590, 11000, 30,
                charger_connectors={"CCS2"}),
        *_regional_corridor_providers(),
    ]


def _regional_corridor_providers():
    """Additional corridor recovery providers covering Chennai, Trichy, Salem, Coimbatore, Hosur, and Tirunelveli."""
    hubs = [
        ("chennai", 13.0827, 80.2707),
        ("vellore", 12.9165, 79.1325),
        ("trichy", 10.7905, 78.7047),
        ("salem", 11.6643, 78.1460),
        ("coimbatore", 11.0168, 76.9558),
        ("hosur", 12.7409, 77.8253),
        ("tirunelveli", 8.7139, 77.7567),
    ]
    tanker_cargo = DRY | {"HAZMAT"}
    providers = [
        fixture("dindigul-ev-mech", Category.MECHANIC, 10.3675, 77.9810, 6800, 25, powertrains={"BEV"}),
    ]
    for slug, lat, lon in hubs:
        providers.extend([
            fixture(f"{slug}-ev-flatbed", Category.TOW_TRUCK, lat + 0.012, lon - 0.014, 14500, 35,
                    rated_gvw_kg=35000, max_vehicle_dimensions=CORRIDOR_LIMITS, max_towed_axles=6,
                    supports_ev_flatbed=True, tow_deck_height_m=0.8),
            fixture(f"{slug}-mobile-ccs", Category.MOBILE_EV_CHARGER, lat - 0.010, lon + 0.012, 10800, 30,
                    charger_connectors={"CCS2"}),
            fixture(f"{slug}-ev-mech", Category.MECHANIC, lat + 0.008, lon + 0.010, 7400, 30,
                    powertrains={"BEV"}),
            fixture(f"{slug}-diesel-mech", Category.MECHANIC, lat - 0.009, lon - 0.011, 4900, 25,
                    powertrains={"DIESEL", "CNG", "LNG", "HYBRID"}),
            fixture(f"{slug}-tanker-rep", Category.REPLACEMENT_TRUCK, lat + 0.015, lon + 0.008, 16500, 20,
                    available_capacity_kg=18000, body_types={"TANKER", "FLATBED"}, cargo_categories=tanker_cargo),
            fixture(f"{slug}-dry-van-rep", Category.REPLACEMENT_TRUCK, lat - 0.014, lon + 0.006, 12500, 18,
                    available_capacity_kg=16000, body_types={"DRY_VAN"}, cargo_categories=DRY),
            fixture(f"{slug}-reefer-rep", Category.REPLACEMENT_TRUCK, lat + 0.005, lon - 0.018, 18500, 16,
                    available_capacity_kg=15000, body_types={"REEFER"}, cargo_categories=COLD,
                    temperature_setpoint_c=-20),
        ])
    return providers


def seed_postgis(dsn):
    from psycopg import connect
    from psycopg.types.json import Jsonb

    with connect(dsn, client_encoding="UTF8") as connection:
        for provider in corridor_providers():
            connection.execute(
                """INSERT INTO corridor_resources (resource_id, location, specs, available)
                   VALUES (%s, ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography, %s, %s)
                   ON CONFLICT (resource_id) DO NOTHING""",
                (provider.resource_id, provider.longitude, provider.latitude,
                 Jsonb(provider.model_dump(mode="json")), provider.available),
            )


if __name__ == "__main__":
    seed_postgis(os.environ["HAULOWL_POSTGRES_DSN"])
