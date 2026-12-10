"""Combined fleet runtime with navigation, safety alerts, and authenticated decisions."""

import asyncio
import json
import logging
import os
from contextlib import asynccontextmanager

from anyio import CancelScope
from fastapi import Depends, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response

from haulowl.infra.postgres_incident_store import PostgresIncidentStore
from haulowl.phase1.api import read_audio_body
from haulowl.phase1.ingestion import SpeechUnavailable
from haulowl.phase1.monitor import utcnow
from haulowl.phase2.api import authorized
from haulowl.phase3.api import DriverText, StopDecision, create_app as create_stop_app
from haulowl.phase3.language import driver_confirmation
from haulowl.phase3.models import Language
from haulowl.phase3.service import StopConflict, StopDependencyUnavailable

from .guidance import RouteGuidanceAgent
from .models import NavigationPolicy, NavigationView, SafetyBatch
from .routing import FixtureNavigation, ValhallaNavigation, VettedReturnPath
from .safety import HTTPSafetyFeed, MemorySafetyFeed, PostGISSafetyFeed, RouteSafetyAgent
from .scanner import RouteSafetyService
from .state import MemoryNavigationStore, RedisNavigationStore

log = logging.getLogger(__name__)


def create_app(
    *, navigation_store=None, navigation_router=None, safety_feed=None, safety_source=None,
    navigation_policy=None, safety_token=None, clock=utcnow, **phase3,
):
    app = create_stop_app(clock=clock, **phase3)
    app.title = "HaulOwl Fleet Recovery and Route Guidance"
    owns_store = navigation_store is None
    owns_source = safety_source is None
    if navigation_store is None:
        url = os.getenv("HAULOWL_NAVIGATION_REDIS_URL") or os.getenv("HAULOWL_REDIS_URL")
        navigation_store = RedisNavigationStore(url) if url else MemoryNavigationStore()
    if navigation_policy is None:
        navigation_policy = NavigationPolicy.model_validate_json(os.getenv("HAULOWL_NAVIGATION_POLICY", "{}"))
    if navigation_router is None:
        if url := os.getenv("HAULOWL_VALHALLA_URL"):
            navigation_router = ValhallaNavigation(
                url, token=os.getenv("HAULOWL_VALHALLA_TOKEN"), timeout=navigation_policy.dependency_seconds,
            )
        else:
            paths = json.loads(os.getenv("HAULOWL_VETTED_RETURN_PATHS", "[]"))
            navigation_router = FixtureNavigation([VettedReturnPath.model_validate(path) for path in paths])
    if safety_feed is None:
        incidents = app.state.incidents
        safety_feed = PostGISSafetyFeed(incidents.dsn) if isinstance(incidents, PostgresIncidentStore) else MemorySafetyFeed()
    if safety_source is None and (url := os.getenv("HAULOWL_SAFETY_FEED_URL")):
        safety_source = HTTPSafetyFeed(url, os.getenv("HAULOWL_SAFETY_FEED_TOKEN"), navigation_policy.dependency_seconds)
    safety_token = safety_token or os.getenv("HAULOWL_SAFETY_PROVIDER_TOKEN")
    dispatcher_token = phase3.get("dispatcher_token") or os.getenv("HAULOWL_DISPATCHER_TOKEN")

    guidance = RouteGuidanceAgent(
        app.state.bus, app.state.driver_stops, navigation_store, navigation_router, navigation_policy, clock,
    )
    scanner = RouteSafetyService(guidance, RouteSafetyAgent(safety_feed, navigation_policy))
    guidance.scanner = scanner
    app.state.navigation, app.state.route_safety = guidance, scanner
    app.state.safety_feed = safety_feed
    app.state.safety_token = safety_token
    app.state.navigation_policy = navigation_policy
    cors_origins = [
        origin.strip()
        for origin in os.getenv(
            "HAULOWL_CORS_ORIGINS",
            "http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173,http://127.0.0.1:4173,http://localhost:8081,http://127.0.0.1:8081,http://localhost:19006,http://127.0.0.1:19006",
        ).split(",")
        if origin.strip()
    ]
    cors_origin_regex = os.getenv("HAULOWL_CORS_ORIGIN_REGEX") or None
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins,
        allow_origin_regex=cors_origin_regex,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    access = [Depends(app.state.driver_access)]
    base = "/driver/{vehicle_id}/navigation"
    ingestion = app.state.ingestion

    async def periodic_scan():
        while True:
            if safety_source:
                try:
                    async with asyncio.timeout(navigation_policy.dependency_seconds):
                        hazards = await safety_source.fetch()
                        await safety_feed.ingest(hazards)
                except Exception:
                    log.warning("live_safety_feed_refresh_failed", exc_info=True)
            await scanner.scan_all(force=safety_source is not None)
            await asyncio.sleep(navigation_policy.scan_seconds)

    previous_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(_):
        try:
            async with previous_lifespan(app):
                await guidance.restore()
                task = asyncio.create_task(periodic_scan())
                try:
                    yield
                finally:
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
        finally:
            if owns_source and safety_source:
                await safety_source.close()
            if owns_store:
                await navigation_store.close()

    app.router.lifespan_context = lifespan

    @app.post("/navigation/safety-feed", status_code=202)
    async def ingest_safety(body: SafetyBatch, authorization: str | None = Header(default=None)):
        if not authorized(authorization, safety_token):
            raise HTTPException(401, "Safety provider credentials required")
        try:
            await safety_feed.ingest(body.hazards)
        except Exception as exc:
            log.warning("safety_feed_ingestion_failed", exc_info=True)
            raise HTTPException(503, "Safety inventory update failed") from exc
        await scanner.scan_all(force=True)
        return {"accepted": len(body.hazards)}

    @app.get("/dispatcher/risks")
    async def dispatcher_risks(authorization: str | None = Header(default=None)):
        if not authorized(authorization, dispatcher_token):
            raise HTTPException(401, "Dispatcher credentials required")
        recovery = app.state.recovery
        async with recovery.lock:
            return sorted(recovery.risks.values(), key=lambda risk: (-risk.risk_score, -risk.assessed_at.timestamp()))

    @app.get(base, response_model=NavigationView, dependencies=access)
    async def inspect(vehicle_id: str):
        try:
            return await guidance.inspect(vehicle_id)
        except KeyError as exc:
            raise HTTPException(404, "Shipment profile was not found") from exc

    @app.websocket(base + "/ws")
    async def stream(websocket: WebSocket, vehicle_id: str):
        try:
            auth_header = websocket.headers.get("authorization")
            if not auth_header and (token := websocket.query_params.get("token")):
                auth_header = f"Bearer {token}"
            await app.state.driver_access(vehicle_id, auth_header)
            async with guidance.lock(vehicle_id):
                _, state = await guidance.context(vehicle_id)
                queue = asyncio.Queue(maxsize=1)
                guidance.listeners.setdefault(vehicle_id, set()).add(queue)
                snapshot = guidance.view(state).model_dump(mode="json")
        except (KeyError, HTTPException, StopConflict, StopDependencyUnavailable):
            await websocket.close(code=1008)
            return
        receive = update = None
        try:
            await websocket.accept()
            await websocket.send_json(snapshot)
            receive = asyncio.create_task(websocket.receive())
            update = asyncio.create_task(queue.get())
            while True:
                done, _ = await asyncio.wait((receive, update), return_when=asyncio.FIRST_COMPLETED)
                if receive in done:
                    if receive.result()["type"] == "websocket.disconnect":
                        return
                    receive = asyncio.create_task(websocket.receive())
                if update in done:
                    await websocket.send_json(update.result())
                    update = asyncio.create_task(queue.get())
        except WebSocketDisconnect:
            pass
        finally:
            listeners = guidance.listeners[vehicle_id]
            listeners.discard(queue)
            if not listeners:
                del guidance.listeners[vehicle_id]
            pending = [task for task in (receive, update) if task is not None]
            for task in pending:
                task.cancel()
            with CancelScope(shield=True):
                await asyncio.gather(*pending, return_exceptions=True)

    async def decide(vehicle, proposal, accepted):
        try:
            return await guidance.decide(vehicle, proposal, accepted)
        except KeyError as exc:
            raise HTTPException(404, "Shipment profile was not found") from exc

    @app.post(base + "/{proposal_id}/confirmation", response_model=NavigationView, dependencies=access)
    async def confirm(vehicle_id: str, proposal_id: str, body: StopDecision):
        return await decide(vehicle_id, proposal_id, body.accepted)

    @app.post(base + "/{proposal_id}/confirmation/text", response_model=NavigationView, dependencies=access)
    async def confirm_text(vehicle_id: str, proposal_id: str, body: DriverText):
        return await decide(vehicle_id, proposal_id, driver_confirmation(body.text))

    @app.post(base + "/{proposal_id}/confirmation/audio", response_model=NavigationView, dependencies=access)
    async def confirm_audio(vehicle_id: str, proposal_id: str, request: Request, language: Language = "ta"):
        raw = await read_audio_body(request, ingestion.max_audio_bytes)
        result = await ingestion.recognize_audio(raw, language)
        return await decide(vehicle_id, proposal_id, driver_confirmation(result.text))

    @app.get(base + "/alerts/{alert_id}/speech", dependencies=access)
    async def speech(vehicle_id: str, alert_id: str):
        state = await inspect(vehicle_id)
        alert = next((item for item in state.alerts if item.alert_id == alert_id), None)
        if alert is None:
            raise HTTPException(404, "Navigation alert was not found")
        synthesizer = app.state.stop_synthesizer
        if synthesizer is None:
            raise SpeechUnavailable("Speech synthesis is unavailable")
        try:
            wav = await synthesizer.synthesize(alert.text, alert.language)
        except Exception as exc:
            log.warning("navigation_speech_synthesis_failed", exc_info=True)
            raise SpeechUnavailable("Speech synthesis failed") from exc
        return Response(wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    from haulowl.ui_api import register_ui_routes
    register_ui_routes(app)

    return app
