"""Combined Phase 0–3 application with driver-scoped Loop B endpoints."""

import json
import logging
import os
from html import escape

from fastapi import Depends, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool

from haulowl.infra.postgres_incident_store import PostgresIncidentStore
from haulowl.phase1.api import configured_charger_lookup, read_audio_body
from haulowl.phase1.ingestion import SpeechUnavailable
from haulowl.phase1.monitor import utcnow
from haulowl.phase2.api import authorized, create_app as create_recovery_app

from .corridor import FixtureTruckRouting, MemoryCorridor, PostGISCorridor
from .language import EspeakSynthesizer, LLMExplanationFormatter, driver_confirmation, driver_intent
from .models import Language, StopCard, StopPolicy, TripRoute
from .planning import FoodRestAgent, FuelChargingAgent
from .seed import corridor_pois
from .service import CorridorChargerLookup, DriverStopService, StopConflict, StopDependencyUnavailable

log = logging.getLogger(__name__)


class DriverText(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    text: str = Field(min_length=1, max_length=8000)
    language: Language = "ta"


class StopDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    accepted: StrictBool


def create_app(
    *, inventory=None, truck_routing=None, synthesizer=None, formatter=None, stop_policy=None,
    driver_tokens=None, clock=utcnow, **phase2,
):
    sessions = {}
    fallback = phase2.pop("chargers", None)
    lookup = CorridorChargerLookup(
        sessions, fallback if fallback is not None else configured_charger_lookup(), clock,
    )
    app = create_recovery_app(clock=clock, chargers=lookup, **phase2)
    app.title = "HaulOwl Fleet Recovery and Driver Co-Pilot"
    incidents = app.state.incidents
    if inventory is None:
        inventory = (
            PostGISCorridor(incidents.dsn) if isinstance(incidents, PostgresIncidentStore)
            else MemoryCorridor(corridor_pois(clock()))
        )
    if synthesizer is None and (executable := os.getenv("HAULOWL_ESPEAK_EXECUTABLE")):
        synthesizer = EspeakSynthesizer(executable)
    if formatter is None and (url := os.getenv("HAULOWL_STOP_LLM_URL")):
        formatter = LLMExplanationFormatter(
            url, os.environ["HAULOWL_STOP_LLM_MODEL"], os.getenv("HAULOWL_STOP_LLM_TOKEN", ""),
        )
    if stop_policy is None:
        stop_policy = StopPolicy.model_validate_json(os.getenv("HAULOWL_STOP_POLICY", "{}"))
    if driver_tokens is None:
        driver_tokens = json.loads(os.getenv("HAULOWL_DRIVER_TOKENS") or "{}")
    if not isinstance(driver_tokens, dict) or not all(isinstance(token, str) and token for token in driver_tokens.values()):
        raise ValueError("Driver tokens must map vehicle IDs to nonempty secrets")
    fuel = FuelChargingAgent(inventory, truck_routing or FixtureTruckRouting(), stop_policy)
    lookup.agent = fuel
    service = DriverStopService(
        app.state.bus, app.state.monitoring, fuel, FoodRestAgent(stop_policy), stop_policy, clock, sessions, formatter,
    )
    app.state.driver_stops = service
    app.state.driver_tokens = driver_tokens
    app.state.corridor_inventory = inventory
    app.state.stop_policy = stop_policy
    ingestion = app.state.ingestion

    async def driver_access(vehicle_id: str, authorization: str | None = Header(default=None)):
        if authorized(authorization, driver_tokens.get(vehicle_id)):
            return
        account_access = getattr(app.state, "account_vehicle_access", None)
        if account_access and await account_access(vehicle_id, authorization):
            return
        raise HTTPException(401, "Vehicle driver credentials required")

    app.state.driver_access = driver_access
    app.state.stop_synthesizer = synthesizer
    access = [Depends(driver_access)]
    base = "/driver/{vehicle_id}/stops"

    @app.exception_handler(StopConflict)
    async def stop_conflict(request, exc):
        return JSONResponse(status_code=409, content={"detail": str(exc)})

    @app.exception_handler(StopDependencyUnavailable)
    async def dependency_error(request, exc):
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    async def find(vehicle_id, proposal_id=None):
        try:
            card = await service.inspect(vehicle_id)
        except KeyError as exc:
            raise HTTPException(404, "Stop proposal was not found") from exc
        if proposal_id is not None and card.proposal_id != proposal_id:
            raise HTTPException(404, "Stop proposal was not found")
        return card

    @app.put("/driver/{vehicle_id}/route", response_model=TripRoute, dependencies=access)
    async def assign(vehicle_id: str, body: TripRoute):
        try:
            return await service.assign(vehicle_id, body)
        except KeyError as exc:
            raise HTTPException(404, "Shipment profile was not found") from exc

    @app.get(base, response_model=StopCard, dependencies=access)
    async def latest(vehicle_id: str):
        return await find(vehicle_id)

    @app.post(base + "/text", response_model=StopCard, dependencies=access)
    async def text(vehicle_id: str, body: DriverText):
        try:
            return await service.request(vehicle_id, driver_intent(body.text), body.language)
        except KeyError as exc:
            raise HTTPException(404, "Shipment profile was not found") from exc

    async def transcribe(request, language):
        raw = await read_audio_body(request, ingestion.max_audio_bytes)
        return await ingestion.recognize_audio(raw, language)

    @app.post(base + "/audio", response_model=StopCard, dependencies=access)
    async def audio(vehicle_id: str, request: Request, language: Language = "ta"):
        result = await transcribe(request, language)
        try:
            return await service.request(vehicle_id, driver_intent(result.text, result.translated_text), language)
        except KeyError as exc:
            raise HTTPException(404, "Shipment profile was not found") from exc

    @app.get(base + "/{proposal_id}/card", response_class=HTMLResponse, dependencies=access)
    async def card_html(vehicle_id: str, proposal_id: str):
        card = await find(vehicle_id, proposal_id)
        tamil = card.language == "ta"
        heading = "பயண நிறுத்தம்" if tamil else "Trip stop"
        status = {
            "awaiting_confirmation": ("உறுதிப்படுத்தவும்", "Awaiting your confirmation"),
            "unavailable": ("இடம் கிடைக்கவில்லை", "Stop unavailable"),
            "confirmed": ("உறுதிப்படுத்தப்பட்டது", "Confirmed"),
            "declined": ("நிராகரிக்கப்பட்டது", "Declined"),
            "expired": ("நேரம் முடிந்தது", "Expired"),
        }[card.status][0 if tamil else 1]
        items = "".join(f"<li>{escape(point.name)}</li>" for point in card.plan.waypoints)
        stops = f"<ol>{items}</ol>" if items else ""
        return HTMLResponse(
            f'<article lang="{card.language}"><h1>{heading}</h1><p>{escape(card.explanation)}</p>'
            f'{stops}<p role="status">{status}</p></article>',
            headers={"Cache-Control": "no-store"},
        )

    @app.get(base + "/{proposal_id}/speech", dependencies=access)
    async def speak(vehicle_id: str, proposal_id: str):
        card = await find(vehicle_id, proposal_id)
        if synthesizer is None:
            raise SpeechUnavailable("Speech synthesis is unavailable")
        try:
            wav = await synthesizer.synthesize(card.explanation, card.language)
        except Exception as exc:
            log.warning("stop_speech_synthesis_failed", exc_info=True)
            raise SpeechUnavailable("Speech synthesis failed") from exc
        return Response(wav, media_type="audio/wav", headers={"Cache-Control": "no-store"})

    @app.post(base + "/{proposal_id}/confirmation", response_model=StopCard, dependencies=access)
    async def confirm(vehicle_id: str, proposal_id: str, body: StopDecision):
        try:
            return await service.confirm(vehicle_id, proposal_id, body.accepted)
        except KeyError as exc:
            raise HTTPException(404, "Shipment profile was not found") from exc

    @app.post(base + "/{proposal_id}/confirmation/audio", response_model=StopCard, dependencies=access)
    async def confirm_audio(vehicle_id: str, proposal_id: str, request: Request, language: Language = "ta"):
        await find(vehicle_id, proposal_id)
        result = await transcribe(request, language)
        return await service.confirm(vehicle_id, proposal_id, driver_confirmation(result.text))

    return app
