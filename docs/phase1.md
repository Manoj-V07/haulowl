# Phase 1 monitoring and risk assessment

Phase 1 covers Vehicle Monitoring and Risk Assessment. The dispatcher handoff is the typed `RiskUpdated` event. It carries a `RiskAssessment` with `LOW`, `MEDIUM`, `HIGH` or `URGENT` urgency, a policy score from 0 to 100, reason codes and the observations behind the result.

## Run locally

```bash
uv sync --extra phase1 --extra dev
uv run --extra phase1 --extra dev pytest -q
uv run --extra phase1 uvicorn haulowl.phase1.api:create_app --factory
```

The default runtime uses SQLite for the Phase 0 profile and incident store, an in-memory 60-minute temperature series, and the Phase 0 in-process event bus. Run one application worker so freshness, motion tracking, and input ordering share the same state. These observations are process-local. Dossier data persists in the configured incident database. The database uniqueness constraint protects open incident identity even across concurrent connections.

Use the API at `http://127.0.0.1:8000/docs` to register a profile and submit data. Use ISO 8601 timestamps with an explicit UTC offset.

| Method and path | Request |
|---|---|
| `PUT /profiles/{vehicle_id}` | A Phase 0 `VehicleShipmentProfile` for the same vehicle ID |
| `POST /telemetry` | A normalized `TelemetryTick` |
| `POST /driver/report` | An already structured `DriverReport` |
| `POST /driver/text` | JSON containing `vehicle_id`, `report_id`, `timestamp`, `text`, and optional `language`, `reported_domain`, `location`, `immobilized` and `roadside_hazard` |
| `POST /driver/audio` | Raw WAV or other Whisper-decodable audio body. Supply `vehicle_id`, `report_id`, `timestamp`, and optionally `language=ta|en`, `reported_domain` and both GPS coordinates as query parameters. |

Text and audio use a Tamil and English phrase matcher for documented incident classes. One report can open several independent domains. Send `reported_domain` for an explicit driver-selected classification, including reports outside the phrase vocabulary. Reports with unclear intent return HTTP 422. The audio endpoint uses faster-whisper with the original transcript and an English translation, then passes both to the same matcher. Install `--extra speech` and set `HAULOWL_WHISPER_MODEL` to a multilingual model name or local model directory. Audio is limited by `HAULOWL_MAX_AUDIO_BYTES` (10 MiB by default).

### MQTT

Install `--extra mqtt` and set `HAULOWL_MQTT_HOST` for an existing broker. `HAULOWL_MQTT_PORT` defaults to 1883. Optional broker settings are `HAULOWL_MQTT_USERNAME`, `HAULOWL_MQTT_PASSWORD` and `HAULOWL_MQTT_TLS=1`. On Windows, launch with `uv run --extra phase1 --extra mqtt python -m haulowl.phase1.serve` to use a selector event loop.

| Topic | JSON payload |
|---|---|
| `haulowl/telemetry` | Same body as `POST /telemetry` |
| `haulowl/driver/report` | Same body as `POST /driver/report` |
| `haulowl/driver/text` | Same body as `POST /driver/text` |
| `haulowl/driver/audio` | Audio query metadata, optional `location`, and `audio_base64` |

The subscriber uses QoS 1 and reconnects after broker disconnects. A broker acknowledgement indicates delivery to the MQTT client. Application failures are logged and bus handler failures are retained in process memory. The Phase 0 bus has no durable delivery or replay across restarts. HTTP requests can be retried and use stable downstream event IDs for the same incident and input. Subscribe to `RiskUpdated` on `app.state.bus` to consume assessments in the same runtime.

### PostgreSQL and TimescaleDB

Start the stack with `docker compose -f infra/docker-compose.yml up -d`. Install `--extra postgres`. Set `HAULOWL_STORAGE_BACKEND=postgres`, `HAULOWL_POSTGRES_DSN` and `HAULOWL_TIMESCALEDB_DSN` using the example values in `.env.example`. Launch with `uv run --env-file .env --extra phase1 --extra postgres python -m haulowl.phase1.serve`. The launcher provides a compatible selector loop on Windows.

New Compose volumes initialize the PostgreSQL incident and Timescale temperature migrations automatically. For an existing Phase 0 PostgreSQL volume, apply `src/haulowl/infra/migrations/002_phase1_incidents.sql` to the incident database. Apply `infra/timescale/001_phase1_telemetry.sql` to an existing Timescale volume. SQLite upgrades its existing Phase 0 incident table in place to permit unknown coordinates.

## Detection and scoring

- **Mechanical and roadside.** Engine or applicable BMS faults, a sustained ignition-on stop after observed movement, or a driver report can open a case. Configure DTC codes the fleet wants to ignore. Agent 2 uses immobilization, hazard evidence and minutes to the delivery deadline, less any reported remaining transit time. It exposes when transit time is missing.
- **BEV range.** Only BEV profiles run charger reachability. Falling range or reserve violations can open incidents. The scorer filters configured corridor candidates by connectors, available status and supplied truck clearance limits. The reserve margin equals remaining range minus road distance minus the stricter of kilometer reserve and SoC-equivalent reserve. The result distinguishes a lookup failure from a known corridor without compatible chargers. Set `HAULOWL_CORRIDOR_CHARGERS` to a JSON object keyed by vehicle ID. Each charger takes `charger_id`, `connectors` and `route_distance_km`, with optional `available`, `max_height_m`, `max_length_m` and `max_gvw_kg`. These are fixed routing fixtures, so use a route-aware lookup adapter for live distances and availability.
- **Cargo thermal.** Any profile with a configured temperature bound uses the thermal rule. It opens from a reefer fault, an observed breach or a short projected time to breach. A linear regression over the configured 15–60 minute series (30 by default) estimates the slope and the first bound in the direction of travel. The output includes sample count and slope, accounts for elapsed time since the latest reading, and escalates observed breaches even when the history store is unavailable.
- **Security and other bodies.** Door, seal, pressure/valve and load gateways can supply alarm codes as `body_fault_codes`. Security is the default domain. Use the profile's `body_fault_domains` policy to assign a code to another incident domain, such as a containment alarm to roadside safety. Security scoring elevates sensitive or hazmat cargo. Sensor-specific pressure thresholds and containment models require a dedicated upstream gateway. The same mechanical and report logic applies across all schema-supported truck bodies and powertrains.

Configure the fleet defaults with `HAULOWL_MONITORING_POLICY` and override individual settings by profile ID in `HAULOWL_PROFILE_POLICIES`. See [MonitoringPolicy](../src/haulowl/phase1/config.py) for field names. The default refresh interval is 60 seconds and can be set with `HAULOWL_RISK_REFRESH_SECONDS`.

Telemetry frames have an increasing timestamp per vehicle. Gateways should normalize frames before ingestion. Omitted fields retain the most recent sample until expiry. An explicit null clears an optional reading. Duplicate or out-of-order frames and stale telemetry are acknowledged with an ignored disposition. Invalid input, excessive future skew and unregistered vehicles are rejected. When driver reports arrive during a sensor outage, the monitor can use recent or last-known GPS, or record unknown coordinates when none are available. Incidents remain open for independent rescoring until their owner closes them through the existing store.

## Verification

The combined Phase 2 runtime reuses these endpoints and risk events. Mechanical and energy assessments for temperature-controlled shipments also carry thermal evidence so recovery planning can validate the cargo window. See [Phase 2 setup and verification](phase2.md).

```bash
uv run --locked --extra phase1 --extra dev pytest -q
uv run --locked --extra phase1 --extra dev --extra postgres --extra mqtt pytest -q tests/e2e/test_phase1_services.py
```

Set `HAULOWL_TEST_POSTGRES_DSN` for the PostgreSQL upsert and temperature repository tests, `HAULOWL_TEST_TIMESCALE_DSN` for the hypertable test, and `HAULOWL_TEST_MQTT_HOST` with optional `HAULOWL_TEST_MQTT_PORT` for a broker-backed ingest test. The PostgreSQL tests use disposable schemas. The standard suite covers Dindigul breakdown, BEV stranding, reefer warming, independent concurrent incidents, telemetry blackout and adapter failures. Automated speech tests use transcript fixtures.
