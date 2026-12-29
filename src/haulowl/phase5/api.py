"""Production-hardening entry point for the combined nine-agent runtime."""

import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import Depends, Header, HTTPException, Request

from haulowl.infra.hybrid_store import HybridJournal
from haulowl.phase1.monitor import utcnow
from haulowl.phase2.booking import LocalBookingGateway, WebhookBookingGateway
from haulowl.phase4.api import create_app as create_navigation_app
from haulowl.phase4.safety import HTTPSafetyFeed

from .edge import CachedNavigation, TelemetryBatch
from .journal import Journal
from .observability import AuditedEventBus, TelemetryObserver
from .resilience import CircuitBreaker, DurableBookingGateway, GuardedInventory, GuardedNavigation, GuardedSafetySource

log = logging.getLogger(__name__)


def request_operation(path):
    if path in ("/telemetry", "/telemetry/batch"):
        return "loop_b.telemetry_response" if path == "/telemetry" else "edge.replay_response"
    if path.endswith(("/stops/audio", "/stops/text")):
        return "loop_b.stop_response"
    if path.endswith("/speech"):
        return "loop_b.speech_response"
    if "/confirmation" in path:
        return "loop_b.confirmation_response"
    return "http.request"


def create_app(
    *, journal=None, observer=None, booking_timeout=3, circuit_factory=CircuitBreaker,
    fallback_inventory=None, clock=utcnow, **phase4,
):
    close_journal = journal is None
    if journal is None:
        journal = Journal(os.getenv("HAULOWL_AUDIT_PATH", "haulowl-audit.db"))
    close_observer = observer is None
    if observer is None:
        observer = TelemetryObserver(journal, os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"))
    bus = phase4.pop("bus", None)
    if bus is None:
        bus = AuditedEventBus(observer)
    gateway = phase4.pop("gateway", None)
    if gateway is None and (url := os.getenv("HAULOWL_BOOKING_GATEWAY_URL")):
        gateway = WebhookBookingGateway(url, os.getenv("HAULOWL_BOOKING_GATEWAY_TOKEN", ""), timeout=booking_timeout)
    elif gateway is None and (
        os.getenv("HAULOWL_LOCAL_BOOKING_GATEWAY") == "1"
        or (os.getenv("HAULOWL_LOCAL_BOOKING_GATEWAY") is None and "PYTEST_CURRENT_TEST" not in os.environ)
    ):
        gateway = LocalBookingGateway()
    if gateway is not None:
        gateway = DurableBookingGateway(gateway, journal)
    source = phase4.pop("safety_source", None)
    close_source = source is None
    if source is None and (url := os.getenv("HAULOWL_SAFETY_FEED_URL")):
        source = HTTPSafetyFeed(url, os.getenv("HAULOWL_SAFETY_FEED_TOKEN"), 4)
    if source is not None:
        source = GuardedSafetySource(source, circuit_factory())
    app = create_navigation_app(clock=clock, bus=bus, gateway=gateway, safety_source=source, **phase4)
    app.title = "HaulOwl Fleet Operations"
    coordinator = getattr(app.state, "hybrid_coordinator", None)
    if close_journal and coordinator is not None:
        journal = HybridJournal(journal, coordinator, sync_on_write=False)
        observer.journal = journal
        if isinstance(gateway, DurableBookingGateway):
            gateway.journal = journal
    app.state.journal, app.state.observer = journal, observer
    app.state.safety_source = source
    fuel = app.state.driver_stops.fuel
    fuel.inventory = GuardedInventory(fuel.inventory, circuit_factory(), fallback_inventory)
    navigation = app.state.navigation
    navigation.routing = GuardedNavigation(navigation.routing, circuit_factory)

    @app.middleware("http")
    async def trace_request(request: Request, call_next):
        with observer.activate(), observer.operation(request_operation(request.url.path), "http") as span:
            response = await call_next(request)
            span.set_attribute("http.response.status_code", response.status_code)
            response.headers["X-Trace-Id"] = f"{span.get_span_context().trace_id:032x}"
            return response

    previous_lifespan = app.router.lifespan_context

    sync_enabled = os.getenv("HAULOWL_SYNC_ENABLED", "1") == "1"
    sync_interval = max(1.0, float(os.getenv("HAULOWL_SYNC_INTERVAL_SECONDS", "15")))

    async def periodic_sync():
        while True:
            try:
                await coordinator.worker.sync_pending_async()
            except Exception:
                log.warning("hybrid_periodic_sync_failed", exc_info=True)
            await asyncio.sleep(sync_interval)

    @asynccontextmanager
    async def lifespan(_):
        sync_task = None
        try:
            with observer.activate():
                async with previous_lifespan(app):
                    if coordinator is not None and sync_enabled:
                        sync_task = asyncio.create_task(periodic_sync())
                    yield
        finally:
            if sync_task is not None:
                sync_task.cancel()
                await asyncio.gather(sync_task, return_exceptions=True)
            if close_source and source is not None:
                await source.close()
            if close_observer:
                await asyncio.to_thread(observer.close)
            if close_journal:
                journal.close()

    app.router.lifespan_context = lifespan

    @app.post("/telemetry/batch", dependencies=[Depends(app.state.fleet_ingest)])
    async def batch(body: TelemetryBatch):
        results = []
        for index, tick in enumerate(body.ticks):
            live = body.live_tail and index == len(body.ticks) - 1 and (clock() - tick.timestamp).total_seconds() <= 10
            results.append(await app.state.ingestion.telemetry(tick, replay=not live))
        return {"dispositions": results}

    @app.get("/driver/{vehicle_id}/navigation/offline", response_model=CachedNavigation,
             dependencies=[Depends(app.state.driver_access)])
    async def offline_route(vehicle_id: str):
        try:
            async with navigation.lock(vehicle_id):
                _, state = await navigation.context(vehicle_id)
        except KeyError as exc:
            raise HTTPException(404, "Shipment profile was not found") from exc
        cache = state.model_copy(update={
            "fixes": [], "proposal": None, "alerts": [], "cooldowns": {}, "active_risks": {},
        })
        return CachedNavigation(state=cache, policy=navigation.policy)

    @app.get("/dispatcher/webhook-dead-letters")
    async def dead_letters(authorization: str | None = Header(default=None)):
        if not await app.state.dispatcher_access(authorization):
            raise HTTPException(401, "Dispatcher credentials required")
        return await asyncio.to_thread(journal.dead_letters)

    @app.get("/dispatcher/audit-head")
    async def audit_head(authorization: str | None = Header(default=None)):
        if not await app.state.dispatcher_access(authorization):
            raise HTTPException(401, "Dispatcher credentials required")
        try:
            records, digest = await asyncio.to_thread(journal.verify)
        except ValueError as exc:
            raise HTTPException(503, "The audit chain failed verification") from exc
        return {"records": records, "digest": digest}

    return app
