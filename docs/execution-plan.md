# HaulOwl — Phase-by-Phase Execution Plan (Build & Test Guide)

> **Baseline:** This plan starts from the greenfield repository containing the architectural specification in [project-documentation.md](file:///d:/Projects/haulowl/docs/project-documentation.md). Each phase delivers a **buildable, independently testable vertical slice** for the v1 truck profiles (**Diesel Dry Van**, **Diesel Refrigerated Box Truck**, and **Battery Electric Truck**), progressing from shared state contracts to Loop A (Agents 1–5), Loop B (Agents 6–9), cross-loop coupling, and end-to-end hardening.

---

## Phase Overview & Build Sequence

```mermaid
flowchart LR
    P0["Phase 0<br/>Core Schemas, Infra<br/>& Profile Layer"] --> P1["Phase 1<br/>Loop A Detection & Risk<br/>(Agents 1 & 2)"]
    P1 --> P2["Phase 2<br/>Loop A Rescue Pipeline<br/>(Agents 3, 4 & 5)"]
    P0 --> P3["Phase 3<br/>Loop B Energy & Stops<br/>(Agents 6 & 7)"]
    P3 --> P4["Phase 4<br/>Loop B Guidance, Safety<br/>& Loop B→A Bridge (8 & 9)"]
    P2 --> P5["Phase 5<br/>E2E Corridor Simulation,<br/>Chaos & Hardening"]
    P4 --> P5
```

---

## Phase 0: Core Foundation, Schemas & Infrastructure Backbone

### 1. Objective & Scope
Establish the shared data contracts, multi-profile configuration layer, database/locking infrastructure, and deterministic project skeleton so every agent reads/writes strongly typed state rather than ad-hoc JSON.

### 2. Detailed Process & Workflow
1. **Profile Initialization Workflow:**
   - Before any trip starts, the Dispatch/Trip service registers a `VehicleShipmentProfile` containing:
     - `body_type` (`DRY_VAN`, `REEFER`, etc.)
     - `powertrain` (`DIESEL`, `BEV`, etc.)
     - `cargo` (freight class, optional thermal/hazmat thresholds, value/theft sensitivity)
     - `dimensions_weight` (height, length, width, axle load, loaded GVW)
     - `delivery_deadline` & `safety_reserve` (minimum EV SoC/range or fuel buffer)
2. **State & Locking Topology:**
   - **PostgreSQL + PostGIS:** Stores vehicle profiles, vendor/facility spatial registries, incident dossiers (keyed by `(vehicle_id, incident_domain)`), and recovery workstream records.
   - **TimescaleDB:** Stores high-frequency time-series telemetry (GPS, fuel/SoC, cargo temperatures).
   - **Redis:** Holds short-lived distributed locks for atomic provider reservations (`(provider_resource_id, time_window)`) and map-matching hysteresis buffers.
   - **Event Bus (Kafka / Redis Streams):** Transports typed domain events (`TelemetryTick`, `DriverReport`, `IncidentOpened`, `RiskUpdated`, `PlanApproved`, `BookingFailed`).

### 3. How to Build
1. **Initialize Repository Structure:**
   - `src/haulowl/schemas/` — Pydantic v2 models for `VehicleShipmentProfile`, `IncidentRecord` (with `incident_domain` enum: `MECHANICAL_BREAKDOWN`, `ENERGY_RANGE_RISK`, `CARGO_THERMAL_FAULT`, `SECURITY_TAMPER`), `RiskAssessment`, `CandidateResource`, `RecoveryPlan`, `NoFeasiblePlan`, and `ExecutionSaga`.
   - `src/haulowl/infra/` — Docker Compose stack (PostgreSQL + PostGIS, TimescaleDB, Redis, event broker) and SQL/Alembic migrations.
   - `src/haulowl/simulators/` — Configurable synthetic truck telemetry & driver voice-transcript generator for v1 profiles.
2. **Implement Profile Policy Resolver:**
   - Write a pure-Python `ProfilePolicy` helper that tells downstream agents which telemetry streams are mandatory vs. optional, which risk rules apply, and which physical/powertrain filters are active.
3. **Implement Atomic Lock Helper:**
   - Build a transactional reservation primitive (`acquire_resource_lock` / `release_resource_lock`) backed by PostgreSQL unique constraints + Redis TTL leases.

### 4. How to Test
- **Schema & Profile Unit Tests (`pytest`):**
  - Validate that a Diesel Dry Van profile initializes without requiring cargo sensor thresholds, a Reefer profile enforces temperature bounds, and a BEV profile enforces charger connector + safety reserve parameters.
- **Concurrency & Lock Atomicity Tests:**
  - Spawn two parallel async tasks attempting to reserve the same `(tow_truck_id, time_window)` simultaneously; assert exactly **one** succeeds and the second receives a lock-conflict error.
- **Composite Incident Key Test:**
  - Insert an open `MECHANICAL_BREAKDOWN` and an open `CARGO_THERMAL_FAULT` for the same `vehicle_id`; assert both exist independently without overwriting each other.

---

## Phase 1: Loop A Detection & Urgency Scoring (Agents 1 & 2)

See [Phase 1 setup and verification](phase1.md) for the shipped API, policy settings,
replay commands and external service verification.

### 1. Objective & Scope
Build the real-time **Vehicle Monitoring Agent (Agent 1)** and **Risk Assessment Agent (Agent 2)** so incoming telemetry and multilingual driver reports open deduplicated incident dossiers and continuously compute profile-specific urgency scores.

### 2. Detailed Process & Workflow
```text
[GPS / CAN / BMS / Cargo Sensors] ──┐
                                    ▼
[Driver Voice (Tamil/EN) -> ASR] ─► Agent 1 (Profile Filter + (vehicle_id, domain) Correlation)
                                    │
                                    │ emits IncidentOpened / IncidentUpdated
                                    ▼
                                    Agent 2 (Scenario Matcher)
                                    ├── Breakdown -> SLA Slack + Roadside Hazard Score
                                    ├── BEV Range Drop -> Charger Reachability vs. Reserve
                                    └── Cargo Sensor -> ΔT/Δt Thermal Slope & Time-to-Breach
                                    │
                                    ▼
                            [RiskAssessment Event -> Dispatcher Alert / Agent 3]
```

1. **Agent 1 Processing Workflow:**
   - Ingests `TelemetryTick` and `DriverReport` events.
   - Transcribes regional driver voice input (e.g., Tamil → structured English/intent payload via ASR + NLU).
   - Queries open incidents by **`(vehicle_id, incident_domain)`**. Updates existing matching incident or opens a new `IncidentRecord`.
   - Applies degraded-telemetry fallback: if CAN/cargo sensors are absent or offline, opens/updates the case from driver report + last-known GPS.
2. **Agent 2 Processing Workflow:**
   - Consumes `IncidentOpened` / `IncidentUpdated`.
   - Selects the active risk evaluator(s) from the incident domain & profile:
     - **Mechanical/Roadside Breakdown:** Evaluates immobilization + location hazard + delivery deadline slack.
     - **BEV Range Drop:** Queries corridor compatible chargers, checks `remaining_range - distance_to_charger >= configured_reserve`, and escalates if stranding risk is detected.
     - **Cargo Threshold Exposure:** Queries TimescaleDB for the last 15–60 min temperature series, computes $\Delta T / \Delta t$, and estimates **Time-to-Threshold Breach (TTB)**.
   - Emits `RiskAssessment` (`LOW`, `MEDIUM`, `HIGH`, `URGENT`) on every state change.

### 3. How to Build
1. **Build Ingestion & ASR Adapter:**
   - Create FastAPI/MQTT ingestion endpoints for telemetry ticks and audio/text driver reports; integrate Whisper/IndicASR (with mock transcript fixtures for automated tests).
2. **Implement Agent 1 Service:**
   - Implement profile-driven anomaly rules (zero-speed anomaly, DTC fault trigger, BMS range-drop trigger, reefer temp alarm) and `(vehicle_id, incident_domain)` upsert logic in PostgreSQL.
3. **Implement Agent 2 Service:**
   - Build three deterministic scoring modules in Python/SciPy (`sla_breakdown_scorer.py`, `bev_reachability_scorer.py`, `cargo_ttb_scorer.py`) orchestrated by the Agent 2 LangGraph node.
   - Add a lightweight corridor charger lookup stub (later shared with Agent 6 in Phase 3).

### 4. How to Test
- **Scenario 1 — Diesel Dry Van Breakdown (Dindigul):**
  - Replay GPS stop + engine DTC + voice report *"The engine won't restart"* with no cargo sensors attached. Verify Agent 1 opens `MECHANICAL_BREAKDOWN` and Agent 2 scores urgency from immobilization + tight delivery deadline.
- **Scenario 2 — Electric Truck Range Drop:**
  - Replay BEV telemetry showing SoC/estimated range dropping below `distance_to_next_compatible_charger + safety_reserve`. Verify Agent 1 records SoC/range/GPS and Agent 2 escalates to `URGENT` stranding risk.
- **Scenario 3 — Refrigerated Cooling Loss:**
  - Stream temperature readings `-19°C -> -18°C -> -17°C` against configured limit `-15°C`. Verify Agent 2 calculates positive thermal slope, computes TTB, and upgrades priority as readings rise.
- **Concurrent Dual-Incident Test:**
  - On one reefer truck, trigger an engine breakdown *and* a separate door-tamper/cargo-security report within 2 minutes. Assert **two distinct `incident_id` records** stay open and are scored independently.
- **Telemetry Blackout Test:**
  - Drop CAN and cargo sensors completely and send only a voice report + cached GPS. Assert Agent 1 still opens a valid case without crashing.

---

## Phase 2: Loop A Discovery, Optimization & Closed-Loop Rescue (Agents 3, 4 & 5)

See [Phase 2 setup and verification](phase2.md) for registry setup, dispatcher and gateway contracts, and acceptance tests.

### 1. Objective & Scope
Complete the end-to-end breakdown recovery pipeline: **Resource Discovery (Agent 3)**, **Alternative Logistics (Agent 4)**, **Dispatcher HITL Approval**, and **Rescue Coordination (Agent 5)** with atomic reservations, cancellation replanning, and workflow-accurate closure.

### 2. Detailed Process & Workflow
```text
Agent 2 (RiskAssessment) ──► Agent 3 (PostGIS + Truck ETA + Hard Compatibility Filter)
                                    │
                                    ▼ (Feasible Option Catalog)
                             Agent 4 (OR-Tools Multi-Incident Optimizer + Validator)
                                    ├── Validated Plan(s) ──► Dispatcher HITL Approval
                                    └── No Valid Plan     ──► NO_FEASIBLE_PLAN Escalation
                                                                    │
                                    ┌───────────────────────────────┘ (Approved Plan)
                                    ▼
                             Agent 5 (Saga Coordinator)
                             1. Atomic Lock (provider_id, window)
                             2. Dispatch Booking (Webhook/WhatsApp/IVR)
                             3. Cancellation/Timeout? -> Release Lock -> Loop to Agent 3 & 4
                             4. Profile-Specific Closure:
                                ├── Roadside Repair -> Repair Done + GPS Trip Resumed -> CLOSED
                                ├── Tow-Only -> Tow Pickup + Drop-off + Load Handoff -> CLOSED
                                └── Tow & Transfer -> Cargo ePOD/Delivery AND Tow Drop-off -> CLOSED
```

### 3. How to Build
1. **Seed Corridor Registry & Routing Matrix (Agent 3):**
   - Populate PostGIS with realistic mechanics, GVW-rated tow trucks (flatbed & underlift), replacement trucks (dry van & reefer), mobile EV chargers, and cold-storage/cross-dock warehouses along the Dindigul–Madurai corridor.
   - Connect a truck-aware routing matrix (Valhalla/OSRM/HERE or mock distance-time service) enforcing height/weight/GVW and EV towing compatibility.
2. **Implement Agent 4 Optimizer & Validator:**
   - Model multi-incident resource contention in **Google OR-Tools (CP-SAT / MILP)** so scarce resources are allocated globally across all active incidents.
   - Implement conditional plan validation:
     - Apply $\text{ETA}_{\text{arrival}} + \text{Duration}_{\text{transfer}} < \text{Time-to-Breach}_{\text{cargo}}$ **only** when the incident profile has a cargo threshold.
     - Otherwise validate against tow capacity, EV compatibility, provider hours, and delivery deadline slack.
   - Implement explicit `NO_FEASIBLE_PLAN` output builder summarizing violated constraints and ranked mitigation options.
3. **Build Dispatcher Approval API & Agent 5 Saga Engine:**
   - Expose REST/WebSocket endpoints for dispatcher plan inspection and approval (`POST /incidents/{id}/approve-plan`).
   - Implement Agent 5 using LangGraph Checkpointer or Temporal: acquire atomic Redis/PostgreSQL locks before external booking calls; run an acceptance timeout watchdog; on cancellation/delay, release locks and invoke Agents 3 & 4 automatically; enforce workflow-specific closure state machines.

### 4. How to Test
- **Multi-Incident Contention Test:**
  - Trigger two concurrent reefer breakdowns competing for **one** available refrigerated replacement truck. Assert Agent 4 assigns the replacement truck to the tighter thermal/SLA incident and routes the second load via transfer van to cold storage.
- **Dry Van Roadside Repair vs. Tow Validation:**
  - Verify Agent 4 skips thermal TTB checks for a dry van with general freight, validates mechanic ETA against delivery deadline, and Agent 5 closes the case as soon as repair completion + GPS movement resumption are verified.
- **Tow-and-Transfer Dual-Workstream Closure Test:**
  - Confirm cargo ePOD/delivery *without* tow drop-off keeps the case open; confirm tow drop-off *without* cargo delivery keeps the case open; verify closure triggers only when **both** workstreams succeed.
- **No-Feasible-Plan Test:**
  - Mark all compatible GVW/EV tow units unavailable or beyond deadline; assert Agent 4 returns `NO_FEASIBLE_PLAN` with bottleneck diagnostics instead of an invalid assignment.
- **Atomic Double-Booking & Cancellation Replan Test:**
  - Dispatch two plans referencing the same tow truck concurrently; verify one acquires the lock and the other replans cleanly. Simulate a provider cancellation webhook mid-booking and verify Agent 5 releases the lock, re-invokes Agents 3 & 4, and books the approved backup.

---

## Phase 3: Loop B Driver Co-Pilot — Fuel, Charging & Stop Optimization (Agents 6 & 7)

See the [Phase 3 implementation guide](phase3.md) for trip inputs, corridor data, speech, and the confirmed-waypoints contract.

### 1. Objective & Scope
Build the conversational, multilingual driver stop-planning workflow (**Fuel & Charging Agent** + **Food & Rest Agent**) supporting Tamil/English voice requests, powertrain-specific energy reachability, review-pattern analysis, and split-stop decoupling when fuel/charge is low.

### 2. Detailed Process & Workflow
1. **Voice Request / Low-Range Trigger:**
   - Driver speaks in Tamil (e.g., asking for diesel/charging + lunch) or BMS/fuel sensor crosses a low-range threshold.
   - ASR + NLU extracts intent (`fuel_or_charge + food_rest`), dietary preferences, and rest requirements.
2. **Agent 6 Workflow:**
   - Reads current fuel/SoC and calculates `safe_reach = remaining_range - configured_reserve`.
   - Filters corridor stations by powertrain (`diesel high-flow` vs. `CCS2/MCS EV charger`), canopy/turning clearance for truck dimensions, and opening hours at projected ETA.
   - Passes the top $K$ reachable candidates (with remaining range at arrival and detour cost) to Agent 7.
3. **Agent 7 Workflow:**
   - Queries restaurants/dhabas and verified truck-parking facilities near each candidate station.
   - Runs NLP review-pattern analysis on *recent* reviews to detect recurring hygiene, safety, or parking complaints.
   - Scores `(Energy Stop, Food/Rest Stop)` pairs:
     - If the best pair is reachable on current fuel/SoC, recommends it directly.
     - If range is too low to reach the better food/rest stop, constructs a **split recommendation**: refuel/top-up at Stop 1, then proceed to Stop 2 for food and verified parking.
   - Generates a concise explanation in the driver's language (Tamil/English TTS + UI card) and awaits driver confirmation before passing waypoints to Agent 8.

### 3. How to Build
1. **Corridor POI & Charging/Fuel Service:**
   - Build geospatial corridor queries (PostGIS buffer along route polyline) over seeded/API fuel bunks, OCPI EV chargers, restaurants, and truck parking sites.
2. **Review Pattern Analyzer:**
   - Implement a lightweight structured review scorer (combining recency weighting + LLM/classifier complaint extraction for cleanliness, parking verification, and safety).
3. **Joint Optimizer & Multilingual Voice Endpoint:**
   - Implement deterministic pair scoring + split-stop logic in Python, wrapped with an LLM explanation formatter and Tamil STT/TTS integration.

### 4. How to Test
- **Tamil Diesel + Lunch Scenario:**
  - Feed a Tamil audio/text query requesting diesel and lunch. Verify Agent 6 passes 2 reachable bunks to Agent 7; mock recent cleanliness complaints and unverified parking at Bunk 1's adjacent hotel; assert Agent 7 ranks Bunk 2 higher with a clear explanation.
- **Low-Fuel Decoupling Test:**
  - Repeat the above with remaining range enough to reach Bunk 1 (`18 km`) but *not* Bunk 2 (`45 km`). Verify Agent 7 outputs a two-step plan: refuel at Bunk 1, then eat/rest at Stop 2.
- **BEV Charger Filtering Test:**
  - Run the workflow with a BEV truck profile; verify diesel bunks are excluded, low-kW/incompatible connectors are filtered out, and canopy/length-incompatible stations are rejected.

---

## Phase 4: Loop B Navigation, Safety Intelligence & Cross-Loop Bridge (Agents 8 & 9)

See the [Phase 4 implementation guide](phase4.md) for GPS, routing, safety feeds, driver confirmation, and fleet escalation.

### 1. Objective & Scope
Build **Route Guidance (Agent 8)**, **Route Safety Alert (Agent 9)**, driver confirmation gates, and the **Loop B → Loop A escalation hook** so navigation delays or severe energy/safety threats feed back into fleet risk assessment.

### 2. Detailed Process & Workflow
1. **Agent 8 (Map-Matching & Hysteresis Guidance):**
   - Ingests GPS + heading every 2–5 seconds and map-matches to the assigned corridor (Valhalla Meili / OSRM Match).
   - **Deviation Confirmation State Machine:** Requires $N$ consecutive off-corridor updates (e.g., 3 updates over 15 seconds with heading divergence $> 35^\circ$) before confirming deviation—eliminating flyover/service-road GPS jitter false alarms.
   - On confirmed deviation: computes a truck-legal return path (honoring height, weight, length, hazmat restrictions) and plays a short Tamil voice alert offering guidance back.
2. **Agent 9 (Corridor Safety Scanner):**
   - Periodically scans the forward route and planned short/overnight stops against cargo-theft reports, crash blackspots, and live traffic incidents.
   - Weights cargo-theft alerts heavily for **overnight stops** and high-value/sensitive cargo profiles.
   - Issues a brief voice warning; if a planned stop is compromised, triggers **Agent 7** to locate staffed/secure parking farther ahead; sends the new route to **Agent 8** *only* after driver confirmation.
3. **Cross-Loop Escalation (Loop B → Loop A):**
   - If live traffic closures (Agent 9), unapproved route deviations (Agent 8), or inability to reach any charger/fuel station (Agent 6) create a severe SLA breach or stranding threat, emits an event to **Agent 2 (Risk Assessment)** so dispatchers are alerted proactively.

### 3. How to Build
1. **Map-Matching & Hysteresis Engine:**
   - Integrate Valhalla/OSRM truck routing & map-matching; store per-trip sliding GPS window in Redis to compute lateral offset and heading divergence.
2. **Safety Feed Aggregator & Trigger Pipeline:**
   - Build spatial-temporal query tools over mock/live traffic incidents, historical crash polygons, and cargo-theft reports with alert cooldown/deduplication (to prevent driver alert fatigue).
3. **Voice Confirmation Loop & Escalation Bridge:**
   - Wire driver yes/no confirmation intents to Agent 8 waypoint updates and connect Loop B threshold alerts into the Agent 2 event bus.

### 4. How to Test
- **GPS Jitter vs. Real Deviation (Madurai Route):**
  - Inject 1–2 noisy GPS points parallel to the highway → assert **no** voice alert fires.
  - Inject 4 successive GPS updates taking an exit away from Madurai → assert deviation is confirmed, a concise Tamil voice alert is generated, and the suggested return route avoids a low-bridge/weight-restricted shortcut.
- **Overnight Cargo-Theft Relocation Test:**
  - Place a recent cargo-theft report near the truck's planned overnight rest stop. Verify Agent 9 alerts the driver, invokes Agent 7 to return staffed truck parking farther ahead, and updates Agent 8's route *only* when the driver confirms `"Yes"` (and leaves route unchanged when `"No"`).
- **Cross-Loop Escalation Test:**
  - Inject a major highway closure ahead via Agent 9 causing a projected 4-hour delay on a tight-SLA shipment; verify Agent 2 receives the escalation and updates dispatcher risk priority.

---

## Phase 5: End-to-End Integration, Chaos Testing & Production Hardening

See the [Phase 5 verification guide](phase5.md) for the fleet runner, fault-injection suite, edge client, and observability stack.

### 1. Objective & Scope
Validate the complete 9-agent system under realistic multi-truck corridor loads, network dead zones, concurrent failures, and strict safety/guardrail constraints before pilot deployment.

### 2. Detailed Process & Workflow
1. **Full-Fleet Digital Twin Simulation:**
   - Run simultaneous trips along a simulated highway corridor (e.g., Chennai–Dindigul–Madurai) mixing Diesel Dry Vans, Diesel Reefers, and BEVs.
2. **Deterministic Guardrail Enforcement:**
   - Audit all agent outputs to guarantee LLMs only handle voice intent parsing, orchestration, and driver/dispatcher explanations—while **all** ETAs, GVW/height limits, TTB math, range checks, OR-Tools allocations, and atomic bookings come strictly from deterministic tools.
3. **Offline & Dead-Zone Resilience:**
   - Buffer telemetry on edge/client during cellular drop and flush cleanly on reconnect; cache active route corridor and deviation geometry locally for Agent 8.
4. **Observability & Audit Trail:**
   - Instrument every agent handoff, tool call, lock acquisition, and HITL decision with OpenTelemetry trace IDs and immutable audit logs.

### 3. How to Build
1. **E2E Scenario Runner:** Automated Python harness driving full multi-agent flows over Docker Compose.
2. **Telemetry & Tracing Stack:** OpenTelemetry + Prometheus + Grafana dashboards tracking latency budgets (Loop B voice/GPS response < 1.5–2s; Loop A risk-to-plan < 10s), booking success rates, and false-alert rates.
3. **Resilience Controls:** Dead-letter queues for failed webhooks, circuit breakers around external traffic/POI/charging APIs, and graceful fallback providers.

### 4. Final Verification & Acceptance Suite
- **Full Regression Pack (All 6 Core Scenarios + Edge Cases):**
  1. Diesel dry van breakdown near Dindigul → roadside repair → trip resumption closure.
  2. BEV range drop → charger reachability escalation → reroute or flatbed tow recovery.
  3. Reefer cooling loss (−19°C → −17°C vs. −15°C limit) + dual-reefer contention → primary provider cancellation → atomic backup booking → dual-workstream closure.
  4. Concurrent breakdown + cargo/security incident on the same truck without overwriting cases.
  5. Tamil diesel + lunch query → low-fuel split-stop decoupling + transparent explanation.
  6. Madurai exit deviation + overnight cargo-theft alert → staffed-parking relocation on driver confirmation.
- **Chaos & Fault-Injection Tests:**
  - Simulate 30-second cellular blackout mid-trip, simultaneous double-booking race conditions, and external traffic API timeout; verify zero double-bookings, zero crashed workflows, and clean recovery on reconnect.
