"""Agent 4. Validate workflows and allocate immediate recovery capacity with CP-SAT."""

from collections import defaultdict
from datetime import timedelta, timezone
from hashlib import sha256
from itertools import product
import json

from ortools.sat.python import cp_model

from haulowl.infra.observed import observed
from haulowl.policy.profile_policy import ProfilePolicy
from haulowl.schemas.incident import IncidentDomain as Domain, NoFeasiblePlan, RecoveryWorkflowType as Workflow
from haulowl.schemas.incident import ResourceCategory as Category

from .discovery import loaded_dimensions, within_hours
from .models import PlanInspection, RecoveryOption, WorkOrder


class AlternativeLogisticsAgent:
    def __init__(self, *, risk_max_age_seconds=180, solver_timeout_seconds=5):
        self.risk_max_age_seconds = risk_max_age_seconds
        self.solver_timeout_seconds = solver_timeout_seconds

    def options(self, incident, profile, risk, catalog, now, occupied):
        errors = {f"{name}: {reason}" for name, reasons in catalog.rejected.items() for reason in reasons}
        thermal = ProfilePolicy.resolve(profile).requires_cargo_ttb_check
        by_category = defaultdict(list)
        for provider in catalog.providers:
            by_category[provider.category].append(provider)

        if risk.incident_domain not in (Domain.MECHANICAL_BREAKDOWN, Domain.CARGO_THERMAL_FAULT, Domain.ENERGY_RANGE_RISK):
            return [], errors | {"MANUAL_RECOVERY_DOMAIN"}
        age = (now - risk.assessed_at).total_seconds()
        if age < 0 or age > self.risk_max_age_seconds:
            return [], errors | {"FRESH_RISK_ASSESSMENT_REQUIRED"}
        ttb = risk.time_to_breach_min
        if thermal and ttb is None and risk.evidence.get("thermal_reason") != "NO_PROJECTED_BREACH":
            return [], errors | {"CARGO_TIME_TO_BREACH_UNKNOWN"}
        if ttb is not None:
            ttb -= age / 60
        deadline = profile.delivery_deadline
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        transit = risk.evidence.get("remaining_transit_minutes")
        slack = (deadline - now).total_seconds() / 60 - (transit or 0)
        if risk.deadline_slack_min is not None:
            slack = min(slack, risk.deadline_slack_min - age / 60)

        proposals = []
        for provider in by_category[Category.MECHANIC]:
            if not thermal or profile.body_type in provider.body_types:
                proposals.append((Workflow.ROADSIDE_REPAIR, (provider,), False))
        for provider in by_category[Category.MOBILE_EV_CHARGER]:
            if not thermal or ttb is None:
                proposals.append((Workflow.MOBILE_CHARGE, (provider,), False))
        for tow in by_category[Category.TOW_TRUCK]:
            if not thermal:
                proposals.append((Workflow.TOW_ONLY, (tow,), False))
            for replacement in by_category[Category.REPLACEMENT_TRUCK]:
                proposals.append((Workflow.TOW_AND_TRANSFER, (tow, replacement), False))
            facilities = by_category[Category.COLD_STORAGE] + by_category[Category.CROSS_DOCK_WAREHOUSE]
            for van, facility in product(by_category[Category.TRANSFER_VEHICLE], facilities):
                proposals.append((Workflow.TOW_AND_TRANSFER, (tow, van, facility), True))
        if not proposals:
            errors.add("NO_COMPATIBLE_WORKFLOW_RESOURCE_SET")
            if not by_category[Category.TOW_TRUCK]:
                errors.add("COMPATIBLE_TOW_REQUIRED_FOR_VEHICLE_RECOVERY")

        options = []
        for workflow, providers, staged in proposals:
            field_resources = providers[:2] if staged else providers
            arrival = max(resource.eta_minutes for resource in field_resources)
            completion = max(resource.eta_minutes + resource.duration_min for resource in field_resources)
            cargo_safe = completion
            if workflow == Workflow.TOW_AND_TRANSFER:
                transport = providers[1]
                cargo_safe = transport.eta_minutes + transport.duration_min
            if staged:
                facility = providers[2]
                if not facility.road_access.fits(*loaded_dimensions(transport, profile)):
                    errors.add("LOADED_TRANSFER_CANNOT_ACCESS_STORAGE")
                    continue
                completion = max(completion, cargo_safe + facility.eta_minutes + facility.duration_min)
            end = now + timedelta(minutes=completion)
            ids = sorted(resource.resource_id for resource in providers)
            if any(not within_hours(resource, now, end) for resource in providers):
                errors.add("WORKFLOW_EXCEEDS_PROVIDER_OPERATING_HOURS")
                continue
            if any(occupied(resource_id, now, end, incident.incident_id) for resource_id in ids):
                errors.add("REQUIRED_RESOURCE_ALREADY_RESERVED")
                continue
            if thermal and ttb is not None and cargo_safe >= ttb:
                errors.add("CARGO_BREACH_BEFORE_SAFE_HANDOVER")
                continue
            if completion > slack:
                errors.add("DELIVERY_SLA_WINDOW_EXCEEDED")
                continue
            terms = sorted(
                (resource.resource_id, resource.eta_minutes, resource.duration_min, resource.estimated_cost_inr)
                for resource in providers
            )
            plan_id = sha256(json.dumps(
                [incident.incident_id, profile.profile_id, workflow.value, terms],
                separators=(",", ":"),
            ).encode()).hexdigest()[:32]
            sla_margin = slack - completion
            cargo_margin = ttb - cargo_safe if thermal and ttb is not None else None
            thermal_note = (
                f"; cargo margin {cargo_margin:.1f} min" if cargo_margin is not None else
                "; no breach projected" if thermal else ""
            )
            options.append(RecoveryOption(
                plan_id=plan_id, incident_id=incident.incident_id, workflow_type=workflow,
                assigned_resource_ids=ids, staged_storage=staged,
                work_orders=[
                    WorkOrder(
                        resource_id=resource.resource_id, category=resource.category, eta_minutes=resource.eta_minutes,
                        service_minutes=resource.duration_min,
                        service_after="CARGO_HANDOVER" if staged and index == 2 else None,
                    )
                    for index, resource in enumerate(providers)
                ],
                estimated_arrival_min=arrival, estimated_transfer_or_repair_min=completion - arrival,
                commitment_minutes=completion, cargo_safe_minutes=cargo_safe if thermal else None,
                total_estimated_cost_inr=sum(resource.estimated_cost_inr for resource in providers),
                reliability=min(resource.reliability for resource in providers),
                validated_against_cargo_ttb=thermal, validated_against_sla_window=True,
                deadline_margin_min=sla_margin, cargo_margin_min=cargo_margin,
                rationale=f"SLA margin {sla_margin:.1f} min{thermal_note}"
                          + ("; remaining transit estimate unavailable" if transit is None else ""),
            ))
        options.sort(key=self.option_rank)
        return options, errors

    @staticmethod
    def option_rank(option):
        return (
            option.staged_storage, option.total_estimated_cost_inr, option.commitment_minutes,
            -option.reliability, option.plan_id,
        )

    @staticmethod
    def priority(case):
        _, risk, profile = case
        return (
            risk.time_to_breach_min if risk.time_to_breach_min is not None else float("inf"),
            risk.deadline_slack_min if risk.deadline_slack_min is not None else float("inf"),
            -risk.risk_score, profile.delivery_deadline.isoformat(), risk.incident_id,
        )

    @observed("ortools.allocate_recovery")
    def optimize(self, cases, catalogs, now, occupied):
        ordered = sorted(cases, key=lambda case: (-case[1].risk_score, self.priority(case)))
        model = cp_model.CpModel()
        plans, diagnostics, by_resource, by_vehicle, selections = {}, {}, defaultdict(list), defaultdict(list), {}
        max_options = 1
        for incident, risk, profile in ordered:
            key = incident.incident_id
            plans[key], diagnostics[key] = self.options(incident, profile, risk, catalogs[key], now, occupied)
            max_options = max(max_options, len(plans[key]))
            variables = [model.new_bool_var(f"plan:{option.plan_id}") for option in plans[key]]
            if variables:
                model.add_at_most_one(variables)
                by_vehicle[incident.vehicle_id].extend(variables)
            for option, variable in zip(plans[key], variables):
                for resource_id in option.assigned_resource_ids:
                    by_resource[resource_id].append(variable)
            selections[key] = variables
        for variables in (*by_resource.values(), *by_vehicle.values()):
            if len(variables) > 1:
                model.add_at_most_one(variables)

        n = len(ordered)
        quality_bound = (1 + max_options) * max(1, n * n)
        coverage_weight = (n * n + 1) * quality_bound
        model.maximize(sum(
            variable * (coverage_weight + (n - index) * quality_bound + (n - index) * (max_options - rank))
            for index, (incident, _, _) in enumerate(ordered)
            for rank, variable in enumerate(selections[incident.incident_id])
        ))
        solver = cp_model.CpSolver()
        solver.parameters.num_search_workers = 1
        solver.parameters.max_time_in_seconds = self.solver_timeout_seconds
        status = solver.solve(model)
        solved = status in (cp_model.OPTIMAL, cp_model.FEASIBLE)
        results = {}
        for key, options in plans.items():
            selected = next(
                (option for option, variable in zip(options, selections[key]) if solved and solver.value(variable)), None,
            )
            if selected is not None:
                alternatives = [item for item in options if item.plan_id != selected.plan_id]
                selected = selected.model_copy(update={
                    "backup_resource_ids": sorted({
                        resource for option in alternatives for resource in option.assigned_resource_ids
                        if resource not in selected.assigned_resource_ids
                    }),
                })
                results[key] = PlanInspection(recommendation=selected, alternatives=alternatives)
            else:
                reasons = diagnostics[key]
                if options:
                    reasons.add("FLEET_RESOURCE_CONTENTION" if solved else "OPTIMIZER_TIME_LIMIT")
                results[key] = PlanInspection(escalation=self.escalate(key, reasons, now))
        return results

    @staticmethod
    def escalate(incident_id, reasons, now):
        mitigations = []
        joined = " ".join(sorted(reasons))
        if "LOCATION" in joined:
            mitigations.append("Request verified GPS or a roadside location from the driver")
        if "CARGO" in joined:
            mitigations.append("Confirm cargo condition and source emergency compatible cold storage")
        if "TOW" in joined or "CONTENTION" in joined or "RESERVED" in joined:
            mitigations.append("Source an additional truck with verified GVW, axle and powertrain compatibility")
        if "SLA" in joined:
            mitigations.append("Ask the dispatcher to renegotiate the delivery window")
        mitigations.append("Escalate to the dispatcher for manual recovery sourcing")
        violations = sorted(reasons) or ["NO_FEASIBLE_RESOURCE_ASSIGNMENT"]
        return NoFeasiblePlan(
            incident_id=incident_id, violated_constraints=violations,
            bottleneck_summary="; ".join(violations[:4]),
            mitigation_options=mitigations, escalated_at=now,
        )
