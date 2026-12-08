# HaulOwl

Multi-agent commercial truck operations and driver co-pilot platform.

## Documentation
- Architecture & Agent Specification: [docs/project-documentation.md](docs/project-documentation.md)
- Phase-by-Phase Execution Plan: [docs/execution-plan.md](docs/execution-plan.md)

## Phase 0 Backbone
Phase 0 implements the core schemas, profile policy resolver, composite `(vehicle_id, incident_domain)` incident store, atomic resource lock manager, typed async event bus, synthetic telemetry simulators, and Docker Compose infrastructure (`infra/docker-compose.yml`).

### Quick Start (Tests)
```bash
uv sync --extra dev
uv run pytest -v
```
