"""Small deterministic local extractor for email actions and commercial signals.

This module handles text already fetched in memory. It has no network, file or model calls.
Its output is a review aid, never an instruction to mutate CRM records automatically.
"""

from __future__ import annotations

import re

ACTION_RE = re.compile(
    r"\b(send|share|draft|review|prepare|introduce|schedule|book|confirm|follow up|"
    r"check in|circle back|provide|deliver|arrange|discuss|decide|approve|sign)\b",
    re.IGNORECASE,
)
COMMERCIAL_SIGNALS: dict[str, re.Pattern[str]] = {
    "commercial_intent": re.compile(
        r"\b(proposal|mandate|engagement|retainer|commercial terms|pricing|budget|"
        r"investment|funding|fundraise|acquisition|partnership|pilot|scope of work)\b", re.I
    ),
    "negotiation": re.compile(r"\b(negotiate|negotiation|counteroffer|terms|valuation|fee)\b", re.I),
    "commitment": re.compile(r"\b(agreed|committed|we will|i will|next step|action item)\b", re.I),
}
NOISE_RE = re.compile(r"\b(unsubscribe|privacy policy|do not reply|automated message|newsletter)\b", re.I)


class LocalGmailActionExtractor:
    """Return short, deduplicated action sentences without retaining the input text."""

    name = "vex-local-email-rules-v1"

    def __call__(self, body: str) -> list[str]:
        actions: list[str] = []
        for sentence in re.split(r"(?<=[.!?])\s+|\n+", body or ""):
            candidate = " ".join(sentence.split()).strip(" -*\t")
            if not 12 <= len(candidate) <= 500 or NOISE_RE.search(candidate):
                continue
            if not ACTION_RE.search(candidate):
                continue
            if candidate.casefold() not in {item.casefold() for item in actions}:
                actions.append(candidate)
            if len(actions) == 20:
                break
        return actions

    @staticmethod
    def commercial_signals(text: str) -> list[str]:
        return [name for name, pattern in COMMERCIAL_SIGNALS.items() if pattern.search(text or "")]
