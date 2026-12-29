"""FastAPI entry point. Run with uvicorn haulowl.phase1.api:create_app --factory."""

import asyncio
import json
import logging
import os
import secrets
import ssl
import sys
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse

from haulowl.infra.event_bus import InMemoryEventBus
from haulowl.infra.hybrid_store import HybridBackendCoordinator, HybridIncidentStore, HybridTemperatureStore
from haulowl.infra.incident_store import ProfileOwnershipConflict, SQLiteIncidentStore
from haulowl.infra.mongodb_client import MongoClientManager, sanitize_mongo_error
from haulowl.infra.postgres_incident_store import PostgresIncidentStore
from haulowl.infra.sync_queue import SQLiteSyncOutbox
from haulowl.schemas.events import DriverReport, GeoLocation, TelemetryTick
from haulowl.schemas.incident import IncidentDomain
from haulowl.schemas.profile import VehicleShipmentProfile

from .assessment import RiskAssessmentAgent
from .bev_reachability_scorer import ConfiguredCorridorLookup, CorridorCharger
from .config import MonitoringPolicy
from .driver_intent import WhisperRecognizer
from .ingestion import AudioSubmission, Ingestion, SpeechUnavailable, TextSubmission, consume_mqtt
from .monitor import InputError, VehicleMonitoringAgent, utcnow
from .temperature_store import MemoryTemperatureStore, TimescaleTemperatureStore

log = logging.getLogger(__name__)


def configured_charger_lookup():
    fixtures = json.loads(os.getenv("HAULOWL_CORRIDOR_CHARGERS", "{}"))
    return ConfiguredCorridorLookup({
        vehicle: [CorridorCharger.model_validate(item) for item in stations]
        for vehicle, stations in fixtures.items()
    })


async def read_audio_body(request, max_audio_bytes):
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > max_audio_bytes:
            raise HTTPException(413, "Audio exceeds the configured size limit")
        raw.extend(chunk)
    return bytes(raw)


def create_app(
    *, incidents=None, temperatures=None, chargers=None, recognizer=None, clock=utcnow,
    bus=None, default_policy=None, profile_policies=None, fleet_ingest_token=None,
    mongo_manager=None,
):
    own_incidents = incidents is None
    own_mongo = mongo_manager is None
    coordinator = None
    backend_name = os.getenv("HAULOWL_STORAGE_BACKEND")
    if incidents is None:
        dsn = os.getenv("HAULOWL_POSTGRES_DSN")
        mongo_uri = os.getenv("HAULOWL_MONGODB_URI")
        if backend_name is None:
            if dsn:
                backend = "postgres"
            elif mongo_uri:
                backend = "mongodb"
            else:
                backend = "sqlite"
        else:
            backend = backend_name.strip().lower()
        if backend == "sqlite":
            incidents = SQLiteIncidentStore(os.getenv("HAULOWL_SQLITE_PATH", "haulowl.db"))
        elif backend == "postgres" and dsn:
            incidents = PostgresIncidentStore(dsn)
        elif backend in ("mongodb", "hybrid"):
            manager = mongo_manager or MongoClientManager.from_env()
            local_path = os.getenv("HAULOWL_LOCAL_SQLITE_PATH") or os.getenv("HAULOWL_SQLITE_PATH", "haulowl.db")
            outbox_path = os.getenv("HAULOWL_SYNC_OUTBOX_PATH") or (
                ":memory:" if local_path == ":memory:" else f"{local_path}.sync.db"
            )
            batch_size = int(os.getenv("HAULOWL_SYNC_BATCH_SIZE", "100"))
            sync_on_write = os.getenv("HAULOWL_SYNC_ON_WRITE", "1") == "1"
            health = manager.ping()
            if not health["connected"]:
                log.warning(
                    "mongodb_startup_offline database=%s error=%s",
                    manager.config.database,
                    health.get("error"),
                )
            local_store = SQLiteIncidentStore(local_path)
            outbox = SQLiteSyncOutbox(outbox_path, clock=clock)
            coordinator = HybridBackendCoordinator(
                manager=manager,
                outbox=outbox,
                clock=clock,
                batch_size=batch_size,
                ensure_indexes=bool(health["connected"]),
            )
            incidents = HybridIncidentStore(local_store, coordinator, sync_on_write=sync_on_write)
            if temperatures is None:
                temperatures = HybridTemperatureStore(coordinator, sync_on_write=sync_on_write)
        else:
            raise ValueError(
                "Choose sqlite, supply HAULOWL_POSTGRES_DSN for postgres, or supply HAULOWL_MONGODB_URI for mongodb/hybrid"
            )
    elif isinstance(incidents, HybridIncidentStore):
        coordinator = incidents.coordinator
        own_mongo = False
        if temperatures is None:
            temperatures = HybridTemperatureStore(coordinator, sync_on_write=incidents.sync_on_write)
    if temperatures is None:
        dsn = os.getenv("HAULOWL_TIMESCALEDB_DSN")
        temperatures = TimescaleTemperatureStore(dsn) if dsn else MemoryTemperatureStore()
    if chargers is None:
        chargers = configured_charger_lookup()
    if recognizer is None and (model := os.getenv("HAULOWL_WHISPER_MODEL")):
        recognizer = WhisperRecognizer(model)
    if default_policy is None:
        default_policy = MonitoringPolicy.model_validate_json(os.getenv("HAULOWL_MONITORING_POLICY", "{}"))
    if profile_policies is None:
        profile_policies = {
            key: MonitoringPolicy.model_validate(default_policy.model_dump() | overrides)
            for key, overrides in json.loads(os.getenv("HAULOWL_PROFILE_POLICIES", "{}")).items()
        }

    def policy_for(profile):
        return profile_policies.get(profile.profile_id, default_policy)

    bus = bus if bus is not None else InMemoryEventBus(history_limit=1000)
    monitoring = VehicleMonitoringAgent(bus, incidents, temperatures, chargers, policy_for, clock)
    RiskAssessmentAgent(bus, temperatures, chargers, policy_for, incidents)
    max_audio_bytes = int(os.getenv("HAULOWL_MAX_AUDIO_BYTES", str(10 * 1024 * 1024)))
    if max_audio_bytes <= 0:
        raise ValueError("HAULOWL_MAX_AUDIO_BYTES must be positive")
    ingestion = Ingestion(bus, clock, recognizer=recognizer, max_audio_bytes=max_audio_bytes)
    refresh_seconds = float(os.getenv("HAULOWL_RISK_REFRESH_SECONDS", "60"))
    if not 0 < refresh_seconds < float("inf"):
        raise ValueError("HAULOWL_RISK_REFRESH_SECONDS must be finite and positive")

    async def refresh():
        while True:
            await asyncio.sleep(refresh_seconds)
            try:
                await monitoring.refresh_open_cases()
            except Exception:
                log.exception("fleet_risk_refresh_failed")

    @asynccontextmanager
    async def lifespan(app):
        tasks = []
        hostname = os.getenv("HAULOWL_MQTT_HOST")
        if (
            sys.platform == "win32" and (hostname or isinstance(temperatures, TimescaleTemperatureStore))
            and not isinstance(asyncio.get_running_loop(), asyncio.SelectorEventLoop)
        ):
            raise RuntimeError("MQTT and TimescaleDB require a selector loop on Windows. Use haulowl.phase1.serve.")
        if hostname:
            tls = ssl.create_default_context() if os.getenv("HAULOWL_MQTT_TLS") == "1" else None
            tasks.append(asyncio.create_task(consume_mqtt(
                ingestion, hostname, int(os.getenv("HAULOWL_MQTT_PORT", "1883")), 5,
                username=os.getenv("HAULOWL_MQTT_USERNAME"), password=os.getenv("HAULOWL_MQTT_PASSWORD"),
                tls_context=tls,
            )))
        tasks.append(asyncio.create_task(refresh()))
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if own_incidents and isinstance(incidents, (SQLiteIncidentStore, HybridIncidentStore)):
                await asyncio.to_thread(incidents.close)
            if coordinator is not None:
                if own_incidents:
                    await asyncio.to_thread(coordinator.outbox.close)
                if own_mongo:
                    await asyncio.to_thread(coordinator.manager.close)

    app = FastAPI(title="HaulOwl Phase 1", lifespan=lifespan)
    app.state.bus = bus
    app.state.incidents = incidents
    if coordinator is not None:
        app.state.hybrid_coordinator = coordinator
        app.state.mongo_manager = coordinator.manager
        app.state.sync_worker = coordinator.worker
    app.state.monitoring = monitoring
    app.state.ingestion = ingestion
    app.state.temperatures = temperatures
    app.state.default_policy = default_policy
    app.state.profile_policies = profile_policies
    fleet_ingest_token = fleet_ingest_token or os.getenv("HAULOWL_FLEET_INGEST_TOKEN")
    app.state.fleet_ingest_token = fleet_ingest_token

    async def fleet_ingest(authorization: str | None = Header(default=None)):
        staff = getattr(app.state, "staff_access", None)
        if not fleet_ingest_token and (not staff or "fleet_operator" not in staff.credentials):
            return
        if fleet_ingest_token and authorization and secrets.compare_digest(
            authorization.encode(), f"Bearer {fleet_ingest_token}".encode(),
        ):
            return
        if staff and await staff.role_for(authorization) in ("dispatcher", "fleet_operator"):
            return
        raise HTTPException(401, "Fleet ingestion credentials required")

    fleet_access = [Depends(fleet_ingest)]
    app.state.fleet_ingest = fleet_ingest

    @app.exception_handler(InputError)
    async def invalid_input(request: Request, exc: InputError):
        return JSONResponse(status_code=422, content={"detail": str(exc)})

    @app.exception_handler(SpeechUnavailable)
    async def speech_error(request: Request, exc: SpeechUnavailable):
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.exception_handler(ProfileOwnershipConflict)
    async def profile_conflict(request: Request, exc: ProfileOwnershipConflict):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.put("/profiles/{vehicle_id}", dependencies=fleet_access)
    async def register(vehicle_id: str, profile: VehicleShipmentProfile):
        if vehicle_id != profile.vehicle_id:
            raise InputError("Profile vehicle_id must match the path")
        if profile.delivery_deadline.utcoffset() is None:
            raise InputError("Delivery deadline requires an explicit timestamp offset")
        async with monitoring.locks.setdefault(vehicle_id, asyncio.Lock()):
            await asyncio.to_thread(incidents.save_profile, profile)
        return profile

    @app.post("/telemetry", dependencies=fleet_access)
    async def telemetry(tick: TelemetryTick):
        return {"disposition": await ingestion.telemetry(tick)}

    @app.post("/driver/report", dependencies=fleet_access)
    async def report(body: DriverReport):
        return {"disposition": await ingestion.report(body)}

    @app.post("/driver/text", dependencies=fleet_access)
    async def text(body: TextSubmission):
        return {"dispositions": await ingestion.text(body)}

    @app.post("/driver/audio", dependencies=fleet_access)
    async def audio(
        request: Request, timestamp: datetime,
        vehicle_id: str = Query(min_length=1, max_length=128),
        report_id: str = Query(min_length=1, max_length=128),
        language: Literal["ta", "en"] = "ta", reported_domain: IncidentDomain | None = None,
        latitude: float | None = Query(default=None, ge=-90, le=90),
        longitude: float | None = Query(default=None, ge=-180, le=180),
    ):
        if not vehicle_id.strip() or not report_id.strip():
            raise InputError("Vehicle and report identifiers are required")
        if (latitude is None) != (longitude is None):
            raise InputError("Supply both GPS coordinates or omit both")
        location = GeoLocation(latitude=latitude, longitude=longitude) if latitude is not None else None
        raw = await read_audio_body(request, max_audio_bytes)
        submission = AudioSubmission(
            language=language, reported_domain=reported_domain,
            vehicle_id=vehicle_id, report_id=report_id, timestamp=timestamp, location=location,
        )
        return {"dispositions": await ingestion.audio(submission, raw)}

    return app
