"""
backend/scrubber.py — PII / secret scrubbing before sending data to LLMs
"""
from __future__ import annotations
import re

# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------

_PATTERNS = [
    # IPv4
    (re.compile(r'\b(?:\d{1,3}\.){3}\d{1,3}\b'), "<IP_REDACTED>"),
    # Email
    (re.compile(r'\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Z|a-z]{2,}\b'), "<EMAIL_REDACTED>"),
    # AWS keys
    (re.compile(r'(?:AKIA|AIPA|AIWA|ANPA|ANVA|ASIA)[0-9A-Z]{16}'), "<AWS_KEY_REDACTED>"),
    # Generic secrets: key=<value>
    (re.compile(r'(?i)(password|secret|token|apikey|api_key|passwd|pwd)\s*[=:]\s*\S+'), r"\1=<REDACTED>"),
    # Credit cards (basic Luhn-ish pattern)
    (re.compile(r'\b(?:\d[ -]?){13,16}\b'), "<CC_REDACTED>"),
    # SSN
    (re.compile(r'\b\d{3}-\d{2}-\d{4}\b'), "<SSN_REDACTED>"),
    # Phone numbers
    (re.compile(r'\b(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3}[-.\s]?\d{4}\b'), "<PHONE_REDACTED>"),
]


def scrub(text: str) -> str:
    """Remove PII and secrets from text."""
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text
