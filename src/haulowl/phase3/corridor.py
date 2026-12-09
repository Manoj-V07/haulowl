"""PostGIS corridor inventory and a replaceable along-route routing fixture."""

import asyncio
import math
from typing import Protocol

from pydantic import TypeAdapter

from haulowl.phase2.discovery import distance_km
from haulowl.schemas.events import GeoLocation
from haulowl.schemas.profile import VehicleShipmentProfile

from .models import POI, RoutePosition, TripRoute

poi_adapter = TypeAdapter(POI)


class CorridorInventory(Protocol):
    async def along(self, route: TripRoute, radius_km: float) -> list[POI]: ...


class TruckRouting(Protocol):
    async def positions(
        self, route: TripRoute, profile: VehicleShipmentProfile, points: dict[str, GeoLocation],
    ) -> dict[str, RoutePosition]:
        """Provide directed route positions and truck-legal spur costs; omit inaccessible points."""
        ...


def longitude_delta(lon, reference):
    return (lon - reference + 180) % 360 - 180


class RouteProjection:
    def __init__(self, polyline):
        self.segments = []
        along_km = 0.0
        for start, end in zip(polyline, polyline[1:]):
            length = distance_km(start.latitude, start.longitude, end.latitude, end.longitude)
            if length > 0:
                self.segments.append((start, end, along_km, length))
                along_km += length
        self.length_km = along_km

    def project(self, point):
        return self.locate(point)[:2]

    def locate(self, point):
        best = (math.inf, 0.0, 0)
        for index, (start, end, along, length) in enumerate(self.segments):
            cos_lat = math.cos(math.radians((start.latitude + end.latitude) / 2))
            dx = longitude_delta(end.longitude, start.longitude)
            dy = end.latitude - start.latitude
            x = longitude_delta(point.longitude, start.longitude)
            y = point.latitude - start.latitude
            weight = cos_lat ** 2
            fraction = max(0.0, min(1.0, (x * dx * weight + y * dy) / (dx * dx * weight + dy * dy)))
            offset = distance_km(
                point.latitude, point.longitude, start.latitude + fraction * dy, start.longitude + fraction * dx,
            )
            best = min(best, (offset, along + fraction * length, index))
        return best

    def point_at(self, along_km):
        if not self.segments:
            raise ValueError("A position requires nondegenerate route geometry")
        for start, end, along, length in self.segments:
            if along <= along_km <= along + length:
                fraction = (along_km - along) / length
                longitude = start.longitude + fraction * longitude_delta(end.longitude, start.longitude)
                return GeoLocation(latitude=start.latitude + fraction * (end.latitude - start.latitude),
                                   longitude=(longitude + 180) % 360 - 180)
        return self.segments[0][0] if along_km < 0 else self.segments[-1][1]

    def slice(self, start, end):
        inside = [point for point, _, along, _ in self.segments if start < along < end]
        return [self.point_at(start), *inside, self.point_at(end)]


class FixtureTruckRouting:
    """Estimate spur distance from a polyline for the seeded corridor."""

    async def positions(self, route, profile, points):
        return await asyncio.to_thread(self.project_points, route, points)

    @staticmethod
    def project_points(route, points):
        projection = RouteProjection(route.polyline)
        result = {}
        for key, point in points.items():
            spur, along = projection.project(point)
            road_spur = 1.25 * spur
            result[key] = RoutePosition(
                along_km=along, inbound_km=road_spur, outbound_km=road_spur,
                along_minutes=along * 60 / 50, inbound_minutes=road_spur * 60 / 25,
                outbound_minutes=road_spur * 60 / 25,
            )
        return result


class MemoryCorridor:
    def __init__(self, pois):
        self.pois = {poi.poi_id: poi for poi in pois}
        if len(self.pois) != len(pois):
            raise ValueError("POI IDs must be unique")

    async def along(self, route, radius_km):
        return await asyncio.to_thread(self.query, route, radius_km, list(self.pois.values()))

    @staticmethod
    def query(route, radius_km, pois):
        projection = RouteProjection(route.polyline)
        return [poi for poi in pois if projection.project(poi.location)[0] <= radius_km]


class PostGISCorridor:
    def __init__(self, dsn):
        self.dsn = dsn

    async def along(self, route, radius_km):
        return await asyncio.to_thread(self.query, route, radius_km)

    def query(self, route, radius_km):
        from psycopg import connect

        coordinates = ", ".join(f"{point.longitude} {point.latitude}" for point in route.polyline)
        with connect(self.dsn, client_encoding="UTF8") as conn:
            rows = conn.execute(
                """SELECT specs FROM driver_corridor_pois
                   WHERE ST_DWithin(location, ST_GeogFromText(%s), %s)
                   ORDER BY poi_id""",
                (f"SRID=4326;LINESTRING({coordinates})", radius_km * 1000),
            ).fetchall()
        return [poi_adapter.validate_python(row[0]) for row in rows]

    def load(self, pois, *, replace=False):
        from psycopg import connect
        from psycopg.types.json import Jsonb

        with connect(self.dsn, client_encoding="UTF8") as conn:
            for poi in pois:
                conflict = ("DO UPDATE SET location = EXCLUDED.location, specs = EXCLUDED.specs"
                            if replace else "DO NOTHING")
                conn.execute(
                    """INSERT INTO driver_corridor_pois(poi_id, location, specs)
                       VALUES (%s, ST_SetSRID(ST_MakePoint(%s, %s), 4326)::geography, %s)
                       ON CONFLICT (poi_id) """ + conflict,
                    (poi.poi_id, poi.location.longitude, poi.location.latitude, Jsonb(poi.model_dump(mode="json"))),
                )
