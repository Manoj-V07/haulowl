"""Delivery slack and roadside urgency."""

from datetime import timezone


def score_breakdown(deadline, now, evidence, policy):
    if deadline.utcoffset() is None:
        deadline = deadline.replace(tzinfo=timezone.utc)
    transit = evidence.get("remaining_transit_minutes")
    slack = (deadline - now).total_seconds() / 60 - (transit or 0)
    stopped = evidence.get("immobilized")
    hazard = evidence.get("roadside_hazard")
    reasons = []
    if stopped:
        reasons.append("VEHICLE_IMMOBILIZED")
    if hazard:
        reasons.append("ROADSIDE_HAZARD")
    if transit is None:
        reasons.append("TRANSIT_ETA_UNAVAILABLE")
    if slack <= policy.sla_high_minutes:
        reasons.append("TIGHT_DELIVERY_SLACK")
    if stopped and (hazard or slack <= policy.sla_urgent_minutes):
        tier = "URGENT"
    elif stopped or hazard or slack <= policy.sla_high_minutes:
        tier = "HIGH"
    else:
        tier = "MEDIUM"
    return tier, reasons or ["BREAKDOWN_REPORTED"], slack
