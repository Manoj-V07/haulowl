"""Shared asynchronous ingestion for FastAPI and MQTT."""

import asyncio
import base64
import binascii
import logging
from datetime import datetime
from uuid import uuid4

from pydantic import BaseModel, Field

from haulowl.infra.observed import observed

from haulowl.schemas.events import (
    DriverReport, DriverReportReceived, GeoLocation, TelemetryAccepted, TelemetryReceived, TelemetryTick,
)
from haulowl.schemas.incident import IncidentDomain

from .driver_intent import ReportText, normalize_report
from .monitor import InputError, utcnow

log = logging.getLogger(__name__)

TELEMETRY_TOPIC = "haulowl/telemetry"
TEXT_TOPIC = "haulowl/driver/text"
REPORT_TOPIC = "haulowl/driver/report"
AUDIO_TOPIC = "haulowl/driver/audio"
TOPICS = (TELEMETRY_TOPIC, TEXT_TOPIC, REPORT_TOPIC, AUDIO_TOPIC)


class TextSubmission(ReportText):
    report_id: str = Field(min_length=1, max_length=128)
    vehicle_id: str = Field(min_length=1, max_length=128)
    timestamp: datetime
    location: GeoLocation | None = None


class AudioSubmission(BaseModel):
    report_id: str = Field(min_length=1, max_length=128)
    vehicle_id: str = Field(min_length=1, max_length=128)
    timestamp: datetime
    location: GeoLocation | None = None
    language: str = Field(default="ta", pattern="^(ta|en)$")
    reported_domain: IncidentDomain | None = None


class MqttAudioSubmission(AudioSubmission):
    audio_base64: str = Field(min_length=1)


class SpeechUnavailable(RuntimeError):
    """The configured speech adapter could not transcribe."""


class Ingestion:
    def __init__(self, bus, clock=utcnow, *, recognizer=None, max_audio_bytes=10 * 1024 * 1024):
        self.bus = bus
        self.clock = clock
        self.recognizer = recognizer
        self.max_audio_bytes = max_audio_bytes

    async def telemetry(self, tick, *, replay=False):
        event = TelemetryReceived(
            event_id=str(uuid4()), vehicle_id=tick.vehicle_id, emitted_at=self.clock(), tick=tick,
        )
        await self.bus.publish(event, raise_on_error=True)
        if event.payload["disposition"] == "processed":
            await self.bus.publish(TelemetryAccepted(
                event_id=f"{event.event_id}:accepted", vehicle_id=tick.vehicle_id, emitted_at=self.clock(), tick=tick,
                replay=replay,
            ))
        return event.payload["disposition"]

    async def report(self, report):
        event = DriverReportReceived(
            event_id=str(uuid4()), vehicle_id=report.vehicle_id, emitted_at=self.clock(), report=report,
        )
        await self.bus.publish(event, raise_on_error=True)
        return event.payload["disposition"]

    async def text(self, submission):
        reports = normalize_report(
            submission, report_id=submission.report_id, vehicle_id=submission.vehicle_id,
            timestamp=submission.timestamp, location=submission.location,
        )
        return [await self.report(report) for report in reports]

    async def mqtt_message(self, topic, payload):
        if topic == TELEMETRY_TOPIC:
            return await self.telemetry(TelemetryTick.model_validate_json(payload))
        if topic == TEXT_TOPIC:
            return await self.text(TextSubmission.model_validate_json(payload))
        if topic == REPORT_TOPIC:
            return await self.report(DriverReport.model_validate_json(payload))
        if topic == AUDIO_TOPIC:
            submission = MqttAudioSubmission.model_validate_json(payload)
            if len(submission.audio_base64) > 4 * ((self.max_audio_bytes + 2) // 3):
                raise InputError("Audio exceeds the configured size limit")
            try:
                audio = base64.b64decode(submission.audio_base64, validate=True)
            except (ValueError, binascii.Error) as exc:
                raise InputError("Audio must use valid base64") from exc
            return await self.audio(submission, audio)
        raise InputError("Unsupported ingest topic")

    async def audio(self, submission: AudioSubmission, audio: bytes):
        content = await self.recognize_audio(audio, submission.language)
        reports = normalize_report(
            content.model_copy(update={"reported_domain": submission.reported_domain or content.reported_domain}),
            report_id=submission.report_id, vehicle_id=submission.vehicle_id,
            timestamp=submission.timestamp, location=submission.location,
        )
        return [await self.report(report) for report in reports]

    @observed("speech.recognize")
    async def recognize_audio(self, audio: bytes, language: str):
        if not audio or len(audio) > self.max_audio_bytes:
            raise InputError("Audio body is empty or exceeds the configured size limit")
        if self.recognizer is None:
            raise SpeechUnavailable("Speech recognizer is unavailable")
        try:
            return await self.recognizer.transcribe(audio, language)
        except InputError:
            raise
        except Exception as exc:
            log.warning("speech_recognition_failed", extra={"error_type": type(exc).__name__})
            raise SpeechUnavailable("Speech recognition failed") from exc


async def consume_mqtt(ingestion, hostname, port, retry_seconds, *, username=None, password=None, tls_context=None):
    import aiomqtt

    while True:
        try:
            async with aiomqtt.Client(
                hostname, port, username=username, password=password, tls_context=tls_context,
            ) as client:
                for topic in TOPICS:
                    await client.subscribe(topic, qos=1)
                async for message in client.messages:
                    try:
                        await ingestion.mqtt_message(str(message.topic), message.payload)
                    except Exception as exc:
                        log.warning("mqtt_ingestion_failed", extra={
                            "topic": str(message.topic), "error_type": type(exc).__name__,
                        })
        except aiomqtt.MqttError:
            log.warning("mqtt_disconnected", extra={"hostname": hostname, "port": port})
            await asyncio.sleep(retry_seconds)
