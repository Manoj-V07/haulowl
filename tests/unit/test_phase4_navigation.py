"""Provider request contracts, geometry, and route evidence handling."""

import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from haulowl.phase3.corridor import RouteProjection
from haulowl.phase4.models import GPSFix, NavigationPolicy, SafetyHazard
from haulowl.phase4.routing import ValhallaNavigation
from haulowl.phase4.safety import distance_to_hazard, encounter
from haulowl.schemas.events import GeoLocation
from haulowl.schemas.profile import CargoCategory, CargoSpec
from haulowl.simulators.telemetry_simulator import TelemetrySimulator

NOW = datetime(2026, 12, 9, 9, tzinfo=timezone.utc)


def point(lat, lon=78):
    return GeoLocation(latitude=lat, longitude=lon)


def encode_shape(points):
    answer = []
    previous = [0, 0]
    for point in points:
        for i, coordinate in enumerate((point.latitude, point.longitude)):
            current = round(coordinate * 1_000_000)
            delta = current - previous[i]
            previous[i] = current
            number = ~(delta << 1) if delta < 0 else delta << 1
            while number >= 32:
                answer.append(chr((number & 31 | 32) + 63))
                number >>= 5
            answer.append(chr(number + 63))
    return "".join(answer)


async def test_valhalla_meili_and_truck_routing():
    profile = TelemetrySimulator.diesel_dry_van_dindigul(NOW).profile.model_copy(update={
        "cargo": CargoSpec(category=CargoCategory.HAZMAT, payload_weight_kg=9000, hazmat_class="3"),
    })
    start, end = point(10.3), point(10.29)

    def respond(req):
        assert req.headers["Authorization"] == "Bearer server"
        payload = json.loads(req.content)
        assert payload["costing"] == "truck"
        assert payload["costing_options"]["truck"] == {
            "height": 3.8, "width": 2.5, "length": 9.6, "weight": 18.5,
            "axle_count": 3, "hazmat": True, "ignore_restrictions": False,
        }
        if req.url.path == "/trace_attributes":
            assert payload["shape_match"] == "map_snap" and len(payload["shape"]) == 2
            return httpx.Response(200, json={"matched_points": [
                {"lat": start.latitude, "lon": start.longitude, "type": "matched"},
                {"lat": end.latitude, "lon": end.longitude, "type": "matched"},
            ]})
        assert req.url.path == "/route" and payload["locations"][-1]["lat"] == end.latitude
        return httpx.Response(200, json={"trip": {
            "status": 0, "summary": {"time": 180, "length": 1.2},
            "legs": [{"shape": encode_shape([start, end]), "maneuvers": [{"instruction": "Continue south"}]}],
        }})

    router = ValhallaNavigation("https://valhalla.test", token="server", transport=httpx.MockTransport(respond))
    fixes = [GPSFix(at=NOW, location=start), GPSFix(at=NOW + timedelta(seconds=5), location=end)]
    assert await router.matched(fixes, profile) == end
    path = await router.through(profile, [start, end], "ta")
    assert path.polyline == [start, end] and path.minutes == 3 and path.instructions == ["Continue south"]

    def bad_route(req):
        return httpx.Response(200, json={"trip": {"status": 1}})

    router.transport = httpx.MockTransport(bad_route)
    with pytest.raises(ValueError, match="valid truck route"):
        await router.through(profile, [start, end], "ta")


def test_forward_geometry_detects_crossing_and_buffered_crash_polygon():
    line = RouteProjection([point(10.30), point(10.10)])
    polygon = [
        point(10.22, 77.99), point(10.22, 78.01), point(10.20, 78.01), point(10.20, 77.99),
    ]
    hazard = SafetyHazard(hazard_id="polygon", kind="blackspot", polygon=polygon,
                          observed_at=NOW - timedelta(days=1), expires_at=NOW + timedelta(days=1))
    assert encounter(hazard, line, 0.1) == pytest.approx(8.9, abs=0.15)
    assert distance_to_hazard(point(10.21), hazard) == 0
    assert encounter(hazard, RouteProjection(line.slice(13, 20)), 0.1) is None
    assert not hazard.active(NOW, NOW + timedelta(days=1), NavigationPolicy())
