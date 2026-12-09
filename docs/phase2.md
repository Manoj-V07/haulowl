# Phase 2 recovery setup and verification

The Phase 2 API runs Phase 1 ingestion alongside recovery discovery, CP-SAT planning, and checkpointed execution. Agents 3–5 consume the existing `RiskUpdated` events. The service publishes `RecoveryPlanningUpdated` and `RescueExecutionUpdated` on the in-process bus. Dispatcher clients can also inspect plans or stream state over WebSocket.

## Run locally

```bash
uv sync --extra phase1 --extra phase2 --extra dev
uv run --locked --extra phase1 --extra phase2 --extra dev pytest -q
uv run --env-file .env --extra phase1 --extra phase2 python -m haulowl.phase2.serve
```

The combined launcher uses the compatible event loop for MQTT and TimescaleDB on Windows. Use one application worker per deployment to share the in-process risk view and serialize dispatcher approvals and saga updates. Recovery checkpoints persist in `HAULOWL_RESCUE_CHECKPOINT_PATH`. The local SQLite lock database is configured with `HAULOWL_RESCUE_LOCK_PATH`. The PostgreSQL deployment uses transactional resource locks across database connections. Both deployments recover execution checkpoints after restart and rebuild proposed plans when fresh risk arrives.

### PostGIS corridor registry

Start the Compose stack as described in the [Phase 1 setup guide](phase1.md). New PostgreSQL volumes apply `003_phase2_corridor.sql` automatically. For an existing Phase 1 volume, apply that migration to the incident database before seeding. Set the PostgreSQL storage backend and DSN in `.env` and run:

```bash
uv run --env-file .env --extra postgres python -m haulowl.phase2.seed
uv run --env-file .env --extra phase1 --extra phase2 --extra postgres python -m haulowl.phase2.serve
```

The seed inserts illustrative mechanics, flatbed and underlift tow trucks, reefer and dry replacement vehicles, a transfer van, storage, cross-dock, and mobile CCS2 charging along the Dindigul–Madurai corridor. The provider identities, pricing, qualifications and availability are test data. Re-running the seed preserves existing rows. The registry reads live availability from the `available` column and searches by indexed geography. The included routing fixture estimates road distance and travel time with configured access limits for height, width, length and loaded weight. A live deployment can inject a truck-aware routing adapter and registered provider inventory.

### Dispatcher and provider routes

Set `HAULOWL_DISPATCHER_TOKEN` and a separate `HAULOWL_PROVIDER_CALLBACK_TOKEN`. Pass the appropriate token in the `Authorization: Bearer …` header.

| Route | Contract |
|---|---|
| `GET /incidents/{id}/plans` | Inspect the current recommendation, alternatives, constraint diagnostics and execution state |
| `WS /incidents/{id}/plans/ws` | Receive the current snapshot and subsequent planning or execution updates |
| `POST /incidents/{id}/approve-plan` | Supply `plan_id` and optionally `approved_backup_plan_ids` from the current alternatives |
| `POST /incidents/{id}/provider-events` | Supply `event_id`, `booking_id`, `resource_id`, `signal`, and milestone `evidence_ref` or updated `eta_minutes` as applicable |

Approval reruns feasibility and allocation. A changed recommendation or quote returns HTTP 409. The same active approval can be retried. A backup may be sent automatically when the dispatcher approved its exact plan and the current fleet allocation and safety checks still allow it. Other recommendations await approval.

Configure `HAULOWL_BOOKING_GATEWAY_URL` and `HAULOWL_BOOKING_GATEWAY_TOKEN` for the trusted provider gateway. The adapter sends `POST {url}/bookings` with a stable booking ID, resource ID and approved plan. A successful HTTP response acknowledges receipt. The gateway confirms provider acceptance separately by callback. Cancellation uses `POST {url}/bookings/{booking_id}/cancel`; the resource is released after a confirmed terminal callback or a `{"state":"CANCELLED"}` response. The gateway can bridge this interface to a provider's webhook, WhatsApp or IVR. The runtime supplies the webhook transport.

The acceptance deadline defaults to 120 seconds (`HAULOWL_RESCUE_ACCEPTANCE_SECONDS`). The watchdog defaults to a two-second interval (`HAULOWL_RESCUE_WATCHDOG_SECONDS`). Work orders include storage intake's dependency on cargo handover. Immediate recovery reservations stay exclusive until booking completion or confirmed cancellation. If an external failure occurs after verified physical work has started, the execution enters `MANUAL_RECONCILIATION` and retains the recorded workstream evidence. Dispatchers can use it to reconcile the current vehicle and cargo locations before arranging further work.

## Planning and closure rules

- Discovery checks tow capacity, axle and dimension limits, BEV flatbed compatibility, mechanic powertrain qualification, charger connectors, cargo/body compatibility, payload weight, temperature capability, availability and operating hours.
- CP-SAT first maximizes the number of recoverable incidents, then uses fleet risk priority and validated option quality. Each asset and each disabled vehicle may appear in only one selected immediate recovery. Incidents on the same truck remain separate dossiers.
- The validator uses delivery slack, less remaining transit time when known. A thermal profile also needs a verified thermal assessment. For a projected breach, safe handover or stabilization must occur strictly before the reported breach time. An unavailable or stale assessment yields constraint diagnostics. A valid trend with no projected breach allows normal SLA validation.
- Roadside repair and mobile charge require verified completion and a subsequent fresh GPS observation with ignition, movement and displacement. Tow-only requires pickup, drop-off and load handoff. Tow-and-transfer requires tow recovery and a separate cargo handover plus delivery or cold-storage receipt.
- Routing, inventory and provider evidence are adapter inputs. The included routing fixture uses clearance and weight limits with estimated road distance. It has no planned route geometry for validating the direction of post-repair movement.

## Verify

```bash
uv run --locked --extra phase1 --extra phase2 --extra dev pytest -q
uv run --locked --extra phase1 --extra phase2 --extra dev --extra postgres --extra mqtt pytest -q
```

Set `HAULOWL_TEST_POSTGIS_DSN` to run the native PostGIS registry, recovery API, and PostgreSQL reservation tests. Set `HAULOWL_TEST_POSTGRES_DSN`, `HAULOWL_TEST_TIMESCALE_DSN` and `HAULOWL_TEST_MQTT_HOST` (optional `HAULOWL_TEST_MQTT_PORT`) for the Phase 1 service-backed tests. Database tests create disposable schemas. Booking tests use a simulated gateway and exercise the webhook request and response contract without contacting providers.
