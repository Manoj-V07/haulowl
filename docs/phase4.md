# Phase 4 Route Guidance and Safety

The combined launcher runs Phases 0–4. Agent 8 consumes accepted GPS and approved Agent 7 waypoints. Agent 9 scans the forward route and planned stops. It asks Agent 7 for reachable staffed, secure truck parking when a stop is compromised. Agent 8 keeps the active itinerary until the driver confirms a proposed change.

## Run locally

```bash
uv sync --extra phase1 --extra phase2 --extra dev --extra postgres --extra mqtt --extra speech
uv run --env-file .env --locked --extra phase1 --extra phase2 --extra postgres --extra mqtt --extra speech python -m haulowl.phase4.serve
```

Use the [Phase 3 guide](phase3.md) to register the profile, assign the route, and configure driver credentials, Whisper, and eSpeak NG. GPS telemetry uses the existing HTTP or MQTT ingestion and includes timestamp, position, speed and heading every 2–5 seconds. Set `HAULOWL_FLEET_INGEST_TOKEN` to protect HTTP profile registration, telemetry and fleet driver-report ingestion. Set separate driver, dispatcher, and safety-provider credentials. Broker credentials and topic permissions control MQTT ingestion.

Set `HAULOWL_NAVIGATION_REDIS_URL` or `HAULOWL_REDIS_URL` for Redis. It stores each vehicle's active trip, bounded GPS sample window, current waypoints, pending decision, and alert cooldowns. On restart, the launcher restores assigned routes for matching registered shipment profiles. Fresh telemetry is required to recalculate a route or accept a pending navigation proposal. By default Redis expires navigation records after seven days without an update. The application uses one worker for its shared in-process event bus and fleet state. Without a Redis URL, the local in-memory mode is available for fixtures and local runs.

Set `HAULOWL_VALHALLA_URL` to the operator's Valhalla service base URL and optionally set `HAULOWL_VALHALLA_TOKEN`. Meili uses `/trace_attributes`; return and waypoint paths use `/route` with truck dimensions, loaded gross weight, axle count, and hazmat costing. The service checks that the returned geometry covers the requested locations. Its truck access decisions depend on the restriction data in its graph. Offline mode projects GPS onto the assigned polyline and can offer return guidance from explicit `HAULOWL_VETTED_RETURN_PATHS` records conforming to `VettedReturnPath`. A missing legal path results in an off-route warning with no return proposal. [Valhalla map matching](https://valhalla.github.io/valhalla/api/map-matching/api-reference/) · [Valhalla truck routing](https://valhalla.github.io/valhalla/api/turn-by-turn/api-reference/)

The default hysteresis requires at least three consecutive moving samples more than 100 m off the corridor with over 35° heading divergence, sustained across 15 seconds. At 5-second intervals this takes four samples. A sample gap over 10 seconds resets the unconfirmed streak. Two inside-corridor samples within 60 m clear a deviation. `HAULOWL_NAVIGATION_POLICY` controls these thresholds and the scan, expiry and cooldown intervals.

## Safety feeds and navigation interfaces

Apply `005_phase4_route_safety.sql` to an existing PostgreSQL database. New Compose volumes apply it during initialization. PostgreSQL uses the indexed geography store. SQLite mode uses an in-memory feed. Send normalized hazards through the authenticated feed endpoint or set `HAULOWL_SAFETY_FEED_URL` and optionally `HAULOWL_SAFETY_FEED_TOKEN` to poll a trusted adapter. A batch contains a `hazards` array of records with a stable `hazard_id`, `kind`, UTC-offset-aware `observed_at` and `expires_at`, and either a coordinate `point` or `polygon`. Supported kinds are theft, blackspot, crash, traffic, and closure. Severity ranges from 1 to 5. Closures can include `delay_minutes`.

Agent 9 scans the reachable forward corridor on accepted fixes and at the configured interval. It also evaluates active planned stops at projected arrival. Cargo sensitivity and overnight duration increase theft priority. The planner checks that alternative parking is verified, staffed, secure, open for the planned rest duration, farther ahead, and reachable under the current reserve. Supply those flags on verified parking records. Point and polygon hazards expire according to the feed. The driver receives a cooldown-deduplicated warning.

| Method | Path | Use |
| --- | --- | --- |
| POST | `/navigation/safety-feed` | Ingest a normalized hazard batch using the safety-provider bearer token. |
| GET | `/driver/{vehicle_id}/navigation` | Read current guidance, approved waypoints, alerts and any pending proposal. |
| WS | `/driver/{vehicle_id}/navigation/ws` | Subscribe to authenticated navigation snapshots. The in-cab client plays a new alert using its audio endpoint. |
| GET | `/driver/{vehicle_id}/navigation/alerts/{alert_id}/speech` | Retrieve the alert as a Tamil or English WAV. |
| POST | `/driver/{vehicle_id}/navigation/{proposal_id}/confirmation` | Send `{"accepted":true}` or `{"accepted":false}`. |
| POST | `/driver/{vehicle_id}/navigation/{proposal_id}/confirmation/text` | Send a Tamil or English yes/no text response. |
| POST | `/driver/{vehicle_id}/navigation/{proposal_id}/confirmation/audio?language=ta` | Submit a recorded yes/no response. |
| GET | `/dispatcher/risks` | Inspect the current fleet risk queue using dispatcher credentials. |

Navigation decisions are trip- and proposal-specific. Acceptance rechecks fresh matched GPS and either recalculates the legal return path or revalidates the compromised stop and its replacement. A declined, expired, or superseded decision cannot change the active itinerary. A confirmed Phase 3 energy or food waypoint set enters Agent 8 through the existing typed handoff.

## Fleet escalation

Agent 9 forwards severe closure delays, and Agent 8 forwards severe unapproved deviations. A verified low-range situation with no reachable compatible corridor station also enters fleet assessment. Agent 1 correlates the typed `LoopBRiskSignal` with the current shipment and domain. Agent 2 adjusts the projected delivery slack and publishes `RiskUpdated` with source evidence. The dispatcher can view the result in the fleet queue and incident inspection. Corridor delay incidents enter dispatcher review while actual recovery incidents continue through the Phase 2 optimizer. Successful scans clear bridged signals after a condition resolves. Signals expire when their supporting data cannot be refreshed.

## Verify

```bash
uv run --locked --extra phase1 --extra phase2 --extra dev pytest -q
```

Use the [Phase 2 service-test variables](phase2.md) for PostgreSQL, PostGIS, TimescaleDB and MQTT. Set `HAULOWL_TEST_REDIS_URL` for the navigation restoration test and `HAULOWL_TEST_ESPEAK_EXECUTABLE` for real WAV synthesis. The Madurai tests use restricted and allowed fixture paths and a mocked Valhalla HTTP contract. Live Valhalla graph coverage and third-party feed content require deployment-specific verification.
