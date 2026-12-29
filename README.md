# HaulOwl

Fleet operations, incident recovery, and on-route guidance for commercial trucks.

## Documentation
- [Architecture and system specification](docs/project-documentation.md)
- [Database architecture, MongoDB Atlas & offline sync](docs/database-architecture.md)
- Phase-by-Phase Execution Plan: [docs/execution-plan.md](docs/execution-plan.md)

## Phase 0 Backbone
Phase 0 implements the core schemas, profile policy resolver, composite `(vehicle_id, incident_domain)` incident store, atomic resource lock manager, typed async event bus, synthetic telemetry simulators, and Docker Compose infrastructure (`infra/docker-compose.yml`).

## Phase 1 Monitoring and Risk Assessment

Register a shipment profile, then ingest normalized telemetry or a driver report. HaulOwl opens or updates an incident by vehicle and domain, and publishes a `RiskUpdated` event with the urgency tier, score, evidence and any available SLA, reserve or thermal breach metric.

See [Phase 1 setup and verification](docs/phase1.md) for API routes, MQTT topics, profile rules, and service-backed tests.

### Quick Start
```bash
uv sync --extra phase1 --extra dev
uv run --extra phase1 --extra dev pytest -q
uv run --extra phase1 uvicorn haulowl.phase1.api:create_app --factory
```

## Phase 2 Recovery

The recovery workflow checks resource compatibility, allocates recovery resources across the fleet, and handles dispatcher approval, reservations, provider booking and incident closure. [Phase 2 setup and verification](docs/phase2.md)

```bash
uv sync --extra phase1 --extra phase2 --extra dev
uv run --locked --extra phase1 --extra phase2 --extra dev pytest -q
uv run --locked --extra phase1 --extra phase2 python -m haulowl.phase2.serve
```

## Phase 3 Driver Co-Pilot

The driver co-pilot recommends reachable fuel or charging stops, food, and truck parking for drivers to confirm. The combined application also serves the Phase 1 and Phase 2 endpoints. [Phase 3 setup and verification](docs/phase3.md)

```bash
uv run --locked --extra phase1 --extra phase2 --extra speech python -m haulowl.phase3.serve
```

## Phase 4 Route Guidance and Safety

Route guidance tracks deviations, offers truck-legal return routes, scans for corridor hazards, and forwards severe delays and stranding risks to fleet assessment. [Phase 4 setup and verification](docs/phase4.md)

```bash
uv run --env-file .env --locked --extra phase1 --extra phase2 --extra postgres --extra speech python -m haulowl.phase4.serve
```

## Phase 5 Fleet Verification and Resilience

The Phase 5 launcher adds edge telemetry replay, durable webhook failure tracking, OpenTelemetry, and an append-only audit journal. [Phase 5 setup and verification](docs/phase5.md)

```bash
uv run --env-file .env --locked --extra phase1 --extra phase2 --extra phase5 --extra postgres --extra mqtt --extra speech --extra mongodb python -m haulowl.phase5.serve
```

## MongoDB Atlas & Hybrid Offline Mode

HaulOwl supports **MongoDB Atlas** cloud persistence paired with **local SQLite** offline continuity and automatic outbox synchronization (`HAULOWL_STORAGE_BACKEND=mongodb`), while preserving standalone `sqlite` and `postgres` modes. See [docs/database-architecture.md](docs/database-architecture.md) for collection schemas, offline/conflict behavior, and troubleshooting.

1. Copy `.env.example` to `.env` and set `HAULOWL_STORAGE_BACKEND=mongodb`, `HAULOWL_MONGODB_URI`, and `HAULOWL_MONGODB_DATABASE=haulowl`.
2. Preview or migrate existing SQLite records (original SQLite files are never deleted):
   ```bash
   uv run --env-file .env --locked --extra mongodb python -m haulowl.infra.migrate_sqlite_to_mongodb --dry-run
   uv run --env-file .env --locked --extra mongodb python -m haulowl.infra.migrate_sqlite_to_mongodb
   ```
3. Inspect synchronization health in the dispatcher UI (**Settings → Database & Synchronization Status**) or via `GET /api/dispatcher/storage-status` and `POST /api/dispatcher/sync`.

## Deployment (Render + Vercel)

Set `HAULOWL_DISPATCHER_USERNAME` and `HAULOWL_DISPATCHER_PASSWORD` in the API environment to enable dispatcher sign-in. Set `HAULOWL_FLEET_OPERATOR_USERNAME` and `HAULOWL_FLEET_OPERATOR_PASSWORD` to enable fleet operator sign-in. Configure one account per role with a strong, unique password. For local runs, set these values in `.env`. Drivers can open their assigned trip with a vehicle ID and trip code.

- **Backend (Render)**: Configured via `render.yaml` using `infra/Dockerfile.phase5` (binds `$PORT`, exposes `/health`, stores SQLite/audit/lock state in `/state`, enables `espeak-ng`, auto-generates `HAULOWL_DISPATCHER_TOKEN`, and allows `https://*.vercel.app` via `HAULOWL_CORS_ORIGIN_REGEX`).
- **Frontend (Vercel)**: Configured via root `vercel.json` and `frontend/vercel.json` with SPA fallback rewrites. Set `VITE_API_BASE_URL` in Vercel Project Settings to your Render service URL (e.g., `https://haulowl-api.onrender.com`). If you use a custom domain on Vercel, add it to `HAULOWL_CORS_ORIGINS` on Render.
- The Expo driver app uses `https://haulowl-api.onrender.com` by default. For a different backend, set `EXPO_PUBLIC_API_BASE_URL` in the build environment or in `mobile/.env.local` for local development. Use an address reachable from the test device. [Expo environment variables](https://docs.expo.dev/guides/environment-variables/)

### Install the driver app on Android

From `mobile/`, sign in to the Expo account that should own the build and run the preview profile.

```powershell
cd mobile
npx eas-cli@latest login
npx eas-cli@latest build --platform android --profile preview
```

On the first build, follow the prompts to link or create the Expo project, choose the Android application ID, and configure signing. Share the install link or QR code from the completed build with drivers. After installation, HaulOwl Driver runs on the phone and contacts the Render API directly. [Expo internal distribution](https://docs.expo.dev/build/internal-distribution/)
