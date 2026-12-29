# HaulOwl Database Architecture & Offline-First Synchronization

## 1. Overview

HaulOwl uses a **hybrid cloud-and-edge persistence architecture** that pairs **MongoDB Atlas** (central persistent cloud database) with **local SQLite** (always-available edge storage, outbox queue, and append-only audit chain), while preserving full backward compatibility with standalone `sqlite` and `postgres` modes.

```text
┌─────────────────────────────────────────────────────────────────────────┐
│                       HaulOwl Application (Agents 1–9)                  │
└───────────────────┬─────────────────────────────────┬───────────────────┘
                    │                                 │
                    ▼                                 ▼
     ┌──────────────────────────────┐   ┌──────────────────────────────┐
     │ Local SQLite (Always Online) │   │ MongoDB Atlas (Cloud Sync)   │
     │ • haulowl.db (profiles,      │   │ • profiles, incidents,       │
     │   incidents, trips, accounts)│   │   drivers, driver_trips,     │
     │ • haulowl.db.sync.db         │──►│   route_cache, telemetry,    │
     │   (sync_events,              │   │   temperature_readings,      │
     │    sync_conflicts)           │   │   resource_locks,            │
     │ • haulowl-rescue-locks.db    │   │   audit_logs,                │
     │ • haulowl-audit.db           │   │   webhook_deliveries,        │
     │   (triggers + hash chain)    │   │   sync_events, sync_conflicts │
     └──────────────────────────────┘   └──────────────────────────────┘
```

---

## 2. Existing Storage Components & Consumers

| Component | Implementations | Consumers | Cloud vs. Local Placement | Sync Strategy |
|---|---|---|---|---|
| **Incident & Profile Store** | `SQLiteIncidentStore`, `PostgresIncidentStore`, `MongoIncidentStore`, `HybridIncidentStore` | Agents 1, 2, 5, UI API | **Both:** Local SQLite + Atlas (`profiles`, `incidents`, `driver_trips`, `route_cache`, `telemetry`) | Outbox `sync_events` + fast-path sync + LWW/domain merge |
| **Driver & Staff Accounts** | `DriverAccounts`, `StaffAccess`, `MongoAccountStore` | Auth, Dispatcher, Mobile & Web Driver | **Both:** Local SQLite + Atlas (`drivers`) | Outbox `sync_events` + read-through fallback |
| **Resource Lock Manager** | `SQLiteResourceLockManager`, `PostgresResourceLockManager`, `MongoResourceLockManager`, `HybridResourceLockManager` | Agent 5 (Rescue Saga) | **Atlas primary** + local SQLite fallback offline (`resource_locks`) | Cloud-authoritative; offline leases re-checked on reconnect |
| **Saga Checkpointer** | `AsyncSqliteSaver` (`haulowl-rescue-checkpoints.db`) | Agent 5 LangGraph state | **Local SQLite** | Preserved locally for LangGraph checkpointer stability |
| **Audit & Webhook Journal** | `Journal`, `HybridJournal`, `MongoAuditStore` | Phase 5 Observability, `DurableBookingGateway` | **Local SQLite** (`audit` triggers + hash chain) + **Atlas** (`audit_logs`, `webhook_deliveries`) | Append-only `(node_id, sequence)` sync + terminal webhook precedence |
| **Temperature Series** | `MemoryTemperatureStore`, `TimescaleTemperatureStore`, `MongoTemperatureStore`, `HybridTemperatureStore` | Agents 1 & 2 (cargo TTB) | **Both:** Local memory buffer + Atlas (`temperature_readings`) | Outbox `sync_events` + 24h TTL on Atlas |
| **Navigation State** | `MemoryNavigationStore`, `RedisNavigationStore` | Agent 8 (GPS hysteresis) | **Redis / Memory** | Ephemeral high-frequency state (unchanged) |
| **Spatial Registry / POIs / Safety** | `Memory*`, `PostGIS*` | Agents 3, 6, 7, 9 | **In-memory seeded / PostGIS** | Preserved as-is |
| **In-Cab Edge Spool** | `EdgeSpool` (`edge_ticks`, `edge_navigation`) | Offline vehicle telemetry CLI | **Local SQLite** on vehicle | Replayed via `POST /telemetry/batch` |

---

## 3. MongoDB Atlas Collection Schema & Indexes

| Collection | Key Fields | Indexes & Constraints |
|---|---|---|
| `profiles` | `profile_id`, `vehicle_id`, `body_type`, `powertrain`, `delivery_deadline`, `profile`, `created_at`, `updated_at` | Unique `profile_id`; Unique `vehicle_id` |
| `incidents` | `incident_id`, `vehicle_id`, `incident_domain`, `status`, `is_open`, `summary`, `latitude`, `longitude`, `location` (GeoJSON Point), `driver_reports[]`, `fault_codes[]`, `latest_payload{}`, `opened_at`, `updated_at`, `closed_at` | Unique `incident_id`; **Partial Unique** `(vehicle_id, incident_domain)` where `is_open: true`; `(status, updated_at DESC)`; sparse `2dsphere` on `location` |
| `drivers` | `account_type` (`driver`, `trip_access`, `staff`, `staff_session`), `role`, `username`, `salt`, `password_hash`, `session_hash`, `vehicle_id`, `offer_json`, `trip_id`, `secret`, `expires_at` | Partial unique `(account_type, role, username)`; sparse unique `session_hash`; sparse unique `trip_id`; **TTL (`0s`)** on `expires_at` for `staff_session` |
| `driver_trips` | `trip_id`, `vehicle_id`, `route_id`, `status`, `trip`, `assigned_at`, `updated_at` | Unique `trip_id`; `(vehicle_id, status, updated_at DESC)` |
| `route_cache` | `vehicle_id`, `route_json`, `updated_at` | Unique `vehicle_id` |
| `telemetry` | `vehicle_id`, `telemetry_json`, `location` (GeoJSON Point), `updated_at` | Unique `vehicle_id`; sparse `2dsphere` on `location` |
| `temperature_readings` | `vehicle_id`, `profile_id`, `observed_at`, `temp_c` | Unique `(vehicle_id, profile_id, observed_at)`; **TTL (`86400s`)** on `observed_at` |
| `resource_locks` | `lock_id`, `provider_resource_id`, `incident_id`, `owner_token`, `window_start`, `window_end`, `expires_at` | Unique `lock_id`; `(provider_resource_id, window_start, window_end, expires_at)`; **TTL (`0s`)** on `expires_at` |
| `audit_logs` | `node_id`, `sequence`, `previous`, `digest`, `entry`, `synced_at` | Unique `(node_id, sequence)`; Unique `digest` |
| `webhook_deliveries` | `booking_id`, `operation`, `resource_id`, `attempts`, `state`, `last_error`, `updated_at` | Unique `(booking_id, operation)`; `(state, updated_at DESC)` |
| `sync_events` | `event_id`, `entity_type`, `entity_id`, `operation`, `source_node`, `applied_at` | Unique `event_id`; **TTL (`2592000s` / 30 days)** on `applied_at` |
| `sync_conflicts` | `conflict_id`, `event_id`, `entity_type`, `entity_id`, `resolution`, `local_snapshot`, `cloud_snapshot`, `detected_at` | Unique `conflict_id`; `(entity_type, detected_at DESC)` |

---

## 4. Behavior Across Network & Failure Scenarios

1. **Internet is available:**
   - Every write commits locally to SQLite, records an outbox `sync_events` row, and immediately fast-syncs to MongoDB Atlas (plus background periodic sync every `HAULOWL_SYNC_INTERVAL_SECONDS`).
   - Resource locks acquire directly on Atlas (using replica-set transactions when available).
   - `GET /api/dispatcher/storage-status` reports `atlas_connected: true` and `pending_count: 0`.

2. **Internet is disconnected:**
   - Connectivity errors are caught cleanly without crashing APIs or blocking any of the 9 agents.
   - Reads and writes continue against local SQLite (`SQLiteIncidentStore`, `SQLiteResourceLockManager`, `Journal`).
   - Pending mutations accumulate durably in SQLite `sync_events` (`PENDING` / `FAILED`) and are **never discarded**.

3. **Internet is restored:**
   - The background `SyncWorker` (or manual `POST /api/dispatcher/sync`) detects Atlas via `ping()` and drains `sync_events` in FIFO order in batches (`HAULOWL_SYNC_BATCH_SIZE`).
   - Cloud `AtlasSyncLedger` (`sync_events`) verifies each `event_id` for idempotency so retries never create duplicate records.
   - Local outbox marks events `SYNCED` and updates `last_successful_sync`.

4. **Atlas is temporarily unavailable (DNS, auth, timeout, maintenance):**
   - Treated identically to disconnected mode: startup never aborts if Atlas is unreachable, error messages are sanitized (`redact_mongo_uri` / `sanitize_mongo_error`), and failed sync attempts apply bounded exponential backoff (`2s -> 4s -> 8s -> ... -> 300s`).

5. **A synchronization conflict occurs:**
   - **Incidents:** Closed incidents in Atlas (`closed_at >= client_timestamp`) stay closed (`cloud_closed_preserved`); concurrent open incidents in the same `(vehicle_id, incident_domain)` merge `driver_reports`, `fault_codes`, and newest payload (`merged_into_cloud_open_incident`).
   - **Profiles / Trips / Caches:** Last-writer-wins by timestamp (`cloud_newer_lww`), while preserving `ProfileOwnershipConflict` (`cloud_profile_ownership_preserved`).
   - **Resource Locks:** Atlas is authoritative. If an offline fallback lock overlaps an active cloud lock on reconnect, `cloud_lock_authoritative_conflict` is recorded in `sync_conflicts` rather than double-booking.
   - **Audit & Webhooks:** Audit entries are keyed by `(node_id, sequence)` so local chains never fork; webhook deliveries preserve terminal states (`delivered`, `reconciled`).

---

## 5. Setup, Backup, Migration & Troubleshooting

### MongoDB Atlas Setup
1. Create a cluster in MongoDB Atlas and add a Database Access user with read/write permissions on `haulowl`.
2. Add your application server / developer IP in **Network Access**.
3. Copy `.env.example` to `.env` (never commit `.env`) and configure:
   ```env
   HAULOWL_STORAGE_BACKEND=mongodb
   HAULOWL_MONGODB_URI=mongodb+srv://<db_username>:<db_password>@<cluster-host>/
   HAULOWL_MONGODB_DATABASE=haulowl
   ```

### Backup Before Migration
Always copy your existing SQLite files before running the migration:
```powershell
Copy-Item haulowl.db haulowl.db.bak
Copy-Item haulowl-audit.db haulowl-audit.db.bak
Copy-Item haulowl-rescue-locks.db haulowl-rescue-locks.db.bak
```

### Migrating Existing SQLite Records
```powershell
# Preview detected SQLite files and counts without writing to Atlas:
uv run --env-file .env --locked --extra mongodb python -m haulowl.infra.migrate_sqlite_to_mongodb --dry-run

# Run idempotent migration (safe to rerun; never deletes SQLite files):
uv run --env-file .env --locked --extra mongodb python -m haulowl.infra.migrate_sqlite_to_mongodb
```
Add `--include-caches` only if you also want transient `route_cache` and `telemetry` snapshots migrated.

### Troubleshooting
- **`ConfigurationError: The DNS query name does not exist`**: Verify `HAULOWL_MONGODB_URI` uses your real Atlas cluster hostname (not `cluster0.example.mongodb.net`) and that outbound DNS/port `27017` is not blocked by a campus/corporate firewall.
- **`ServerSelectionTimeoutError` / `Atlas unreachable`**: Check Atlas **Network Access** IP allowlist and credentials; HaulOwl continues operating safely on local SQLite until Atlas is reachable.
- **`redis.exceptions.TimeoutError` on startup**: Comment out `HAULOWL_REDIS_URL` in `.env` if Redis is not running locally (`MemoryNavigationStore` is used automatically).
