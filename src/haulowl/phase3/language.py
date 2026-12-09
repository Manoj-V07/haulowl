"""Driver intent, controlled bilingual copy, and optional speech/LLM adapters."""

import asyncio
import re
import subprocess
import unicodedata
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from haulowl.infra.observed import observed

from haulowl.phase1.monitor import InputError

from .models import StopIntent


def driver_intent(text, translation=None):
    normalized = unicodedata.normalize("NFC", f"{text} {translation or ''}".casefold())
    diesel = re.search(r"\bdiesel\b|டீசல|டீஸல", normalized)
    charge = re.search(r"\b(?:charge|charging|charger|top[- ]?up)\b|சார்ஜ்|சார்ஜிங்|மின்னேற்ற", normalized)
    if diesel and charge:
        raise InputError("Specify either diesel or charging")
    fuel = re.search(r"\b(?:fuel|refuel|gas station)\b|எரிபொருள்", normalized)
    energy = "diesel" if diesel else "charge" if charge else "auto" if fuel else None
    food = bool(re.search(
        r"\b(?:food|lunch|breakfast|dinner|meal|eat|restaurant|dhaba)\b|சாப்பா|சாப்பி|உணவு|மதிய|பசிய",
        normalized,
    ))
    match = re.search(r"(\d+(?:\.\d+)?)\s*[- ]?\s*(minutes?|mins?\b|hours?|hrs?\b|நிமிட|மணி)", normalized)
    rest_requested = re.search(r"\b(?:rest|sleep|break|parking|overnight)\b|ஓய்வு|தூங்க|நிறுத்த|பார்க்கிங்", normalized)
    rest = 30 if rest_requested else 0
    if match and rest_requested:
        unit = match.group(2)
        value = float(match.group(1))
        rest = round(value * 60) if unit.startswith(("h", "மணி")) else round(value)
        if not 1 <= rest <= 1440:
            raise InputError("Rest duration must be between 1 and 1440 minutes")
    if re.search(r"\b(?:non[- ]?veg(?:etarian)?|meat)\b|அசைவ", normalized):
        diet = "nonvegetarian"
    elif re.search(r"\bvegan\b|முழுச் சைவ", normalized):
        diet = "vegan"
    elif re.search(r"\b(?:veg|vegetarian)\b|சைவ", normalized):
        diet = "vegetarian"
    else:
        diet = None
    food = food or diet is not None
    if not (energy or food or rest):
        raise InputError("Ask for fuel, charging, food, or truck parking")
    return StopIntent(energy=energy, food=food, diet=diet, rest_minutes=rest)


def driver_confirmation(text):
    text = unicodedata.normalize("NFC", text.casefold()).strip(" .!?।")
    if text in {"yes", "confirm", "yes please", "ஆம்", "ஆமாம்", "சரி", "உறுதி செய்"}:
        return True
    if text in {"no", "cancel", "no thanks", "இல்லை", "வேண்டாம்", "ரத்து செய்"}:
        return False
    raise InputError("Respond with an explicit yes or no")


def explanation_lines(plan, language):
    tamil = language == "ta"
    if not plan.waypoints:
        return ["பாதுகாப்பான நிறுத்தம் கிடைக்கவில்லை." if tamil else "No stop meets the current range and access requirements."]
    first = plan.waypoints[0]
    energy = {"diesel": "டீசல் நிரப்புங்கள்", "charge": "சார்ஜ் செய்யுங்கள்"} if tamil else {
        "diesel": "Refuel with diesel", "charge": "Charge the truck",
    }
    lines = []
    if first.action in energy:
        lines.append(f"{first.name} நிலையத்தில் {energy[first.action]}." if tamil else
                     f"{energy[first.action]} at {first.name}.")
    if plan.kind == "split":
        lines.append("மீதமுள்ள பயண தூரம் இரண்டாவது நிறுத்தத்திற்குப் போதாது." if tamil else
                     "The second stop is beyond your current safe range.")
    if plan.verified_parking:
        lot = plan.waypoints[-1].name
        if plan.dining_name:
            lines.append(f"{lot} சரிபார்க்கப்பட்ட லாரி நிறுத்துமிடம். {plan.dining_name} உணவுக்கு அருகில் உள்ளது." if tamil else
                         f"Use verified truck parking at {lot} for your meal at {plan.dining_name}.")
        else:
            lines.append(f"{lot} சரிபார்க்கப்பட்ட லாரி நிறுத்துமிடம். அங்கு ஓய்வெடுங்கள்." if tamil else
                         f"Rest at verified truck parking at {lot}.")
    if plan.avoided_complaints:
        labels = {
            "hygiene": ("சுத்தம்", "hygiene"), "parking": ("நிறுத்துமிடம்", "parking"), "safety": ("பாதுகாப்பு", "safety"),
        }
        topics = ", ".join(labels[key][0 if tamil else 1] for key in sorted(plan.avoided_complaints))
        lines.append(f"அருகிலுள்ள மாற்று இடத்தில் {topics} குறித்த புகார்கள் மீண்டும் பதிவாகியுள்ளன." if tamil else
                     f"Recent reviews near the closer station repeatedly report {topics} problems.")
    if plan.avoided_unverified_parking:
        lines.append("அருகிலுள்ள நிலையத்தின் லாரி நிறுத்துமிடம் சரிபார்க்கப்படவில்லை." if tamil else
                     "Truck parking at the closer station is unverified.")
    if plan.unmet_food_rest:
        lines.append("உணவு அல்லது ஓய்வுக்குப் பொருத்தமான இடம் கிடைக்கவில்லை." if tamil else
                     "No food or rest stop meets your requirements on this route.")
    return lines


class LLMExplanationFormatter:
    """Let a model emphasize the relevant facts using only planner-authored sentences."""

    def __init__(self, url, model, token="", transport=None):
        self.url, self.model, self.token, self.transport = url, model, token, transport

    @observed("llm.format_explanation")
    async def format(self, lines, language):
        if len(lines) < 2:
            return " ".join(lines)
        async with httpx.AsyncClient(timeout=2, transport=self.transport) as client:
            response = await client.post(
                self.url, headers={"Authorization": f"Bearer {self.token}"} if self.token else {},
                json={"model": self.model, "messages": [
                    {"role": "system", "content": (
                        "Order the driver-facing sentences for clarity. Return a space-separated list of all "
                        "sentence numbers starting with 0. Keep the first sentence first. Never rewrite text."
                    )},
                    {"role": "user", "content": f"{language}\n" + "\n".join(
                        f"{i}. {line}" for i, line in enumerate(lines)
                    )},
                ]},
            )
            response.raise_for_status()
            order = [int(value) for value in response.json()["choices"][0]["message"]["content"].split()]
        if order[:1] != [0] or sorted(order) != list(range(len(lines))):
            raise ValueError("Formatter must preserve every verified sentence")
        return " ".join(lines[index] for index in order)


class EspeakSynthesizer:
    """Speak UTF-8 Tamil or English using the local eSpeak NG engine."""

    def __init__(self, executable):
        self.executable = executable
        self.slots = asyncio.Semaphore(2)

    @observed("speech.synthesize")
    async def synthesize(self, text, language):
        async with self.slots:
            wav = await asyncio.to_thread(self.render, text, language)
        if not wav.startswith(b"RIFF") or wav[8:12] != b"WAVE":
            raise ValueError("Synthesizer returned invalid WAV audio")
        return wav

    def render(self, text, language):
        with TemporaryDirectory(prefix="haulowl-tts-") as directory:
            target = Path(directory) / "speech.wav"
            subprocess.run(
                [self.executable, "-b", "1", "-v", language, "-w", str(target), "--stdin"],
                input=text.encode("utf-8"), capture_output=True, check=True, timeout=10,
            )
            return target.read_bytes()
