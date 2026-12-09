"""Thermal projection shared by detection and assessment."""

from datetime import datetime
from math import isfinite

from scipy.stats import linregress

from haulowl.schemas.profile import CargoSpec

TemperatureSeries = list[tuple[datetime, float]]


def thermal_projection(samples: TemperatureSeries, cargo: CargoSpec) -> tuple[float | None, float | None]:
    """Return slope in degrees C/minute and minutes to either configured bound."""
    if not samples:
        return None, None
    origin, _ = samples[0]
    _, latest = samples[-1]
    times = [(time - origin).total_seconds() / 60 for time, _ in samples]
    slope = float(linregress(times, [temp for _, temp in samples]).slope) if len(times) > 1 else None
    lower, upper = cargo.min_temp_c, cargo.max_temp_c
    if (lower is not None and latest <= lower) or (upper is not None and latest >= upper):
        return slope, 0.0
    if slope is None or not isfinite(slope):
        return None, None
    ttb = None
    if slope > 0 and upper is not None:
        ttb = (upper - latest) / slope
    elif slope < 0 and lower is not None:
        ttb = (lower - latest) / slope
    return slope, ttb if ttb is not None and isfinite(ttb) else None


def cargo_tier(ttb, policy):
    if ttb is None:
        return "MEDIUM"
    if ttb <= policy.thermal_urgent_minutes:
        return "URGENT"
    if ttb <= policy.thermal_high_minutes:
        return "HIGH"
    return "MEDIUM" if ttb <= policy.thermal_trigger_minutes else "LOW"
