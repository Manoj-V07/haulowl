"""Recency-weighted recurring complaints from a bilingual phrase classifier."""

import math
import re
import unicodedata

PATTERNS = {
    "hygiene": r"\b(?:dirty|unclean|filthy|cockroaches?|food poisoning|poor hygiene)\b|அசுத்தம்|சுத்தமில்லை|அழுக்கு",
    "parking": r"\b(?:no (?:truck )?parking|parking (?:full|unverified|too tight)|tight parking)\b|பார்க்கிங் இல்லை",
    "safety": r"\b(?:unsafe|theft|stolen|poor lighting|unlit|harassment)\b|பாதுகாப்பில்லை|திருட்டு",
}
PATTERNS = {category: re.compile(pattern) for category, pattern in PATTERNS.items()}
NEGATION = re.compile(r"\b(?:no|not|never|without)\s+(?:(?:reports?|signs?|issues?)\s+of\s+)?$")


def review_patterns(reviews, now):
    latest = {}
    for review in reviews:
        if review.created_at <= now and (
            review.review_id not in latest or review.created_at > latest[review.review_id].created_at
        ):
            latest[review.review_id] = review
    weights = {category: [] for category in PATTERNS}
    for review in latest.values():
        days = (now - review.created_at).total_seconds() / 86_400
        if days > 90:
            continue
        text = unicodedata.normalize("NFC", review.text.casefold())
        for category, pattern in PATTERNS.items():
            if any(not NEGATION.search(text[:match.start()]) for match in pattern.finditer(text)):
                weights[category].append(math.exp2(-days / 30))
    return {category: round(sum(values), 3) for category, values in weights.items() if len(values) >= 2}
