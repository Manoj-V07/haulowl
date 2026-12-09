# Phase 5 Fleet Verification and Resilience

Phase 5 uses the Phase 4 application and its nine agents. It adds timed and traced tool boundaries, durable booking delivery records, an edge telemetry spool, and a fleet and regression workload. The local fixture suite establishes functional coverage. A pilot release still requires deployment and field acceptance.

## Run the service-backed suite

```bash
uv sync --locked --extra phase1 --extra phase2 --extra phase5 --extra dev --extra postgres --extra mqtt --extra speech
uv run --locked --extra phase1 --extra phase2 --extra phase5 --extra dev --extra postgres --extra mqtt --extra speech pytest -q -ra
```

The service-backed tests use `HAULOWL_TEST_POSTGRES_DSN`, `HAULOWL_TEST_POSTGIS_DSN`, `HAULOWL_TEST_TIMESCALE_DSN`, `HAULOWL_TEST_REDIS_URL`, `HAULOWL_TEST_MQTT_HOST`, optional `HAULOWL_TEST_MQTT_PORT`, and `HAULOWL_TEST_ESPEAK_EXECUTABLE`. Use disposable databases and broker instances. The suite tests contract inputs and outputs, mixed-fleet ingestion, duplicate and concurrent approvals, thermal contention, lost provider acknowledgements, and router and traffic dependency failures. The 30-second blackout advances an injected clock and drops HTTP requests, then restarts the edge spool and loses the first server acknowledgement after reconnection.

## Isolated Compose stack

Set `HAULOWL_FLEET_INGEST_TOKEN`, `HAULOWL_DISPATCHER_TOKEN`, and `HAULOWL_GRAFANA_PASSWORD` in the shell or Compose environment file. Optionally set `HAULOWL_DRIVER_TOKENS` and `HAULOWL_SCENARIO_DRIVER_TOKEN` to exercise the co-pilot from the remote fleet runner. The default runner vehicle IDs are `phase5-dry-0`, `phase5-bev-0`, and `phase5-reefer-0`. Enroll each on the fixture runner's driver token. Use unique driver credentials in deployed environments.

```bash
docker compose -f infra/docker-compose.yml -f infra/compose.phase5.yml up -d --build
docker compose -f infra/docker-compose.yml -f infra/compose.phase5.yml --profile verification run --rm fleet-simulation
docker compose -f infra/docker-compose.yml -f infra/compose.phase5.yml --profile verification run --rm regression
```

The regression container runs the full pytest suite against isolated services. The fleet runner sends simultaneous profiles and telemetry to the actual app container and checks expected incident domains in its dispatcher queue. Use an isolated fleet database for each run because the fixture vehicle IDs are fixed. Use `python -m haulowl.phase5.scenarios --url http://localhost:8000 --copies 2` for a six-vehicle run and enroll credentials for both copies if also testing stop requests.

This Compose configuration is a verification environment. It seeds illustrative providers and POIs, uses local database defaults, and keeps its anonymous fixture MQTT broker inside the Docker network. Supply authenticated infrastructure, TLS ingress, vetted routing and providers, and a booking gateway before any field trial. Apply new SQL migrations manually on existing PostgreSQL volumes. Review PostgreSQL and application backups before use.

## Dead zones and recovery

`python -m haulowl.phase5.edge --vehicle VEHICLE --server SERVER --spool ./vehicle.db` reads newline-delimited `TelemetryTick` objects from standard input. Use the fleet-ingest token and `HAULOWL_EDGE_DRIVER_TOKEN` to retrieve the active corridor. SQLite records observations before upload, preserves observation times, and removes them only after a valid batch acknowledgement. On reconnect, Loop A processes historical observations inside the existing freshness window. Loop B receives the last current observation as live and suppresses historical navigation and stop prompts. Samples outside the server freshness window are acknowledged as stale. One edge uploader owns each vehicle's stream.

The cache includes the active route and previously approved geometry. Offline deviation detection reuses Agent 8's hysteresis on that geometry. It offers passive position and deviation status. A new truck-legal route still requires online routing and confirmation. If capacity is exhausted, enqueue fails visibly and leaves the queued records intact.

Fleet dispatcher credentials are required to view `/dispatcher/webhook-dead-letters`. Uncertain webhook delivery keeps the same booking ID and reservation in the recovery checkpoint. Agent 5 retries through its watchdog while the original approval and deadlines remain valid. Confirmed cancellation or a terminal provider callback settles the delivery record. The provider gateway must implement idempotency keys. The dead-letter view is for inspection and reconciliation, with retries owned by the saga.

Traffic, POI/charger inventory, and navigation calls use bounded deadlines and half-open probes. Traffic scanning can continue using unexpired hazards already stored in PostGIS. Inventory fallbacks require an explicitly configured, trusted adapter. Failed routing or unknown inventory leaves the corresponding feasibility decision unavailable. Charging status continues to honor the source record's expiry.

## Tracing, audit, and guardrails

Set `OTEL_EXPORTER_OTLP_ENDPOINT` to the HTTP base of a trusted collector. The Compose Collector routes traces to Tempo and exposes metrics to Prometheus. Grafana at `http://localhost:3000` includes Loop A incident-to-plan latency, Loop B HTTP response latency, booking delivery and provider decisions, labeled simulation alert outcomes, and audit errors. Loop B request latency includes application processing. Cellular transmission and live speech model startup require separate field measurements. [OpenTelemetry Python exporters](https://opentelemetry.io/docs/languages/python/exporters/)

The application returns a request trace ID. The journal records structured operation IDs, outcomes, timing and trace/span IDs. It omits transcripts, tokens, route payloads, and raw webhook evidence. SQLite triggers reject journal updates, deletes and row replacement, and a hash chain detects changes and gaps when checked. `/dispatcher/audit-head` verifies the chain and returns a head digest. Export and anchor the digest in separately controlled immutable storage for protection against host-level database replacement or truncation. Apply restricted file permissions and retention rules to the audit and edge state.

| Boundary | Decision owner |
| --- | --- |
| Telemetry, risk, and thermal projections | Validated sensor schemas, configured policy, deterministic thermal and range calculations |
| Truck clearance, navigation, and stops | Structured provider data, truck-routing adapter, physical restrictions, reserve and ETA gates |
| Recovery allocation and bookings | CP-SAT, fresh quote and safety validation, transactional resource leases, durable saga and explicit dispatcher approval |
| Voice and explanations | Speech recognizer, typed intent parser, optional formatter restricted to reordering planner-authored sentences |
| Route changes | Exact active trip and proposal plus driver confirmation, followed by feasibility revalidation |

## Acceptance and deployment status

The regression pack covers dry-van repair and verified trip resumption, BEV reachability and compatible charging or flatbed recovery, reefer contention and a cancellation-to-backup path with both physical workstreams, concurrent incident domains, Tamil diesel/lunch and split stops, and Madurai deviation plus theft relocation. Service-backed tests use real data stores and MQTT, fixture providers and geometry, and local speech synthesis. The validation stack and the external provider contracts can be exercised independently.

Pilot exit gates include a full Compose deployment run, live Valhalla restriction and traffic feeds on the designated corridor, provider idempotency and callback verification, real in-cab Tamil and English recording tests, sustained load and latency measurements across the network path, and operator-owned secrets, audit anchoring, monitoring and recovery drills. The current app shares in-process event and fleet planning state within one worker. This architecture does not provide multi-worker failover.
