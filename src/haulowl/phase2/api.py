"""FastAPI entry point for Phase 1 ingestion and the Phase 2 dispatcher workflow."""

import asyncio
import logging
import math
import os
import secrets
from contextlib import asynccontextmanager

from anyio import CancelScope
from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from haulowl.infra.hybrid_store import HybridIncidentStore, HybridResourceLockManager
from haulowl.infra.lock_manager import SQLiteResourceLockManager
from haulowl.infra.mongodb_incident_store import MongoIncidentStore
from haulowl.infra.mongodb_lock_manager import MongoResourceLockManager
from haulowl.infra.postgres_incident_store import PostgresIncidentStore
from haulowl.infra.postgres_lock_manager import PostgresResourceLockManager
from haulowl.phase1.api import create_app as create_monitoring_app
from haulowl.phase1.monitor import utcnow

from .booking import LocalBookingGateway, WebhookBookingGateway
from .discovery import CorridorRouting, MemoryRegistry, PostGISRegistry, ResourceDiscoveryAgent
from .models import ProviderUpdate
from .planning import AlternativeLogisticsAgent
from .saga import RecoveryConflict, RescueCoordinationAgent
from .seed import corridor_providers, seed_postgis
from .service import RecoveryService

log = logging.getLogger(__name__)


class Approval(BaseModel):
    plan_id: str = Field(min_length=1, max_length=128)
    approved_backup_plan_ids: set[str] = Field(default_factory=set, max_length=100)


def authorized(header, token):
    return bool(token and header and secrets.compare_digest(header.encode(), f"Bearer {token}".encode()))


def dispatcher_socket_credentials(websocket):
    authorization = websocket.headers.get("authorization")
    protocols = websocket.scope.get("subprotocols", [])
    if not authorization and len(protocols) == 2 and protocols[0] == "haulowl.session":
        return f"Bearer {protocols[1]}", protocols[0]
    if not authorization and (token := websocket.query_params.get("token")):
        authorization = f"Bearer {token}"
    return authorization, None


def create_app(
    *, registry=None, routing=None, locks=None, gateway=None, checkpointer=None, clock=utcnow,
    dispatcher_token=None, provider_token=None, watchdog_seconds=None, acceptance_seconds=None, **phase1,
) -> FastAPI:
    app = create_monitoring_app(clock=clock, **phase1)
    app.title = "HaulOwl Loop A Recovery"
    incidents = app.state.incidents
    if isinstance(incidents, PostgresIncidentStore):
        if registry is None:
            seed_postgis(incidents.dsn)
            registry = PostGISRegistry(incidents.dsn)
    elif registry is None:
        registry = MemoryRegistry(corridor_providers())
    own_locks = locks is None
    if locks is None:
        if isinstance(incidents, PostgresIncidentStore):
            locks = PostgresResourceLockManager(incidents.dsn)
        elif isinstance(incidents, HybridIncidentStore):
            locks = HybridResourceLockManager(
                SQLiteResourceLockManager(os.getenv("HAULOWL_RESCUE_LOCK_PATH", "haulowl-rescue-locks.db")),
                incidents.coordinator,
            )
        elif isinstance(incidents, MongoIncidentStore):
            locks = MongoResourceLockManager(incidents.manager)
        else:
            locks = SQLiteResourceLockManager(os.getenv("HAULOWL_RESCUE_LOCK_PATH", "haulowl-rescue-locks.db"))
    if gateway is None and (url := os.getenv("HAULOWL_BOOKING_GATEWAY_URL")):
        gateway = WebhookBookingGateway(url, os.getenv("HAULOWL_BOOKING_GATEWAY_TOKEN", ""))
    elif gateway is None and (
        os.getenv("HAULOWL_LOCAL_BOOKING_GATEWAY") == "1"
        or (os.getenv("HAULOWL_LOCAL_BOOKING_GATEWAY") is None and "PYTEST_CURRENT_TEST" not in os.environ)
    ):
        gateway = LocalBookingGateway()
    dispatcher_token = dispatcher_token or os.getenv("HAULOWL_DISPATCHER_TOKEN")
    provider_token = provider_token or os.getenv("HAULOWL_PROVIDER_CALLBACK_TOKEN")
    app.state.dispatcher_token = dispatcher_token
    app.state.provider_token = provider_token
    app.state.recovery_registry = registry

    async def dispatcher_access(authorization):
        if authorized(authorization, dispatcher_token):
            return True
        staff = getattr(app.state, "staff_access", None)
        return bool(staff and await staff.role_for(authorization) == "dispatcher")

    app.state.dispatcher_access = dispatcher_access
    if watchdog_seconds is None:
        watchdog_seconds = float(os.getenv("HAULOWL_RESCUE_WATCHDOG_SECONDS", "2"))
    if acceptance_seconds is None:
        acceptance_seconds = float(os.getenv("HAULOWL_RESCUE_ACCEPTANCE_SECONDS", "120"))
    if any(not math.isfinite(value) or value <= 0 for value in (watchdog_seconds, acceptance_seconds)):
        raise ValueError("Recovery watchdog and acceptance durations must be finite and positive")

    def initialize(saver):
        saga = RescueCoordinationAgent(
            incidents, locks, gateway, saver, clock, acceptance_seconds=acceptance_seconds,
        )
        service = RecoveryService(
            app.state.bus, incidents, ResourceDiscoveryAgent(registry, routing or CorridorRouting()),
            AlternativeLogisticsAgent(), saga, clock,
        )
        app.state.recovery = service

    if checkpointer is not None:
        initialize(checkpointer)

    async def watch():
        while True:
            try:
                await app.state.recovery.watch()
            except Exception:
                log.exception("recovery_watchdog_cycle_failed")
            await asyncio.sleep(watchdog_seconds)

    previous_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def running():
        async with previous_lifespan(app):
            task = asyncio.create_task(watch())
            try:
                yield
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    @asynccontextmanager
    async def lifespan(_):
        try:
            if checkpointer is None:
                from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

                async with AsyncSqliteSaver.from_conn_string(
                    os.getenv("HAULOWL_RESCUE_CHECKPOINT_PATH", "haulowl-rescue-checkpoints.db"),
                ) as saver:
                    await saver.setup()
                    initialize(saver)
                    async with running():
                        yield
            else:
                async with running():
                    yield
        finally:
            if own_locks and isinstance(locks, (SQLiteResourceLockManager, HybridResourceLockManager)):
                await asyncio.to_thread(locks.close)

    app.router.lifespan_context = lifespan

    @app.exception_handler(RecoveryConflict)
    async def conflict(request, exc):
        from fastapi.responses import JSONResponse

        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.get("/incidents/{incident_id}/plans")
    async def inspect(incident_id: str, authorization: str | None = Header(default=None)):
        if not await dispatcher_access(authorization):
            raise HTTPException(401, "Dispatcher credentials required")
        try:
            return await app.state.recovery.inspection(incident_id)
        except KeyError as exc:
            raise HTTPException(404, "Incident was not found") from exc

    @app.post("/incidents/{incident_id}/approve-plan")
    async def approve(incident_id: str, body: Approval, authorization: str | None = Header(default=None)):
        if not await dispatcher_access(authorization):
            raise HTTPException(401, "Dispatcher credentials required")
        recovery = app.state.recovery
        try:
            execution = await recovery.approve(incident_id, body.plan_id, body.approved_backup_plan_ids)
        except KeyError as exc:
            raise HTTPException(404, "Incident was not found") from exc
        return recovery.public_execution(execution)

    @app.post("/incidents/{incident_id}/provider-events")
    async def provider_event(incident_id: str, body: ProviderUpdate, authorization: str | None = Header(default=None)):
        if not authorized(authorization, provider_token):
            raise HTTPException(401, "Provider callback credentials required")
        recovery = app.state.recovery
        try:
            execution = await recovery.provider_update(incident_id, body)
        except KeyError as exc:
            raise HTTPException(404, "Recovery execution was not found") from exc
        return {"saga_id": execution.saga_id, "state": execution.state}

    @app.websocket("/incidents/{incident_id}/plans/ws")
    async def feed(websocket: WebSocket, incident_id: str):
        auth_header, subprotocol = dispatcher_socket_credentials(websocket)
        if not await dispatcher_access(auth_header):
            await websocket.close(code=1008)
            return
        recovery = app.state.recovery
        async with recovery.lock:
            try:
                snapshot = await recovery.inspection(incident_id)
            except KeyError:
                await websocket.close(code=1008)
                return
            queue = asyncio.Queue(maxsize=1)
            recovery.listeners.setdefault(incident_id, set()).add(queue)
        receive = update = None
        try:
            await websocket.accept(subprotocol=subprotocol)
            await websocket.send_json(snapshot)
            receive = asyncio.create_task(websocket.receive())
            update = asyncio.create_task(queue.get())
            while True:
                done, _ = await asyncio.wait((receive, update), return_when=asyncio.FIRST_COMPLETED)
                if receive in done:
                    if receive.result()["type"] == "websocket.disconnect":
                        break
                    receive = asyncio.create_task(websocket.receive())
                if update in done:
                    await websocket.send_json(update.result())
                    update = asyncio.create_task(queue.get())
        except WebSocketDisconnect:
            pass
        finally:
            pending = [task for task in (receive, update) if task is not None]
            for task in pending:
                task.cancel()
            listeners = recovery.listeners[incident_id]
            listeners.discard(queue)
            if not listeners:
                del recovery.listeners[incident_id]
            if pending:
                with CancelScope(shield=True):
                    await asyncio.gather(*pending, return_exceptions=True)

    return app
