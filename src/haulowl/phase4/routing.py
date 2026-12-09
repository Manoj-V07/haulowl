"""Valhalla integration and an offline adapter using explicitly vetted return paths."""

import math

import httpx
from pydantic import Field

from haulowl.infra.observed import observed

from haulowl.phase2.discovery import distance_km
from haulowl.phase2.models import RouteLimits
from haulowl.phase3.corridor import RouteProjection, longitude_delta
from haulowl.phase3.models import StopModel
from haulowl.phase3.planning import truck_fits
from haulowl.schemas.events import GeoLocation
from haulowl.schemas.profile import CargoCategory

from .models import RoutePath


def separation(a, b):
    return distance_km(a.latitude, a.longitude, b.latitude, b.longitude)


def bearing(a, b):
    delta = math.radians(longitude_delta(b.longitude, a.longitude))
    phi, psi = math.radians(a.latitude), math.radians(b.latitude)
    return math.degrees(math.atan2(math.sin(delta) * math.cos(psi),
                                  math.cos(phi) * math.sin(psi) - math.sin(phi) * math.cos(psi) * math.cos(delta))) % 360


def divergence(left, right):
    return abs((left - right + 180) % 360 - 180)


def active_polyline(state):
    if state.approved_path is None:
        return state.route.polyline
    path = state.approved_path.polyline
    route = RouteProjection(state.route.polyline)
    offset, rejoin = route.project(path[-1])
    if offset <= 0.15 and rejoin < route.length_km - 0.01:
        return [*path, *route.slice(rejoin, route.length_km)[1:]]
    return path


def decode_shape(encoded):
    points = []
    lat = lon = value = shift = 0
    latitude_next = True
    for char in encoded:
        digit = ord(char) - 63
        if not 0 <= digit <= 63 or shift > 30:
            raise ValueError("Invalid Valhalla polyline")
        value |= (digit & 31) << shift
        if digit & 32:
            shift += 5
            continue
        delta = ~(value >> 1) if value & 1 else value >> 1
        if latitude_next:
            lat += delta
        else:
            lon += delta
            points.append(GeoLocation(latitude=lat / 1e6, longitude=lon / 1e6))
        latitude_next = not latitude_next
        value = shift = 0
    if not latitude_next or shift:
        raise ValueError("Truncated Valhalla polyline")
    return points


def truck_costing(profile):
    dimensions = profile.dimensions_weight
    return {
        "costing": "truck",
        "costing_options": {"truck": {
            "height": dimensions.height_m, "width": dimensions.width_m, "length": dimensions.length_m,
            "weight": dimensions.loaded_gvw_kg / 1000, "axle_count": dimensions.axle_count,
            "hazmat": bool(profile.cargo.hazmat_class or profile.cargo.category == CargoCategory.HAZMAT),
            "ignore_restrictions": False,
        }},
    }


class ValhallaNavigation:
    def __init__(self, url, *, token=None, timeout=5, transport=None):
        self.url, self.token, self.timeout, self.transport = url.rstrip("/"), token, timeout, transport

    @observed("valhalla.request")
    async def call(self, action, payload):
        headers = {"Authorization": f"Bearer {self.token}"} if self.token else {}
        async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
            response = await client.post(f"{self.url}/{action}", json=payload, headers=headers)
            response.raise_for_status()
            return response.json()

    async def matched(self, fixes, profile):
        if len(fixes) < 2:
            return None
        payload = {
            **truck_costing(profile), "shape_match": "map_snap",
            "shape": [{"lat": fix.location.latitude, "lon": fix.location.longitude, "time": int(fix.at.timestamp())}
                      for fix in fixes],
        }
        points = (await self.call("trace_attributes", payload)).get("matched_points", [])
        if len(points) != len(fixes) or points[-1].get("type") != "matched":
            return None
        point = points[-1]
        snap = GeoLocation(latitude=point["lat"], longitude=point["lon"])
        return snap if separation(snap, fixes[-1].location) <= 0.15 else None

    async def through(self, profile, points, language):
        result = await self.call("route", {
            **truck_costing(profile), "units": "kilometers", "language": "en-US",
            "locations": [{"lat": p.latitude, "lon": p.longitude} for p in points],
        })
        trip = result["trip"]
        if trip["status"] != 0:
            raise ValueError("Valhalla did not return a valid truck route")
        polyline, instructions = [], []
        for leg in trip["legs"]:
            shape = decode_shape(leg["shape"])
            polyline.extend(shape[1:] if polyline and shape and polyline[-1] == shape[0] else shape)
            instructions.extend(item["instruction"] for item in leg.get("maneuvers", []))
        geometry = RouteProjection(polyline)
        if (not geometry.segments or separation(polyline[-1], points[-1]) > 0.15
                or separation(polyline[0], points[0]) > 0.15
                or any(geometry.project(point)[0] > 0.15 for point in points[1:-1])):
            raise ValueError("Valhalla route does not serve the requested waypoints")
        return RoutePath(polyline=polyline, distance_km=trip["summary"]["length"],
                         minutes=trip["summary"]["time"] / 60, instructions=instructions)

    async def return_path(self, profile, point, route, progress, language):
        geometry = RouteProjection(route.polyline)
        target = geometry.point_at(min(progress + 1, geometry.length_km))
        return await self.through(profile, [point, target], language)


class VettedReturnPath(StopModel):
    path: RoutePath
    access: RouteLimits
    max_axles: int = Field(ge=2, le=10)
    hazmat_allowed: bool


class FixtureNavigation:
    def __init__(self, paths=()):
        self.paths = paths

    async def matched(self, fixes, profile):
        return fixes[-1].location

    async def through(self, profile, points, language):
        return None

    async def return_path(self, profile, point, route, progress, language):
        geometry = RouteProjection(route.polyline)
        hazmat = truck_costing(profile)["costing_options"]["truck"]["hazmat"]
        choices = []
        for option in self.paths:
            if (not truck_fits(option.access, profile) or profile.dimensions_weight.axle_count > option.max_axles
                    or (hazmat and not option.hazmat_allowed) or separation(point, option.path.polyline[0]) > 0.15):
                continue
            offset, along = geometry.project(option.path.polyline[-1])
            if offset <= 0.10 and along >= progress:
                choices.append(option.path)
        return min(choices, key=lambda path: (path.minutes, path.distance_km), default=None)
