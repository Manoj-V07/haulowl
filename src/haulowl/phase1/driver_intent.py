"""Tamil and English report normalization with explicit driver-selected intent support."""

import asyncio
import re
import unicodedata
from functools import cached_property
from io import BytesIO
from typing import Protocol

from pydantic import BaseModel, ConfigDict, Field

from haulowl.schemas.events import DriverReport
from haulowl.schemas.incident import IncidentDomain as Domain

from .monitor import InputError

# Canonical English phrases also support Tamil text submitted without ASR.
PHRASES = {
    Domain.MECHANICAL_BREAKDOWN: (
        ("engine won't restart", "engine won't restart"), ("won't start", "will not start"),
        ("breakdown", "Breakdown reported"), ("engine failure", "Engine failure"),
        ("வண்டி ஸ்டார்ட் ஆகல", "The truck won't start"),
        ("என்ஜினும் ஸ்டார்ட் ஆகல", "The engine won't restart"),
        ("எஞ்சின் பழுது", "Engine failure"),
    ),
    Domain.CARGO_THERMAL_FAULT: (
        ("cooling stopped", "Cooling stopped"), ("reefer fault", "Refrigeration fault"),
        ("temperature alarm", "Temperature alarm"), ("கூலிங் ஆஃப்", "Cooling stopped"),
        ("வெப்பநிலை", "Cargo temperature issue"),
    ),
    Domain.ENERGY_RANGE_RISK: (
        ("low battery", "Low battery"), ("range drop", "Range drop"),
        ("out of charge", "Out of charge"), ("சார்ஜ் குறைவு", "Low charge"),
    ),
    Domain.SECURITY_TAMPER: (
        ("tamper", "Tampering reported"), ("theft", "Theft reported"),
        ("seal broken", "Seal broken"), ("திருட்டு", "Theft reported"),
        ("சீல் உடைந்தது", "Seal broken"),
    ),
    Domain.ROUTE_SAFETY_DELAY: (
        ("road blocked", "Road blocked"), ("road closure", "Road closure"),
        ("சாலை அடைப்பு", "Road blocked"),
    ),
}
IMMOBILIZED = ("won't restart", "won't start", "will not start", "immobilized", "cannot move", "ஸ்டார்ட் ஆகல")
HAZARD = ("highway shoulder", "live lane", "blocking traffic", "unsafe shoulder", "போக்குவரத்து தடை")


class ReportText(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)

    text: str = Field(min_length=1, max_length=8000)
    translated_text: str | None = Field(default=None, min_length=1, max_length=8000)
    language: str = Field(default="en", min_length=2, max_length=16)
    reported_domain: Domain | None = None
    immobilized: bool | None = None
    roadside_hazard: bool | None = None


class SpeechRecognizer(Protocol):
    async def transcribe(self, audio: bytes, language: str) -> ReportText: ...


class WhisperRecognizer:
    """Translate speech using faster-whisper while retaining its original transcription."""

    def __init__(self, model: str):
        self.model_name = model
        self.lock = asyncio.Lock()

    @cached_property
    def model(self):
        from faster_whisper import WhisperModel

        return WhisperModel(self.model_name, device="cpu", compute_type="int8")

    def recognize(self, audio, language):
        segments, info = self.model.transcribe(BytesIO(audio), language=language, vad_filter=True)
        raw = " ".join(segment.text.strip() for segment in segments).strip()
        if not raw:
            raise InputError("No speech recognized")
        translated = raw
        if info.language != "en":
            segments, _ = self.model.transcribe(
                BytesIO(audio), language=info.language, task="translate", vad_filter=True,
            )
            translated = " ".join(segment.text.strip() for segment in segments).strip() or None
        return ReportText(text=raw, translated_text=translated, language=info.language)

    async def transcribe(self, audio, language):
        async with self.lock:
            return await asyncio.to_thread(self.recognize, audio, language)


def normalize_report(content, *, report_id, vehicle_id, timestamp, location=None):
    normalized = unicodedata.normalize("NFC", content.text.lower().replace("’", "'"))
    english = (content.translated_text or "").lower().replace("’", "'")
    searchable = f"{normalized} {english}"
    matches = {
        domain: [label for phrase, label in phrases if re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", searchable)]
        for domain, phrases in PHRASES.items()
    }
    domains = [content.reported_domain] if content.reported_domain else [domain for domain in matches if matches[domain]]
    if not domains:
        raise InputError("Driver report intent is unclear. Supply reported_domain to confirm it.")
    reports = []
    for domain in domains:
        immobilized = content.immobilized
        if immobilized is None and domain == Domain.MECHANICAL_BREAKDOWN:
            immobilized = True if any(phrase in searchable for phrase in IMMOBILIZED) else None
        hazard = content.roadside_hazard
        if hazard is None:
            hazard = True if any(phrase in searchable for phrase in HAZARD) else None
        translation = content.translated_text or (
            content.text if content.language.startswith("en") else
            ". ".join(dict.fromkeys(matches[domain])) or f"Driver reported {domain.value.lower().replace('_', ' ')}"
        )
        reports.append(DriverReport(
            report_id=f"{report_id}:{domain.value}", vehicle_id=vehicle_id, timestamp=timestamp,
            location=location, language=content.language, raw_transcript=content.text,
            translated_text=translation, reported_domain=domain,
            immobilized=immobilized, roadside_hazard=hazard,
        ))
    return reports
