"""Road-snapped polyline resolution using Valhalla, OSRM, or corridor fallback."""

from __future__ import annotations

import logging
import os
from typing import Sequence

import httpx

from haulowl.phase4.routing import decode_shape
from haulowl.schemas.events import GeoLocation

log = logging.getLogger(__name__)

# Verified NH-44 road geometry along Dindigul -> Ambathurai -> Vadipatti -> Madurai
NH44_CORRIDOR_COORDS: list[tuple[float, float]] = [
    (10.36733, 77.98028), (10.36320, 77.97697), (10.35869, 77.97634), (10.35537, 77.96618),
    (10.34902, 77.95309), (10.34023, 77.95645), (10.31931, 77.95028), (10.30856, 77.94410),
    (10.29619, 77.93855), (10.28270, 77.92762), (10.27675, 77.93352), (10.26872, 77.93303),
    (10.27153, 77.93626), (10.27339, 77.92057), (10.26649, 77.91610), (10.24287, 77.91051),
    (10.21664, 77.90717), (10.19293, 77.90977), (10.16589, 77.91826), (10.14344, 77.92138),
    (10.11756, 77.93404), (10.10532, 77.94321), (10.08767, 77.95673), (10.08486, 77.96608),
    (10.06904, 77.97728), (10.05397, 77.99240), (10.04630, 78.00462), (10.03482, 78.01349),
    (10.02087, 78.01630), (10.01723, 78.02591), (10.02161, 78.03698), (10.01834, 78.05075),
    (10.01364, 78.06543), (10.00782, 78.07222), (10.00459, 78.08858), (9.98716, 78.09974),
    (9.97097, 78.09717), (9.95734, 78.09846), (9.94403, 78.10043), (9.93649, 78.11164),
    (9.93038, 78.11485), (9.92521, 78.11980),
]

NH83_NORTH_APPROACH: list[tuple[float, float]] = [
    (10.51945, 77.91215), (10.50646, 77.94238), (10.46161, 77.94719),
    (10.40135, 77.95925), (10.37878, 77.96698), (10.37265, 77.98176),
]


async def _snap_via_osrm(
    waypoints: Sequence[GeoLocation], timeout: float = 3.0
) -> list[GeoLocation] | None:
    if len(waypoints) < 2:
        return None
    coord_str = ";".join(f"{p.longitude},{p.latitude}" for p in waypoints)
    url = f"https://router.project-osrm.org/route/v1/driving/{coord_str}?overview=full&geometries=geojson"
    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.get(url)
        resp.raise_for_status()
        data = resp.json()
    routes = data.get("routes") or []
    if not routes:
        return None
    coords = routes[0].get("geometry", {}).get("coordinates") or []
    if len(coords) < 2:
        return None
    step = max(1, len(coords) // 120)
    sampled = coords[::step]
    if sampled[-1] != coords[-1]:
        sampled.append(coords[-1])
    return [GeoLocation(latitude=lat, longitude=lon) for lon, lat in sampled]


async def snap_waypoints_to_road(
    waypoints: Sequence[GeoLocation],
    *,
    allow_external: bool = True,
) -> tuple[list[GeoLocation], str]:
    """Snap coarse waypoints onto real road geometry.

    Returns (polyline, provider_name). Never fails; falls back to input waypoints
    or bundled NH-44 corridor road geometry if external routing is unavailable.
    """
    pts = list(waypoints)
    if len(pts) < 2:
        return pts, "raw"

    if allow_external and (valhalla_url := os.getenv("HAULOWL_VALHALLA_URL")):
        try:
            async with httpx.AsyncClient(timeout=3.0) as client:
                resp = await client.post(
                    f"{valhalla_url.rstrip('/')}/route",
                    json={
                        "costing": "truck",
                        "locations": [{"lat": p.latitude, "lon": p.longitude} for p in pts],
                    },
                )
                resp.raise_for_status()
                legs = resp.json().get("trip", {}).get("legs", [])
                poly: list[GeoLocation] = []
                for leg in legs:
                    shape = decode_shape(leg["shape"])
                    poly.extend(shape[1:] if poly and shape and poly[-1] == shape[0] else shape)
                if len(poly) >= 2:
                    return poly, "valhalla"
        except Exception:
            log.debug("valhalla_snap_failed", exc_info=True)

    if allow_external:
        try:
            snapped = await _snap_via_osrm(pts)
            if snapped:
                return snapped, "osrm"
        except Exception:
            log.debug("osrm_snap_failed", exc_info=True)

    if 9.8 <= pts[-1].latitude <= 10.6 and 77.8 <= pts[0].longitude <= 78.2:
        coords = (
            NH83_NORTH_APPROACH + NH44_CORRIDOR_COORDS
            if pts[0].latitude >= 10.45
            else NH44_CORRIDOR_COORDS
        )
        return [GeoLocation(latitude=lat, longitude=lon) for lat, lon in coords], "nh44_corridor"

    return pts, "raw"
