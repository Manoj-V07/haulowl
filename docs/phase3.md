# Phase 3 Driver Co-Pilot

The combined application serves Phases 0–3. Agents 6 and 7 use the registered shipment profile and the latest accepted telemetry from the HTTP and MQTT ingestion paths. They share the corridor charger lookup with the Loop A risk agents for vehicles with an assigned route. Vehicles outside the co-pilot workflow use the existing configured charger lookup.

## Run locally

```bash
uv sync --extra phase1 --extra phase2 --extra dev --extra speech
uv run --env-file .env --locked --extra phase1 --extra phase2 --extra speech python -m haulowl.phase3.serve
```

Set `HAULOWL_DRIVER_TOKENS` to a JSON map from registered vehicle IDs to unique bearer tokens. Send the token for that vehicle to every co-pilot route. Set `HAULOWL_WHISPER_MODEL` to a local multilingual faster-whisper model directory or model name. Set `HAULOWL_ESPEAK_EXECUTABLE` to the eSpeak NG executable with the Tamil and English voices installed. Text requests and HTML/JSON cards work independently of the speech adapters. [eSpeak NG voice list](https://github.com/espeak-ng/espeak-ng/blob/master/docs/languages.md)

Set `HAULOWL_STOP_LLM_URL` to a chat-completions endpoint and provide `HAULOWL_STOP_LLM_MODEL` and, when needed, `HAULOWL_STOP_LLM_TOKEN`. The formatter can change the order of verified explanation sentences. The application uses the same localized facts if the formatter times out or returns an invalid order.

## Driver and trip interfaces

| Method | Path | Contract |
| --- | --- | --- |
| PUT | `/driver/{vehicle_id}/route` | Assign a route ID and ordered WGS84 polyline to the registered shipment. Supply the truck's conservative full-range estimate, energy capacity, detour budget, and rest constraints where available. |
| POST | `/driver/{vehicle_id}/stops/text` | Submit `{"language":"ta","text":"டீசல் போட்டுட்டு சைவ சாப்பாடு வேண்டும்"}` or an English request. |
| POST | `/driver/{vehicle_id}/stops/audio?language=ta` | Submit raw audio bytes. The recognizer provides the original transcript and an English translation for intent extraction. |
| GET | `/driver/{vehicle_id}/stops` | Read the current card, including a proactive low-range proposal, candidate ETAs, remaining range and detour costs. |
| GET | `/driver/{vehicle_id}/stops/{proposal_id}/card` | Read the localized HTML card. |
| GET | `/driver/{vehicle_id}/stops/{proposal_id}/speech` | Download the localized WAV explanation. |
| POST | `/driver/{vehicle_id}/stops/{proposal_id}/confirmation` | Submit `{"accepted":true}` or `{"accepted":false}`. |
| POST | `/driver/{vehicle_id}/stops/{proposal_id}/confirmation/audio?language=ta` | Submit spoken confirmation or decline. |

For the seeded corridor, start at `{"latitude":10.3673,"longitude":77.9803}` and end at `{"latitude":9.9,"longitude":77.9803}`. The seed includes diesel bunks about 18 and 45 km from the origin and a CCS2 station. These are illustrative records. Post a fresh `TelemetryTick` with the current GPS and fuel level or SoC, plus `estimated_range_km` when available. The assigned route can provide `full_range_km`, `tank_capacity_liters`, `battery_capacity_kwh`, `charge_target_pct`, `charge_acceptance_kw`, `max_detour_km`, `minimum_rest_minutes` and an offset-aware `mandatory_rest_by`. Where several range estimates exist, the planner applies the lower estimate and the stricter of the applicable reserve settings.

A low-range crossing uses the previous driver preferences for the current route, or requests an energy stop when no preferences are available. `HAULOWL_STOP_POLICY` overrides the default top five candidates, 30 km safe-reach trigger, 20 L diesel trigger, 15% SoC trigger, 4 km corridor, 2 km pairing radius, 100 kW minimum charger power and 40 L/min minimum diesel flow.

Agent 7 requires an accessible, verified truck lot with available spaces for food or rest. Food venues carry verified parking links. The optimizer considers recurring recent hygiene, safety and parking complaints, dietary fit, visit duration, staffed or lit parking, and detours. A split plan requires a reachable first station and evidence that the projected replenished range covers the second leg and reserve. A measurable EV split needs battery capacity and a usable full-range estimate. The response can report an energy-only or unavailable outcome when no safe pair satisfies the requirements.

Confirmation rechecks the active route, fresh telemetry, and the selected stops. Successful confirmation publishes `DriverWaypointsConfirmed` with vehicle, profile, route and proposal IDs and the ordered waypoints. Repeated confirmations return the same completed decision. A subscriber failure can be retried with the same event ID, which consumers use to deduplicate. Route assignments, current proposals and pending confirmations use the in-process event bus and are reconstructed by reassigning the route and submitting fresh telemetry after a restart. Run one application worker per shared in-process fleet view.

## PostGIS and provider data

Enable PostgreSQL and apply `004_phase3_driver_corridor.sql` to an existing database. New Compose volumes apply it during initialization. Run the seed or load an inventory using the Phase 3 CLI:

```bash
uv run --env-file .env --extra phase1 --extra phase2 --extra postgres python -m haulowl.phase3.seed
uv run --env-file .env --extra phase1 --extra phase2 --extra postgres python -m haulowl.phase3.seed --inventory corridor.json
```

The inventory command accepts an array of `energy`, `dining`, and `parking` records described by the models in `haulowl.phase3.models`. It upserts verified inventory. The default seed preserves existing rows. The indexed PostGIS query uses geography distance to select points within a buffer around the active polyline.

Use `--ocpi locations.json --truck-sites truck-sites.json` for an OCPI Locations snapshot, or `--ocpi-url https://provider.example/locations --truck-sites truck-sites.json` with `HAULOWL_OCPI_TOKEN` for a provider pull. The enrichment file maps uppercase `COUNTRY:PARTY:LOCATION` IDs to verified `access` and `hours`. The adapter intersects site and network hours and uses connector-specific power and EVSE status. Configure the correct local UTC offset for the site's schedules. Refresh provider snapshots within the configured validity window. [OCPI Locations specification](https://github.com/ocpi/ocpi/blob/2.3.0/release/core/mod_locations.asciidoc)

The included routing fixture uses projected corridor distances and estimated driving times. For live operation, inject a truck-aware `TruckRouting` adapter that supplies legal forward positions and time and distance costs for both access and rejoining. Inventory supplies verified canopy, turning-length, width and loaded-weight limits for approaches and sites. Charger occupancy and parking capacity are point-in-time inventory data.

## Verify

```bash
uv run --locked --extra phase1 --extra phase2 --extra dev pytest -q
```

Use the native service environment variables from [Phase 2 verification](phase2.md) for PostgreSQL, TimescaleDB, PostGIS and MQTT, and set `HAULOWL_TEST_ESPEAK_EXECUTABLE` for the actual Tamil/English WAV test. The Phase 3 acceptance suite checks the two-bunk Tamil request, the 18 km/45 km split itinerary, CCS2/MCS and truck-access filtering, independent driver sessions, confirmation deduplication, failure recovery, and concurrent Loop A recovery planning.
