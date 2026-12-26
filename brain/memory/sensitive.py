"""Sensitive-data filter for long-term memory (deterministic, no ML).

Two classes:
  * SECRET   passwords, PINs, OTPs, card numbers, government ID numbers, API keys/tokens, seed phrases.
             NEVER stored, not even on explicit request. The user is told why.
  * SENSITIVE health, religion, politics, sexual orientation, ethnicity, immigration, criminal, finances.
             Never inferred; stored only after the owner explicitly confirms.
"""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Verdict:
    kind: str      # "ok" | "secret" | "sensitive"
    reason: str = ""


_SECRET_WORDS = re.compile(
    r"\b(password|passcode|passwd|pass phrase|passphrase|pin|otp|one[- ]time (?:code|password)|cvv|cvc|secret|"
    r"token|api[ _-]?key|private key|seed phrase|recovery (?:phrase|code)|security answer)\b[^.\n]{0,25}?(?:\bis\b|=|:|are)\s*\S+",
    re.I)
_ID_WORDS = re.compile(
    r"\b(passport|aadhaar|aadhar|ssn|social security|pan card|pan|driver'?s licen[cs]e|voter id|national id|"
    r"account|iban|routing|credit card|debit card|card)\b[^.\n]{0,20}?\b(?:number|no\.?|num|#)?\s*(?:is|=|:)\s*[A-Za-z0-9][\w -]{4,}",
    re.I)
_TOKEN_LIKE = re.compile(
    r"\b(?:sk|gsk|ghp|gho|ghs|xox[abprs]|AIza|ya29|AKIA)[-_.A-Za-z0-9]{12,}|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"
    r"|\b[A-Za-z0-9+/_-]{32,}\b")
_AADHAAR = re.compile(r"\b\d{4}[ -]\d{4}[ -]\d{4}\b")
_SSN = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_PAN = re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")
_CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")

_SENSITIVE = [
    ("health", re.compile(r"\b(diagnos\w+|diabet\w+|cancer|hiv|aids|depress\w+|anxiety|bipolar|schizophren\w+|asthma|allerg\w+|"
                          r"pregnan\w+|medication|prescri\w+|surgery|therapy|therapist|psychiatri\w+|disorder|epilep\w+|"
                          r"blood pressure|chronic|disabilit\w+|my doctor|medical condition|std|sti)\b", re.I)),
    ("religion", re.compile(r"\b(my religion|i am (?:a )?(?:muslim|hindu|christian|sikh|buddhist|jewish|atheist)|i(?:'m| am) religious)\b", re.I)),
    ("politics", re.compile(r"\b(i vote[d]? for|my political|i support the \w+ party|my party)\b", re.I)),
    ("sexual orientation", re.compile(r"\b(i am|i'm) (?:gay|lesbian|bisexual|transgender|queer|asexual)\b|\bsexual orientation\b", re.I)),
    ("ethnicity or caste", re.compile(r"\b(my caste|my ethnicity|my race)\b", re.I)),
    ("immigration status", re.compile(r"\b(visa status|immigration status|asylum|undocumented|green card)\b", re.I)),
    ("criminal record", re.compile(r"\b(criminal record|i was arrested|convicted|my conviction|jail|prison sentence)\b", re.I)),
    ("finances", re.compile(r"\b(my salary|my income|i earn|my debt|i owe|my net worth|bank balance|my loan|credit score)\b", re.I)),
]


def _luhn(digits: str) -> bool:
    total, alt = 0, False
    for ch in reversed(digits):
        d = int(ch)
        if alt:
            d = d * 2 - 9 if d * 2 > 9 else d * 2
        total += d
        alt = not alt
    return total % 10 == 0


def _has_card(text: str) -> bool:
    for m in _CARD.finditer(text):
        digits = re.sub(r"\D", "", m.group())
        if 13 <= len(digits) <= 19 and _luhn(digits):
            return True
    return False


def _random_token(text: str) -> bool:
    for m in _TOKEN_LIKE.finditer(text):
        s = m.group()
        if len(s) >= 32 and (not re.fullmatch(r"[A-Za-z]+", s)) and re.search(r"\d", s) and re.search(r"[A-Za-z]", s):
            return True
        if re.match(r"(?:sk|gsk|ghp|gho|ghs|xox|AIza|ya29|AKIA|eyJ)", s):
            return True
    return False


def classify(text: str) -> Verdict:
    t = text or ""
    if _SECRET_WORDS.search(t):
        return Verdict("secret", "a password, PIN, code or key")
    if _ID_WORDS.search(t) or _AADHAAR.search(t) or _SSN.search(t) or _PAN.search(t):
        return Verdict("secret", "an ID or account number")
    if _has_card(t):
        return Verdict("secret", "a card number")
    if _random_token(t):
        return Verdict("secret", "an access token or key")
    for label, rx in _SENSITIVE:
        if rx.search(t):
            return Verdict("sensitive", label)
    return Verdict("ok")


def redact(text: str) -> str:
    """Remove secret-looking material (for logs/diagnostics)."""
    out = _TOKEN_LIKE.sub("[redacted]", text or "")
    out = _AADHAAR.sub("[redacted]", _SSN.sub("[redacted]", _PAN.sub("[redacted]", out)))
    out = _CARD.sub(lambda m: "[redacted]" if _has_card(m.group()) else m.group(), out)
    return _SECRET_WORDS.sub(lambda m: m.group().split()[0] + " [redacted]", out)
