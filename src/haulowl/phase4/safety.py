"""Spatial and temporal matching of trusted incident feeds to route and stops."""

import asyncio
import json
from datetime import timedelta, timezone

from haulowl.infra.observed import observed

from haulowl.phase3.corridor import RouteProjection, longitude_delta
from haulowl.policy.profile_policy import ProfilePolicy
from haulowl.schemas.profile import CargoCategory

from .models import SafetyBatch, SafetyHazard
from .routing import active_polyline, separation


def in_polygon(point, ring):
    x, y = point.longitude, point.latitude
    inside = False
    for start, end in zip(ring, ring[1:] + ring[:1]):
        ay, by = start.latitude, end.latitude
        if (ay > y) != (by > y):
            ax = longitude_delta(start.longitude, x)
            bx = longitude_delta(end.longitude, x)
            if ax + (y - ay) * (bx - ax) / (by - ay) > 0:
                inside = not inside
    return inside


def intersection_fraction(a, b, c, d):
    bx, by = longitude_delta(b.longitude, a.longitude), b.latitude - a.latitude
    cx, cy = longitude_delta(c.longitude, a.longitude), c.latitude - a.latitude
    dx, dy = longitude_delta(d.longitude, c.longitude), d.latitude - c.latitude
    det = bx * dy - by * dx
    if not det:
        return None
    t, u = (cx * dy - cy * dx) / det, (cx * by - cy * bx) / det
    return t if 0 <= t <= 1 and 0 <= u <= 1 else None


def distance_to_hazard(point, hazard):
    if hazard.point:
        return separation(point, hazard.point)
    ring = hazard.polygon
    if in_polygon(point, ring):
        return 0
    return RouteProjection([*ring, ring[0]]).project(point)[0]


def encounter(hazard, geometry, radius):
    """First route encounter within the buffer, in km from the start of the supplied line."""
    if hazard.point:
        offset, along = geometry.project(hazard.point)
        return along if offset <= radius else None
    ring = hazard.polygon
    distances = []
    for vertex in ring:
        offset, along = geometry.project(vertex)
        if offset <= radius:
            distances.append(along)
    closed_ring = zip(ring, ring[1:] + ring[:1])
    edges = list(closed_ring)
    boundary = RouteProjection([*ring, ring[0]])
    for start, end, along, length in geometry.segments:
        if in_polygon(start, ring) or boundary.project(start)[0] <= radius:
            distances.append(along)
        if in_polygon(end, ring) or boundary.project(end)[0] <= radius:
            distances.append(along + length)
        for c, d in edges:
            fraction = intersection_fraction(start, end, c, d)
            if fraction is not None:
                distances.append(along + length * fraction)
    return min(distances) if distances else None


class MemorySafetyFeed:
    def __init__(self, hazards=()):
        self.hazards = {hazard.hazard_id: hazard for hazard in hazards}

    async def ingest(self, hazards):
        for hazard in hazards:
            previous = self.hazards.get(hazard.hazard_id)
            if previous is None or hazard.observed_at >= previous.observed_at:
                self.hazards[hazard.hazard_id] = hazard

    async def query(self, now, corridor, stops, radius):
        return [hazard for hazard in self.hazards.values() if hazard.observed_at <= now < hazard.expires_at]


def geojson(hazard):
    def coords(point):
        return [point.longitude, point.latitude]

    if hazard.point:
        return {"type": "Point", "coordinates": coords(hazard.point)}
    ring = [coords(point) for point in hazard.polygon]
    return {"type": "Polygon", "coordinates": [ring if ring[0] == ring[-1] else [*ring, ring[0]]]}


class PostGISSafetyFeed:
    def __init__(self, dsn):
        self.dsn = dsn

    async def ingest(self, hazards):
        await asyncio.to_thread(self.write, hazards)

    def write(self, hazards):
        from psycopg import connect
        from psycopg.types.json import Jsonb

        with connect(self.dsn, client_encoding="UTF8") as connection:
            for hazard in hazards:
                connection.execute("""
                    INSERT INTO driver_safety_hazards(hazard_id, observed_at, expires_at, location, specs)
                    VALUES (%s, %s, %s, ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326)::geography, %s)
                    ON CONFLICT (hazard_id) DO UPDATE SET observed_at=EXCLUDED.observed_at,
                    expires_at=EXCLUDED.expires_at, location=EXCLUDED.location, specs=EXCLUDED.specs
                    WHERE EXCLUDED.observed_at >= driver_safety_hazards.observed_at
                    """, (hazard.hazard_id, hazard.observed_at, hazard.expires_at, json.dumps(geojson(hazard)),
                          Jsonb(hazard.model_dump(mode="json"))))

    async def query(self, now, corridor, stops, radius):
        return await asyncio.to_thread(self.read, now, corridor, stops, radius)

    def read(self, now, corridor, stops, radius):
        from psycopg import connect

        line = ", ".join(f"{point.longitude} {point.latitude}" for point in corridor)
        geometries = [f"SRID=4326;POINT({stop.location.longitude} {stop.location.latitude})" for stop in stops]
        if len({(point.latitude, point.longitude) for point in corridor}) >= 2:
            geometries.insert(0, f"SRID=4326;LINESTRING({line})")
        with connect(self.dsn, client_encoding="UTF8") as connection:
            rows = connection.execute("""
                SELECT DISTINCT h.hazard_id, h.specs
                FROM unnest(%s::text[]) AS q(wkt)
                JOIN driver_safety_hazards h ON ST_DWithin(h.location, ST_GeogFromText(q.wkt), %s)
                WHERE h.observed_at <= %s AND h.expires_at > %s ORDER BY h.hazard_id
                """, (geometries, radius * 1000, now, now)).fetchall()
        return [SafetyHazard.model_validate(data) for _, data in rows]


class HTTPSafetyFeed:
    """Pull a normalized safety batch from a trusted server configured by the operator."""

    def __init__(self, url, token, timeout):
        import httpx

        self.client = httpx.AsyncClient(timeout=timeout)
        self.url = url
        self.headers = {"Authorization": f"Bearer {token}"} if token else {}

    @observed("traffic.fetch")
    async def fetch(self):
        response = await self.client.get(self.url, headers=self.headers)
        response.raise_for_status()
        return SafetyBatch.model_validate_json(response.content).hazards

    async def close(self):
        await self.client.aclose()


class RouteSafetyAgent:
    def __init__(self, feed, policy):
        self.feed, self.policy = feed, policy

    def stop_risks(self, stop, hazards, arrival, profile):
        stay = stop.stay_minutes or 30
        local = (arrival.astimezone(timezone.utc) + timedelta(minutes=self.policy.local_utc_offset_minutes)).hour
        overnight = stay >= 240 or (stay >= 60 and (local >= 21 or local < 5))
        sensitive = ProfilePolicy.resolve(profile).theft_sensitivity_high or profile.cargo.category in {
            CargoCategory.HAZMAT, CargoCategory.PHARMA,
        }
        risks = []
        for hazard in hazards:
            if not hazard.active(arrival, arrival, self.policy):
                continue
            radius = self.policy.stop_buffer_km if hazard.kind == "theft" else self.policy.hazard_buffer_km
            if distance_to_hazard(stop.location, hazard) > radius:
                continue
            score = hazard.severity
            if hazard.kind == "theft":
                score += 2 * overnight + 2 * sensitive
            elif hazard.kind == "closure":
                score = max(5, score)
            risks.append((score, hazard))
        return sorted(risks, key=lambda entry: (-entry[0], entry[1].hazard_id))

    @observed("agent9.scan")
    async def scan(self, state, profile, now, position, speed):
        geometry = RouteProjection(active_polyline(state))
        progress = geometry.project(position)[1]
        end = min(geometry.length_km, progress + self.policy.lookahead_km)
        line = geometry.slice(progress, end)
        forward = RouteProjection(line)
        stops = [stop for stop in state.waypoints if stop.action in ("food", "rest", "food_rest")
                 and geometry.project(stop.location)[1] >= progress]
        hazards = await self.feed.query(now, line, stops, max(self.policy.stop_buffer_km, self.policy.hazard_buffer_km))
        hazards = [item for item in hazards if item.active(now, now, self.policy)]
        warnings = []
        if forward.segments:
            for hazard in hazards:
                if hazard.kind in ("theft",):
                    continue
                if hazard.point and geometry.project(hazard.point)[1] < progress - 0.05:
                    continue
                along = encounter(hazard, forward, self.policy.hazard_buffer_km)
                if along is not None and hazard.active(now, now + timedelta(hours=along / speed), self.policy):
                    warnings.append((hazard.severity, hazard))
        compromised = []
        for stop in stops:
            offset, along = geometry.project(stop.location)
            arrival = max(stop.eta, now + timedelta(hours=(along - progress + offset) / speed))
            risks = self.stop_risks(stop, hazards, arrival, profile)
            warnings.extend(risks)
            if risks and risks[0][0] >= 5:
                compromised.append((stop, risks[0][1]))
        highest = {}
        for score, hazard in warnings:
            if hazard.hazard_id not in highest or score > highest[hazard.hazard_id][0]:
                highest[hazard.hazard_id] = (score, hazard)
        return sorted(highest.values(), key=lambda item: (-item[0], item[1].hazard_id)), compromised
