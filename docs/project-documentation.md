# HaulOwl — Multi-Agent AI System Documentation

> **Scope & Status:** Architectural and functional specification for the **HaulOwl** 9-agent truck logistics and driver co-pilot platform. Because this repository is currently a greenfield project, the tools, APIs, and ingestion pipelines documented below represent the **target implementation stack** mapped to the 9 specified agents.

---

## 1. Project Overview & Scope

**HaulOwl** is an agentic AI platform **designed to support multiple commercial truck classes through configurable profiles**. Rather than hardcoding workflows for a single vehicle type, HaulOwl initializes a shared **Vehicle & Shipment Profile** (`Body Type`, `Powertrain`, `Cargo`, and `Dimensions & Weight`) for every trip and carries that profile-driven logic end-to-end—from detection and risk assessment through resource discovery, recovery plan validation, provider booking, and case closure.

### Release Scope: First Release vs. Future Integrations

- **Planned for First Release (v1) — Core Truck Profiles:**
  - **Diesel Dry Van:** Enclosed general-freight box trucks monitored via GPS, available engine/OBD/J1939 diagnostics, and driver voice/text reports (no cargo sensors required).
  - **Diesel Refrigerated Box Truck (Reefer):** Temperature-controlled trucks monitored via GPS, engine diagnostics, refrigeration unit fault alarms, and compartment temperature telemetry against configured shipment limits.
  - **Battery Electric (BEV) Truck:** Electric commercial trucks monitored via Battery Management System (BMS) State of Charge (SoC), estimated remaining range, motor/battery fault codes, and compatible high-power charger reachability against a configured safety reserve.
- **Planned for Future Integrations:**
  - **Additional Body & Cargo Profiles:** Flatbeds (load-securement/oversize permits), tankers & hazmat carriers (tank pressure/valve telemetry, ADR/PESO route bans), container chassis (20ft/40ft twist-lock & port workflows), and tippers/dumpers.
  - **Additional Powertrains:** CNG, LNG, hybrid, and hydrogen fuel-cell trucks.
- **Graceful Telemetry Handling:** Across all supported profiles, if optional sensors or CAN diagnostics are absent or temporarily offline, agents fall back cleanly to available GPS fixes and driver voice/text reports.

The system is organized into two real-time operational loops connected through shared state and human-in-the-loop (HITL) approval gates:

1. **Loop A — Incident & Breakdown Recovery (Agents 1–5):** Event-driven orchestration serving dispatchers, fleet managers, and stranded drivers. Detects faults, scores urgency, discovers compatible recovery assets, optimizes scarce resources across concurrent breakdowns, and executes bookings with closed-loop replanning.
2. **Loop B — Real-Time Driver Co-Pilot & Route Intelligence (Agents 6–9):** Conversational and telemetry-driven assistance for active trips. Combines multilingual voice interaction (e.g., Tamil), fuel/charging reachability, joint food-and-rest ranking, truck-legal route guidance, and proactive safety alerting.

### Global Configuration Matrix (Applies to All 9 Agents)

Every truck trip initializes a shared **Vehicle & Shipment Profile** that acts as a constraint layer across the system:

| User-Selected Parameter | Example Values | How It Changes Agent Behavior |
|---|---|---|
| **Body Type** | Refrigerated box truck, dry van, flatbed, tanker, container chassis, tipper | **Agent 1** selects relevant cargo/body sensors (e.g., reefer unit vs. tank pressure). **Agent 3** filters replacement trucks and storage for body compatibility. **Agent 4** validates cross-docking feasibility. **Agents 6/7** check bay length and turning clearance. |
| **Powertrain** | Diesel, Battery Electric (BEV), CNG/LNG, Hybrid, Hydrogen | **Agent 1** monitors battery SoC/thermal faults or engine/DEF diagnostics. **Agent 3** requires EV-certified mechanics and flatbed/compatible towing. **Agent 6** switches between high-flow diesel bunks and compatible high-power truck chargers (CCS2/MCS). |
| **Cargo** | Frozen food, pharmaceuticals, hazmat, livestock, steel coils, general freight | **Agent 2** applies configured thresholds (e.g., max −15°C) and decay-rate urgency models. **Agents 3 & 4** enforce temperature/hazmat certifications on transfers and storage. **Agent 8** blocks hazmat-restricted routes. **Agent 9** weights cargo-theft risk higher for high-value/vulnerable loads. |
| **Vehicle Dimensions & Weight** | Height, length, width, axle weight, loaded Gross Vehicle Weight (GVW) | **Agent 3** verifies tow truck GVW/axle rating. **Agents 6 & 7** verify station canopy height and multi-axle truck parking slots. **Agent 8** enforces low-bridge, culvert, weight-limit, and urban truck-ban restrictions. |

### Multi-Truck Incident Handling Matrix (Agents 1 & 2 Across Fleet Types)

| Truck & Incident Scenario | Vehicle Monitoring Agent (Agent 1) | Risk Assessment Agent (Agent 2) |
|---|---|---|
| **Diesel dry van breaks down near Dindigul** | Opens a breakdown case from the driver's voice report and available GPS and engine fault data (no cargo sensors needed). | Uses the driver's reported situation, immobilization state, and delivery deadline to decide how urgently to dispatch roadside or tow help. |
| **Electric truck's estimated range drops** | Records the battery SoC reading, estimated remaining range, BMS alerts, and current GPS location. | Checks whether a compatible charger is reachable with the configured safety reserve and escalates priority if the truck risks becoming stranded. |
| **Refrigerated truck loses cooling** | Records the refrigeration unit fault, available cargo compartment temperature readings, GPS, and any driver report. | Compares live readings against the shipment's configured temperature limit and updates recovery priority as readings arrive. |
| **Flatbed / Tanker / Hazmat incident** *(future integration)* | Records GPS, engine/chassis faults, driver report, and any fitted load/tank pressure or valve sensors. | Evaluates roadside/environmental hazard, load-securement or containment risk, and delivery deadline urgency. |

---

## 2. End-to-End Architecture Diagram

```mermaid
flowchart TB
    Profile["Vehicle & Shipment Profile<br/>(Body Type | Powertrain | Cargo | Dimensions & Weight)"]

    subgraph LoopA["Loop A: Breakdown & Recovery (Event-Driven / Multi-Incident)"]
        A1["1. Vehicle Monitoring Agent"]
        A2["2. Risk Assessment Agent"]
        A3["3. Resource Discovery Agent"]
        A4["4. Alternative Logistics Agent"]
        HITL_D{{"Dispatcher Approval"}}
        A5["5. Rescue Coordination Agent"]

        A1 -->|"Incident Record"| A2
        A2 -->|"Priority & Safe Window"| A3
        A3 -->|"Feasible Options (ETA, Cost)"| A4
        A4 -->|"Optimal Allocation Plan"| HITL_D
        HITL_D -->|"Approved"| A5
        A5 -->|"Cancellation / Delay -> Replan"| A3
    end

    subgraph LoopB["Loop B: Driver Co-Pilot & Route Intelligence (Real-Time)"]
        A6["6. Fuel & Charging Agent"]
        A7["7. Food & Rest Agent"]
        A9["9. Route Safety Alert Agent"]
        A8["8. Route Guidance Agent"]
        HITL_Dr{{"Driver Voice Confirmation"}}

        A6 -->|"Reachable Energy Stops"| A7
        A9 -->|"Theft / Crash / Traffic Alert"| A7
        A9 -->|"Hazard Alert"| A8
        A7 -->|"Chosen Stop Combo"| HITL_Dr
        HITL_Dr -->|"Confirmed"| A8
    end

    Profile --> LoopA
    Profile --> LoopB
    LoopB -.->|"Critical Range / Severe Delay Escalation"| A2
```

---

## 3. Detailed Agent Specifications

---

### Agent 1: Vehicle Monitoring Agent

The [Phase 1 implementation guide](phase1.md) lists the normalized sensor fields,
ingestion endpoints and driver report fallback used by the current runtime.

> **Scope:** Supports the configured truck profiles (v1: diesel dry van, diesel reefer, BEV; extensible to future truck classes). Cargo telemetry is monitored when present on the profile, powertrain monitors adapt to diesel vs. EV, and breakdown cases can always be opened from driver reports + GPS alone.

#### Inputs Required
- **Live GPS / GNSS Stream:** Latitude, longitude, speed, heading, ignition status, timestamp.
- **Vehicle & Powertrain Diagnostics (OBD-II / J1939 CAN Bus / BMS):** Engine fault codes (DTCs), coolant/oil/DEF alerts, fuel level (diesel/CNG), or Battery Management System (BMS) State of Charge (SoC), estimated remaining range, and inverter/HV battery faults (for electric trucks).
- **Optional Cargo & Body Sensors (Profile-Dependent):** Compartment temperature(s) and reefer unit faults (refrigerated trucks), tank pressure/valve/leak sensors (tankers), or door-open/seal/load-shift sensors (when equipped; omitted for standard dry vans/flatbeds).
- **Driver Reports:** Unstructured voice audio or text messages from the in-cab assistant (e.g., Tamil or English speech).
- **Vehicle & Shipment Profile:** Body type, powertrain, configured telemetry schema.

#### Tools Used to Extract Inputs
- **Telematics & IoT Ingestion Pipeline (MQTT / Kafka + FMS / OBD-II / J1939 / BMS Gateway):** Streams GPS coordinates, engine/battery diagnostics, and any fitted cargo/body sensor packets.
- **Speech-to-Text (ASR) & Multilingual NLP Tool (e.g., Whisper / IndicASR / Google Cloud STT):** Transcribes and translates regional driver voice input (e.g., Tamil → structured intent + fault description).
- **Incident State Store Tool (PostgreSQL / Document Store):** Reads and writes persistent incident records and deduplicates ongoing faults.

#### How Inputs Are Processed
1. **Profile-Driven Sensor Activation:** Reads `Body type` and `Powertrain` to activate only relevant monitors:
   - *Diesel / Dry Van:* Watches GPS stop anomalies, engine/exhaust DTCs, and driver reports without expecting cargo sensors.
   - *Battery Electric (BEV):* Watches BMS SoC, sudden estimated-range drops, motor/battery thermal faults, and GPS location.
   - *Refrigerated Truck:* Watches reefer unit alarms and compartment temperature sensors in addition to chassis/engine telemetry.
   - *Tanker / Flatbed / Container:* Watches chassis/GPS/driver reports plus any fitted pressure, valve, or twist-lock/seal sensors.
2. **Anomaly & Event Correlation:** Cross-checks telemetry anomalies (unexpected zero speed, engine/BMS/reefer fault codes, sudden range drop) against driver voice/text reports.
3. **Vehicle-and-Incident Correlation & Deduplication:** Correlates incoming signals by **both `vehicle_id` and incident domain/type** (e.g., `MECHANICAL_BREAKDOWN`, `ENERGY_RANGE_RISK`, `CARGO_THERMAL_FAULT`, `SECURITY_TAMPER`), rather than `vehicle_id` alone. A single truck can hold **concurrent independent open incidents**—for example, an open engine breakdown case alongside a separate refrigeration cooling failure or door-tamper/cargo-security incident. Matching updates append to the specific open incident record; distinct incident classes open a new linked `IncidentRecord` with their own `incident_id`.
4. **Degraded-Telemetry Fallback:** If CAN diagnostics or cellular cargo sensors are missing or drop offline, still opens/updates a valid incident case using driver reports and last-known GPS coordinates.

#### Real-Time Working Mechanism
- **Execution Mode:** Continuous streaming consumer + event-triggered on driver voice/text reports.
- **Handoff:** Emits `IncidentOpened` or `IncidentUpdated` events containing vehicle/powertrain context, location, fault/range summary, latest cargo readings (if applicable), and driver report to **Agent 2 (Risk Assessment Agent)**.

#### Use Case & Examples
- **Use Case:** Unified, truck-agnostic incident detection and live case tracking across mechanical breakdowns, EV energy drops, and cargo-system failures.
- **Examples Across Truck Types:**
  - **Diesel Dry Van Breakdown (Dindigul):** A diesel dry van breaks down near **Dindigul** and the driver reports via voice, *"The engine won't restart."* The agent captures the driver's report, GPS location, and available engine fault codes, and opens a breakdown case without needing cargo sensors.
  - **Electric Truck Range Drop:** A battery electric truck experiences a steep drop in estimated range due to headwinds/grade or battery derating. The agent records the battery SoC reading, updated estimated range, and current location, and opens/updates a range-risk case.
  - **Refrigerated Truck Cooling Loss:** A refrigerated box truck loses cooling near **Dindigul**; the agent records the refrigeration fault, available compartment temperature readings (e.g., −19°C rising toward −17°C), location, and driver report, keeping the case updated as new readings arrive.

---

### Agent 2: Risk Assessment Agent

Phase 1 emits the `RiskAssessment` schema inside the Phase 0 `RiskUpdated` envelope.
Its included scorers and evidence fields are documented in the [Phase 1 implementation guide](phase1.md).

> **Scope:** Supports multiple commercial truck classes through profile-driven risk models—evaluating **delivery SLA & roadside urgency** (any breakdown), **charger reachability & stranding risk** (BEV), and **cargo limit breach urgency** (temperature-controlled or other threshold-configured cargo).

#### Inputs Required
- **Incident Record (from Agent 1):** Vehicle/powertrain type, fault category, immobilization status, driver-reported condition, battery SoC/estimated range, and any available cargo sensor stream.
- **Cargo & Reserve Requirements (from Profile):** Configured cargo limits (e.g., max −15°C for frozen food, hazmat containment rules) and powertrain safety reserve (e.g., minimum EV battery reserve to reach a charger).
- **Shipment & SLA Metadata:** Delivery deadline, customer priority tier, penalty/spoilage cost profile, remaining transit distance.
- **Reachability Context (for Energy/Range Risks):** Compatible charger or fuel-station locations and distances along the corridor (queried via **Agent 6 / Corridor Station Tool**).

#### Tools Used to Extract Inputs
- **Event Bus / Incident Store Reader:** Subscribes to `IncidentOpened` / `IncidentUpdated` payloads from Agent 1.
- **Time-Series Telemetry Query Tool (TimescaleDB / InfluxDB):** Fetches recent sensor trends (e.g., temperature slope over 15–60 minutes, or battery SoC/range burn rate per km).
- **TMS / Order Management API Tool:** Retrieves scheduled delivery window, cargo threshold rules, and SLA terms.
- **Charger / Fuel Reachability Lookup Tool (shared with Agent 6 / OCPI / Routing Matrix):** Checks distance and elevation-adjusted reachability to the nearest compatible charger or fuel station.
- **Deterministic Risk Scoring Engine (Python / SciPy Tool):** Computes delivery deadline slack, range-reserve margin, and cargo Time-to-Threshold Breach (TTB).

#### How Inputs Are Processed
1. **Scenario-Matched Risk Evaluation:** Applies the evaluation rule(s) matching the truck and incident:
   - *Mechanical / Roadside Breakdown (e.g., Diesel Dry Van):* Combines the driver's reported condition (immobilized vs. limp mode, unsafe shoulder vs. lay-by) with remaining transit time and delivery deadline to compute SLA urgency.
   - *Energy / Range Drop (e.g., Electric Truck):* Compares current estimated range against distance to the nearest compatible high-power charger **plus** the configured safety reserve. Escalates immediately if no compatible charger is reachable within reserve.
   - *Cargo Limit Exposure (e.g., Refrigerated / Hazmat / Sensitive Load):* Calculates the rate of change ($\Delta T / \Delta t$ or pressure/leak trend) against configured shipment thresholds to estimate **Time-to-Threshold Breach (TTB)**.
2. **Dynamic Re-Scoring:** Recomputes urgency automatically whenever Agent 1 emits new telemetry, driver updates, or range readings.
3. **Priority Tier Assignment:** Outputs a normalized urgency tier (`LOW`, `MEDIUM`, `HIGH`, `URGENT/CRITICAL`), numerical risk score (`0–100`), and actionable deadline/reserve/TTB window.

#### Real-Time Working Mechanism
- **Execution Mode:** Reactive event listener triggered on every `IncidentOpened` / `IncidentUpdated` event.
- **Handoff:** Pushes updated `RiskAssessment` (urgency tier, reason codes, safe action window) to **Agent 3 (Resource Discovery)** and **Agent 4 (Alternative Logistics)**—or triggers **Agent 6 / Agent 8** for urgent EV charging reroutes—and surfaces priority alerts to the dispatcher.

#### Use Case & Examples
- **Use Case:** Tailored, real-time urgency assessment across mechanical breakdowns, EV stranding risks, and cold-chain/cargo emergencies.
- **Examples Across Truck Types:**
  - **Diesel Dry Van Breakdown (Dindigul):** A diesel dry van breaks down near **Dindigul** on a tight delivery schedule. Using the driver's report (*"won't restart, parked on highway shoulder"*) and the impending delivery deadline, the agent marks the case high-urgency for immediate mechanic/tow dispatch.
  - **Electric Truck Range Drop:** An electric truck's estimated range drops sharply mid-route. The agent checks compatible chargers ahead against the truck's remaining range and configured reserve buffer; seeing that the nearest compatible charger cannot be reached safely with reserve intact, it escalates the case as an **imminent stranding risk**.
  - **Refrigerated Truck Cooling Loss:** The cargo compartment temperature rises from **−19°C to −17°C** against a configured upper limit of **−15°C**. Recognizing the warming trend, the agent marks the case **URGENT** and continuously updates recovery priority as new temperature readings arrive.

---

### Agent 3: Resource Discovery Agent

See the [Phase 2 implementation guide](phase2.md) for the included PostGIS registry, routing fixture, and dispatcher recovery workflow.

#### Inputs Required
- **Incident Location & Urgency (from Agents 1 & 2):** GPS coordinates, safe time window (TTB).
- **Vehicle & Shipment Profile:** Body type (e.g., refrigerated box), powertrain (diesel/BEV), cargo class, vehicle dimensions & loaded weight (GVW).
- **Required Recovery Categories:** Mechanics, heavy tow trucks, replacement trucks, nearby transfer/cold-storage facilities.

#### Tools Used to Extract Inputs
- **Geospatial Vendor & Facility Search Tool (PostGIS / Elastic Geo + Internal Partner Registry):** Queries registered mechanics, tow operators, fleet spare pools, and cold-storage/warehouse partners within an expanding radius.
- **Fleet & Telematics Availability API:** Checks live status, capacity, and location of company-owned or partner replacement trucks.
- **Truck-Legal Routing & ETA Matrix Tool (Valhalla / HERE Fleet Routing / OSRM):** Calculates realistic heavy-vehicle travel times and distances from each candidate provider to the breakdown site.
- **Pricing & Rate-Card Lookup Tool:** Computes estimated callout, towing-per-km, cross-dock, or storage rates.

#### How Inputs Are Processed
1. **Hard Compatibility Filtering:**
   - *Replacement Vehicle:* Must match body type & cargo capability (e.g., working reefer unit + sufficient payload volume/weight).
   - *Tow Truck:* Rated towing capacity must exceed the disabled truck's loaded GVW and support its axle/powertrain constraints (e.g., flatbed or driveshaft-disconnect for EVs).
   - *Storage Facility:* Must have active capacity matching cargo specs (e.g., −18°C cold-storage pallets/bays).
2. **Temporal Feasibility Check:** Filters out or flags options whose ETA exceeds the Risk Assessment Agent's safe window.
3. **Structured Candidate Packaging:** Returns a normalized list of feasible options per resource type with verified specs, ETA, cost, and provider reliability score.

#### Real-Time Working Mechanism
- **Execution Mode:** On-demand tool orchestrator invoked when an incident reaches actionable risk—or re-invoked if **Agent 5** reports a cancellation.
- **Handoff:** Sends the feasible option catalog to **Agent 4 (Alternative Logistics Agent)**.

#### Use Case & Examples
- **Use Case:** Multi-category recovery sourcing with strict mechanical, powertrain, cargo, and weight compatibility checks across configured truck profiles.
- **Examples:**
  - *Refrigerated Truck:* Searches nearby vendors and returns a refrigerated replacement truck with enough capacity and cooling spec, a tow truck rated for the disabled vehicle's loaded weight, and a cold-storage facility with verified space—complete with ETAs and costs.
  - *Diesel Dry Van / Flatbed:* Returns qualified heavy-diesel mechanics, a GVW-rated tow truck, and a compatible dry-van/flatbed replacement unit or cross-dock warehouse.
  - *Battery Electric Truck:* Returns EV-certified roadside technicians, mobile high-power emergency charging units (if available), or a flatbed/underlift tow truck compatible with EV drivetrain towing rules.

---

### Agent 4: Alternative Logistics Agent

#### Inputs Required
- **Active Incidents & Risk Scores (from Agent 2):** All concurrent open incidents competing for regional resources, including incident category and vehicle/shipment profile.
- **Candidate Resource Pools (from Agent 3):** Available replacement vehicles, transfer vans, tow trucks, mechanics, mobile chargers, and storage facilities with ETAs, capacities, operating hours, and costs.
- **Operational & Profile Constraints:** Delivery deadlines, tow/load compatibility constraints (GVW, body type, EV drivetrain rules), provider availability windows, and—where configured—cargo limits (e.g., max temperature exposure) and transfer durations.

#### Tools Used to Extract Inputs
- **Constraint Optimization Solver (Google OR-Tools / MILP / CP-SAT Tool):** Solves multi-incident resource assignment under scarcity, capacity, and time-window constraints.
- **State Snapshot / Lock Manager (PostgreSQL / Redis):** Reads all active incidents and current resource reservation locks simultaneously so plans reflect real availability.
- **Profile-Driven Plan Validator & Cost-Benefit Simulator:** Validates candidate plans against the constraints applicable to each incident type and flags infeasible plans cleanly.

#### How Inputs Are Processed
1. **Multi-Incident Contention Detection:** Checks whether multiple open incidents compete for the same scarce asset (e.g., one reefer replacement truck or one heavy-duty rotator tow truck in the corridor).
2. **Profile-Driven Plan Enumeration & Validation:** Generates candidate recovery workflows tailored to the incident type (roadside repair, mobile EV charging, tow-only, direct truck-to-truck transfer + tow, or temporary storage staging) and validates each plan against its **applicable constraints**:
   - *Where a relevant cargo threshold exists* (e.g., frozen/chilled food or pharma limits), verifies the thermal/exposure window:
     $$\text{ETA}_{\text{arrival}} + \text{Duration}_{\text{transfer}} < \text{Time-to-Breach}_{\text{cargo}}$$
   - *For all other incidents* (e.g., dry van mechanical breakdown, EV range stranding, non-perishable cargo), validates against **applicable operational constraints**: tow truck GVW/axle capacity and EV towing compatibility, mechanic/provider availability and operating hours, replacement truck payload/body match, and **delivery window / SLA slack**:
     $$\text{ETA}_{\text{recovery}} + \text{Duration}_{\text{repair/tow}} + \text{Transit}_{\text{remaining}} \le \text{Delivery Deadline}$$
3. **Global Allocation & Ranking:** Uses the optimizer to assign scarce resources to the highest-risk/highest-SLA-impact incidents while pairing remaining incidents with viable secondary options.
4. **No-Feasible-Plan Outcome & Escalation:** If **no** candidate plan satisfies all hard constraints (for example, all compatible tow units are already reserved, or every option misses both the cargo-breach limit and delivery deadline), Agent 4 explicitly emits a **`NO_FEASIBLE_PLAN`** status instead of forcing an invalid plan. It logs the exact constraint bottleneck (e.g., *missing ≥25T tow capacity within 3h*, *breach occurs before earliest transfer*), ranks closest best-effort mitigations (e.g., late-SLA rescue, emergency salvage, or manual external broker sourcing), and escalates to the dispatcher for override decision.
5. **Explainable Recommendation Generation:** Formats feasible plans (or the `NO_FEASIBLE_PLAN` bottleneck summary) with clear cost, risk-margin, and deadline trade-offs for dispatcher approval.

#### Real-Time Working Mechanism
- **Execution Mode:** Triggered whenever a new high-risk incident opens, risk rankings invert, or **Agent 5** requests replanning due to a booking failure or expired reservation.
- **Handoff:** Submits the recommended plan—or `NO_FEASIBLE_PLAN` escalation—to the **Dispatcher Approval Gate (HITL)**; upon dispatcher approval, passes the execution blueprint to **Agent 5 (Rescue Coordination Agent)**.

#### Use Case & Examples
- **Use Case:** Profile-aware recovery planning, scarce-resource arbitration across incidents, and honest infeasibility escalation.
- **Examples:**
  - **Multi-Truck Resource Contention (Reefer):** Two refrigerated trucks break down in the same corridor, but only **one** refrigerated replacement truck is available. Using the cargo time-to-breach constraint, the agent assigns the sole replacement truck to the load with tighter thermal urgency and routes the second load via a compatible transfer van into nearby cold storage.
  - **Dry Van Roadside vs. Tow Selection:** A diesel dry van breaks down near Dindigul with general non-perishable cargo. Because no cargo thermal threshold applies, the agent validates a roadside mechanic plan against provider availability, repair ETA, and the delivery deadline—recommending roadside repair over a costlier tow-and-transfer when it meets the SLA window.
  - **No Feasible Plan Escalation:** If an electric truck is immobilized outside any mobile charger's range and the only compatible flatbed tow is booked or out of service hours, the agent returns `NO_FEASIBLE_PLAN`, pinpoints the flatbed shortage, and alerts the dispatcher for manual external recovery sourcing.

---

### Agent 5: Rescue Coordination Agent

#### Inputs Required
- **Dispatcher-Approved Recovery Plan (from Agent 4 / HITL Gate):** Selected recovery workflow type (`ROADSIDE_REPAIR`, `MOBILE_CHARGE`, `TOW_ONLY`, `TOW_AND_TRANSFER`), reserved provider IDs, target ETAs, closure rules, and backup candidates.
- **Live Provider & Execution Signals:** Atomic reservation lock status, booking confirmations/rejections, provider GPS tracking, mechanic/driver check-ins, repair completion/trip-resumption telemetry, cargo handover ePOD, customer delivery confirmation, and disabled-truck tow drop-off confirmation.

#### Tools Used to Extract Inputs
- **Atomic Resource Reservation & Lock Manager (PostgreSQL Transaction / Redis Distributed Lock):** Atomically claims `(provider_resource_id, time_window)` when dispatching an approved plan so concurrent incidents cannot double-book the same truck, tow unit, mechanic, or storage bay.
- **Booking & Dispatch Execution Tool (REST APIs / WhatsApp Business API / Automated IVR / SMS Webhook):** Sends booking requests to tow operators, mechanics, replacement fleets, mobile chargers, and storage docks, and parses accept/reject/delay replies.
- **Live Tracking & Geofence Monitor Tool:** Tracks inbound provider ETAs, arrival geofences, and post-repair vehicle movement (from Agent 1 GPS/CAN telemetry).
- **Workflow State Machine (Temporal / LangGraph Checkpointer / PostgreSQL Saga Log):** Persists profile-specific execution steps (e.g., `RESERVED` → `BOOKED` → `EN_ROUTE` → [`REPAIR_DONE` → `TRIP_RESUMED`] OR [`CARGO_HANDED_OVER` + `DELIVERED` & `VEHICLE_RECOVERED`] → `CLOSED`).

#### How Inputs Are Processed
1. **Atomic Provider Reservation Before Dispatch:** Before transmitting external booking requests for an approved plan, acquires an atomic reservation lock on each assigned provider/asset in the state store. If another incident claimed the resource milliseconds earlier, immediately aborts dispatch and routes back to Agent 4 rather than double-booking.
2. **Parallel/Sequential Dispatch & SLA Watchdog:** Dispatches bookings according to workflow dependencies and monitors acceptance/ETA timers. If a provider cancels, rejects, or slips past the plan's constraint window, **releases the atomic lock** on that failed asset and triggers immediate replanning via Agents 3 & 4.
3. **Incident-Type-Specific Milestone Verification & Closure:** Enforces closure rules matching the recovery workflow rather than using a single hard-coded checklist:
   - *Roadside Repair / Mobile Recharge Case:* Closes once **repair or recharge completion** is verified by mechanic/driver confirmation **and** live telemetry confirms **trip resumption** (vehicle moving normally on route).
   - *Tow-Only Case (no cargo transfer):* Closes after **tow pickup**, **workshop/depot drop-off confirmation**, and **load/trip handoff status** are recorded.
   - *Tow-and-Transfer Case (e.g., disabled reefer or dry van with replacement truck):* Tracks both workstreams independently and closes **only when verified evidence exists for both**: (1) **cargo workstream** (handover check/ePOD + final delivery or cold-storage intake confirmation) **and** (2) **vehicle recovery workstream** (disabled truck towed and dropped off at repair facility/yard).

#### Real-Time Working Mechanism
- **Execution Mode:** Long-running stateful saga coordinator reacting to reservation locks, webhooks, timers, telemetry resumption signals, and delivery/recovery confirmations.
- **Handoff:** Loops back to **Agents 3 & 4** on reservation conflict, cancellation, or delay; updates dispatcher UI and closes the specific `incident_id` in **Agent 1's Incident Store** once all required workstream milestones for that incident type are verified.

#### Use Case & Examples
- **Use Case:** Conflict-free booking execution, automated disruption replanning, and workflow-accurate case closure across truck classes.
- **Examples:**
  - **Tow-and-Transfer with Provider Cancellation (Reefer):** After the dispatcher approves a Dindigul reefer rescue plan, Agent 5 atomically reserves the replacement truck, tow truck, and backup options. When the primary replacement provider **cancels**, Agent 5 releases its lock, triggers replanning with Agents 3 and 4, atomically reserves and books the approved backup once accepted, and requires confirmation of **both** the cargo handover/delivery **and** the disabled truck's tow recovery before closing the case.
  - **Roadside Repair Closure (Diesel Dry Van):** For a dry van fixed roadside by a dispatched diesel mechanic, Agent 5 confirms mechanic sign-off and verifies via GPS/ignition telemetry that the truck has resumed its trip toward the destination, then closes the incident immediately without waiting for tow or transfer milestones.

---

### Agent 6: Fuel & Charging Agent

The [Phase 3 implementation guide](phase3.md) describes the shared charger lookup, route and telemetry inputs, and Agent 7 confirmation flow.

#### Inputs Required
- **Vehicle Telemetry:** Current fuel level / battery State of Charge (SoC), real-time consumption rate, estimated remaining range (km).
- **Vehicle & Shipment Profile:** Powertrain type (diesel, BEV, CNG/LNG), fuel/charger connector specs (e.g., high-flow diesel nozzle vs. CCS2/MCS high-kW truck charger), truck height/length/turning clearance.
- **Route & Driver Request:** Assigned route polyline, driver voice/text query (e.g., Tamil request for fuel + lunch), maximum acceptable detour budget.

#### Tools Used to Extract Inputs
- **Vehicle Range & Telemetry Reader (CAN / BMS API):** Reads remaining fuel/SoC and calculates conservative safe range (with reserve buffer).
- **Multilingual Voice & Intent Parser (ASR + NLU):** Parses regional requests (e.g., Tamil *"டீசல் போட்டுட்டு சாப்பிடணும்"* / "need diesel and lunch") into structured intents.
- **Fuel Station & EV Charging Network API Tool (OCPI / OpenChargeMap / Fuel Station POI DB + Corridor Search):** Fetches stations along the route corridor with real-time charger availability/status, pump types, operating hours, and truck-access metadata.
- **Truck-Aware Detour Calculator (Routing Matrix Tool):** Computes off-route detour distance, time penalty, and energy consumed to reach each candidate.

#### How Inputs Are Processed
1. **Powertrain-Aware Querying:** Switches search criteria automatically (diesel bunks with heavy-truck lanes vs. high-power commercial EV chargers compatible with the truck's connector and voltage).
2. **Reachability & Buffer Filtering:** Eliminates stations beyond `(Remaining Range − Safety Reserve)` and stations closed at the truck's projected ETA.
3. **Truck Access & Detour Validation:** Filters out urban pumps with low canopies, tight turns, or weight-restricted approach roads.
4. **Candidate Set Assembly:** Ranks feasible reachable energy stops (rather than picking only the single closest) and passes them downstream so food/rest constraints can co-optimize the stop.

#### Real-Time Working Mechanism
- **Execution Mode:** Conversational trigger (driver request) or proactive low-range threshold trigger.
- **Handoff:** Sends a ranked list of reachable energy stations (with ETAs, remaining range at each, and detour metrics) to **Agent 7 (Food & Rest Agent)**.

#### Use Case & Example
- **Use Case:** Combined energy + amenity planning across regional languages while guaranteeing the truck never runs dry.
- **Example:** A truck driver asks in **Tamil** for diesel and a lunch stop ahead. The Fuel & Charging Agent checks remaining diesel range, truck clearance, and station opening hours along the highway, identifies **two reachable diesel bunks ahead**, and forwards both candidates (plus remaining range margins) to the Food & Rest Agent so the driver receives a single unified recommendation.

---

### Agent 7: Food & Rest Agent

#### Inputs Required
- **Candidate Fuel/Charging Stops (from Agent 6):** Reachable stations, ETAs, remaining range after reaching each, detour times.
- **Driver Preferences & Regulations:** Dietary preference (veg/non-veg/regional cuisine), rest duration needed, Hours of Service (HoS) / mandatory rest deadlines.
- **Safety Updates (from Agent 9, when applicable):** Theft/hazard flags near planned rest stops requiring relocation to staffed/secure parking.
- **Vehicle Dimensions & Weight:** Required parking bay length/width and surface suitability for loaded multi-axle trucks.

#### Tools Used to Extract Inputs
- **POI, Dining & Truck-Parking Database Tool (Google Places / OSM / Fleet Verified Parking Registry):** Searches restaurants, dhabas, and rest areas adjacent to each candidate fuel/charging stop.
- **Review Sentiment & Pattern Analyzer (LLM / NLP Summarizer Tool):** Analyzes *recent* review trends for recurring hygiene, food quality, or safety complaints rather than relying solely on star averages.
- **Truck Parking Verification Tool:** Checks parking capacity, lighting, security/staffing status, and verified truck-access tags.

#### How Inputs Are Processed
1. **Joint Pair Scoring:** Evaluates `(Energy Stop i, Food/Rest Stop j)` combinations on hygiene/review trend, verified truck parking, opening hours at ETA, food match, and total detour.
2. **Range-Coupled Decoupling Logic:** Checks whether the truck has enough remaining fuel/charge to reach the *better* food/rest pair:
   - If **reachable**: Recommends the superior combined stop directly.
   - If **range is too low**: Recommends a **split strategy**—refuel/top-up briefly at Stop 1, then drive on to the better-reviewed restaurant and verified truck parking at Stop 2.
3. **Safety Re-Ranking (with Agent 9):** If Agent 9 flags theft/safety risk at a planned overnight stop, filters for **staffed, well-lit, secure truck parking** farther ahead.
4. **Transparent Explanation Generation:** Summarizes *why* one option beat the closer alternative in clear, driver-friendly language (e.g., Tamil voice summary).

#### Real-Time Working Mechanism
- **Execution Mode:** Triggered by **Agent 6** handoffs or **Agent 9** safety re-planning requests.
- **Handoff:** Presents ranked recommendation + rationale to the **Driver**; once the driver selects/confirms a stop, passes chosen waypoints to **Agent 8 (Route Guidance Agent)**.

#### Use Case & Example
- **Use Case:** Preventing drivers from stopping at unhygienic or unsafe roadside spots while handling critically low fuel safely.
- **Example:** The hotel next to the closest diesel bunk has **repeated recent cleanliness complaints** and **unverified truck parking**. The Food & Rest Agent ranks the **second bunk** higher because it sits beside a better-reviewed hotel and confirmed truck parking, and explains why. If the truck's remaining diesel is too low to reach the second bunk, the agent recommends **refueling at the first bunk and continuing to the second stop** for lunch and rest.

---

### Agent 8: Route Guidance Agent

The [Phase 4 implementation guide](phase4.md) describes the navigation runtime, safety feed, and driver and dispatcher interfaces.

#### Inputs Required
- **High-Frequency GPS & Heading Stream:** Latitude, longitude, bearing/direction, road speed.
- **Assigned Route & Chosen Stops:** Active route polyline, confirmed waypoints from **Agent 7** or reroute triggers from **Agent 9**.
- **Vehicle Dimensions & Weight (from Profile):** Height, length, width, axle load, loaded GVW, plus cargo restrictions (e.g., hazmat).

#### Tools Used to Extract Inputs
- **Map-Matching & Corridor Tracking Tool (Valhalla Meili / OSRM Match / HERE):** Snaps noisy GPS coordinates to road segments and measures lateral distance + heading divergence from the assigned route.
- **Truck-Legal Navigation Engine (HERE Truck Routing / TomTom / Valhalla Truck Costing):** Computes turn-by-turn routes honoring bridge heights, weight limits, turn radii, and commercial vehicle bans.
- **Multilingual Text-to-Speech (TTS) & Voice Confirmation Tool:** Delivers brief spoken alerts/prompts in Tamil or the driver's preferred language and listens for simple yes/no confirmation.

#### How Inputs Are Processed
1. **Multi-Update Deviation Confirmation (Hysteresis):** Never triggers on a single noisy GPS ping (e.g., under flyovers or parallel service roads). Confirms deviation only when successive GPS updates show sustained divergence in both position and heading.
2. **Truck-Legal Recovery Routing:** Computes a return path via a suitable junction/U-turn/interchange that satisfies all vehicle dimension, weight, and cargo constraints.
3. **Non-Distracting Voice Alerting:** Delivers a concise regional-language voice alert notifying the driver of the off-route exit and offering guidance back (or guidance to a newly confirmed safe stop).
4. **Waypoint Sequencing:** Dynamically inserts confirmed fuel, food, or staffed-parking stops from Agent 7 into active navigation.

#### Real-Time Working Mechanism
- **Execution Mode:** Continuous low-latency loop (every few seconds of GPS movement) + event-driven waypoint updates from Agents 7 & 9.
- **Handoff:** Updates the in-cab navigation UI/audio stream; if a major unapproved deviation persists or creates severe SLA delay, can notify **Agent 1/2** for fleet visibility.

#### Use Case & Example
- **Use Case:** Accurate off-route detection without false alarms and safe truck-compliant recovery navigation.
- **Example:** While heading toward **Madurai**, the driver accidentally takes an exit away from the assigned route. After confirming the deviation across successive GPS updates and heading readings, the Route Guidance Agent plays a short **Tamil voice alert** and offers to guide the driver back onto the corridor via a truck-suitable junction—while also navigating through any driver-chosen fuel or food stops.

---

### Agent 9: Route Safety Alert Agent

#### Inputs Required
- **Active Route & Planned Stops:** Route geometry, scheduled ETA at each segment, and planned short/overnight rest stops.
- **Vehicle & Shipment Profile:** Cargo type/value sensitivity (e.g., high-value electronics, reefer pharmaceuticals, hazmat), truck dimensions.
- **External Hazard Feeds:** Recent reported cargo-theft incidents, historical crash-hotspot datasets, live road-traffic/accident/closure feeds, time of day (daylight vs. overnight).

#### Tools Used to Extract Inputs
- **Cargo Theft & Security Intelligence Feed Tool (Geo-indexed Incident DB / Fleet Crowdsourced Alerts):** Queries recent theft/pilferage/hijack reports within a radius of the route and planned overnight stops.
- **Historical Crash & Blackspot GIS Tool:** Cross-references route segments against known accident-prone stretches (e.g., steep ghat curves, unlit junctions).
- **Live Traffic & Incident API Tool (HERE Traffic / Google Maps / TomTom Traffic):** Streams real-time crashes, roadblocks, severe congestion, or weather hazards ahead.
- **Voice Alerting Tool (TTS):** Delivers brief, non-intrusive spoken safety warnings to the driver.

#### How Inputs Are Processed
1. **Spatio-Temporal Matching:** Checks hazards strictly along the truck's forward corridor and planned stop windows (e.g., weights cargo-theft reports heavily when the driver plans an *overnight* stop near a hotspot).
2. **Risk Filtering & Anti-Fatigue Scoring:** Suppresses stale or irrelevant alerts so the driver only hears actionable warnings.
3. **Coordinated Mitigation Triggering:**
   - Issues a brief voice alert to the driver.
   - If a planned stop is compromised, asks **Agent 7 (Food & Rest)** to find safer alternatives (e.g., staffed, gated, or well-lit truck parking farther ahead).
   - Passes approved stop/reroute changes to **Agent 8 (Route Guidance)** only if the driver chooses to reroute.

#### Real-Time Working Mechanism
- **Execution Mode:** Periodic corridor scanner (every few minutes / ahead-of-truck lookahead window) + push listener for live incident/theft alerts.
- **Handoff:** Collaborates directly with **Agent 7 (Food & Rest)** for safe stop replacement and **Agent 8 (Route Guidance)** for conditional route updates.

#### Use Case & Example
- **Use Case:** Proactive cargo-theft prevention and safe overnight stop relocation.
- **Example:** A recent **cargo-theft report** appears near the truck's planned overnight stop. The Route Safety Alert Agent detects the match, delivers a brief voice warning to the driver, and notifies the **Food & Rest Agent**, which locates **staffed truck parking** farther ahead. If the driver accepts the safer option, the **Route Guidance Agent** updates the navigation route seamlessly.

---

## 4. Master List of Tools Used for the Project

| Category | Tool / Technology | Primary Agents Served | Role in Project |
|---|---|---|---|
| **Agent Orchestration & Reasoning** | **LangGraph / AutoGen / CrewAI** (Stateful Multi-Agent Framework) + **LLM Reasoning Engine** (e.g., Gemini / GPT / Claude) | All 9 Agents | Manages multi-agent state graphs, conditional handoffs, HITL approval pauses, tool calling, and natural-language explanations. |
| **Multilingual Voice & NLP** | **Whisper / IndicASR / Google Cloud STT & TTS** + **NLU Intent Extractor** | Agents 1, 6, 7, 8, 9 | Real-time Tamil & multilingual driver speech recognition, translation, intent parsing, and concise in-cab voice alerts. |
| **Telematics & IoT Ingestion** | **MQTT / Apache Kafka** + **OBD-II / SAE J1939 CAN Adapter** + **Reefer/Cargo BLE Sensor Gateway** | Agents 1, 2, 6, 8 | Streams GPS, vehicle faults, battery SoC/fuel levels, and cargo compartment temperature/door-seal readings in real time. |
| **Time-Series & State Databases** | **PostgreSQL + PostGIS**, **TimescaleDB / InfluxDB**, **Redis** | Agents 1, 2, 3, 4, 5 | Stores concurrent vehicle/incident-domain dossiers, high-frequency sensor trends, geospatial vendor indexes, and atomic provider reservation locks. |
| **Deterministic Optimization & Scoring** | **Google OR-Tools (MILP / CP-SAT)** + **Python / SciPy Risk, Range & Decay Models** | Agents 2, 4, 7 | Evaluates SLA deadline slack, EV charger-reachability reserve margins, and cargo time-to-breach; solves scarce-resource allocation (or flags `NO_FEASIBLE_PLAN`); ranks joint fuel+food+parking pairs. |
| **Truck-Legal Geospatial & Routing** | **HERE Fleet / Valhalla (Truck Costing + Meili Map-Matching) / OSRM / OpenStreetMap** | Agents 3, 6, 7, 8, 9 | Provides heavy-truck ETAs, low-bridge/weight-restricted routing, GPS deviation map-matching, and corridor detour math. |
| **External POI, Fuel & Charging APIs** | **OCPI / OpenChargeMap API**, **Fuel Network / Google Places API**, **Truck Parking Registry** | Agents 3, 6, 7 | Discovers compatible EV truck chargers, diesel bunks, cold-storage/tow vendors, restaurants, and verified/staffed truck parking. |
| **Safety & Traffic Intelligence** | **HERE / TomTom Live Traffic API**, **Cargo Theft Incident Feed**, **Crash Blackspot GIS Dataset** | Agent 9 | Supplies real-time traffic disruptions, historical crash hotspots, and recent cargo-theft reports along routes and stops. |
| **Workflow Saga & Provider Execution** | **Temporal / Checkpointed Saga Engine**, **REST Webhooks**, **WhatsApp Business / SMS / IVR Gateway** | Agent 5 (plus HITL in 4 & 7) | Dispatches bookings to mechanics/tows/storage, tracks acceptances/cancellations, enforces timeouts, and triggers automated replanning. |
