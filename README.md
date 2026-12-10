# HaulOwl

Multi-agent commercial truck operations and driver co-pilot platform.

## Documentation
- Architecture & Agent Specification: [docs/project-documentation.md](docs/project-documentation.md)
- Phase-by-Phase Execution Plan: [docs/execution-plan.md](docs/execution-plan.md)

## Phase 0 Backbone
Phase 0 implements the core schemas, profile policy resolver, composite `(vehicle_id, incident_domain)` incident store, atomic resource lock manager, typed async event bus, synthetic telemetry simulators, and Docker Compose infrastructure (`infra/docker-compose.yml`).

## Phase 1 Monitoring and Risk Assessment

Register a shipment profile, then ingest normalized telemetry or a driver report. Agent 1 opens or updates an incident by vehicle and domain. Agent 2 publishes a `RiskUpdated` event with the urgency tier, score, evidence and any available SLA, reserve or thermal breach metric.

See [Phase 1 setup and verification](docs/phase1.md) for API routes, MQTT topics, profile rules, and service-backed tests.

### Quick Start
```bash
uv sync --extra phase1 --extra dev
uv run --extra phase1 --extra dev pytest -q
uv run --extra phase1 uvicorn haulowl.phase1.api:create_app --factory
```

## Phase 2 Recovery

Agents 3–5 add hard compatibility checks, fleet-wide recovery allocation, dispatcher approval, reservations, provider booking and workflow-specific closure. See [Phase 2 setup and verification](docs/phase2.md) for the combined API, PostGIS registry, booking gateway contract and tests.

```bash
uv sync --extra phase1 --extra phase2 --extra dev
uv run --locked --extra phase1 --extra phase2 --extra dev pytest -q
uv run --locked --extra phase1 --extra phase2 python -m haulowl.phase2.serve
```

## Phase 3 Driver Co-Pilot

Agents 6 and 7 combine energy reachability, corridor food and truck parking, and driver confirmation. The combined application also serves the Phase 1 and Phase 2 endpoints. See [Phase 3 setup and verification](docs/phase3.md).

```bash
uv run --locked --extra phase1 --extra phase2 --extra speech python -m haulowl.phase3.serve
```

## Phase 4 Route Guidance and Safety

Agents 8 and 9 track route deviations, offer truck-legal return guidance, scan for corridor hazards, and forward severe delays and stranding risks to fleet assessment. See [Phase 4 setup and verification](docs/phase4.md).

```bash
uv run --env-file .env --locked --extra phase1 --extra phase2 --extra postgres --extra speech python -m haulowl.phase4.serve
```

## Phase 5 Fleet Verification and Resilience

The Phase 5 launcher adds edge telemetry replay, durable webhook failure tracking, OpenTelemetry, and an append-only audit journal to the nine-agent runtime. The [Phase 5 guide](docs/phase5.md) covers the regression pack, Compose stack, dashboards, and pilot validation limits.

```bash
uv run --env-file .env --locked --extra phase1 --extra phase2 --extra phase5 --extra postgres --extra mqtt --extra speech python -m haulowl.phase5.serve
```

## Deployment (Render + Vercel)

- **Backend (Render)**: Configured via `render.yaml` using `infra/Dockerfile.phase5` (binds `$PORT`, exposes `/health`, stores SQLite/audit/lock state in `/state`, enables `espeak-ng`, auto-generates `HAULOWL_DISPATCHER_TOKEN`, and allows `https://*.vercel.app` via `HAULOWL_CORS_ORIGIN_REGEX`).
- **Frontend (Vercel)**: Configured via root `vercel.json` and `frontend/vercel.json` with SPA fallback rewrites. Set `VITE_API_BASE_URL` in Vercel Project Settings to your Render service URL (e.g., `https://haulowl-api.onrender.com`). If you use a custom domain on Vercel, add it to `HAULOWL_CORS_ORIGINS` on Render.
- **Driver app (Expo)**: Set `EXPO_PUBLIC_API_BASE_URL` to the public HTTPS backend URL when building the app. For local development, set it in `mobile/.env.local` or use the development server field. [Expo environment variables](https://docs.expo.dev/guides/environment-variables/)
