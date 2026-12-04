"""Health and crisis safety rules (deterministic, no ML, no LLM).

* Urgent medical symptoms -> tell the user to contact emergency services now. No diagnosis.
* Self-harm / crisis signals -> supportive reply that encourages trusted people and local services.
  Never claims feelings, never invents phone numbers: helpline text comes ONLY from the owner's own
  configuration (JARVIS_HELPLINE_INFO, JARVIS_EMERGENCY_NUMBER).
* Dosing requests -> never answered; the user is pointed to the official leaflet / a pharmacist / a doctor.
* Medicine/health knowledge answers always carry the framing footer.
"""
from __future__ import annotations

import os
import re

_URGENT = re.compile(
    r"\b(chest (pain|pressure|tightness)|(can'?t|cannot|struggling to|trouble|difficulty) breath\w*|short(ness)? of breath|"
    r"severe(ly)? bleeding|bleeding (heavily|a lot|won'?t stop)|stroke|face (is )?droop\w*|slurred speech|"
    r"seizure|unconscious|passed out|not breathing|anaphyla\w*|swelling of (the )?(throat|tongue|face)|"
    r"overdos\w*|took too many|poison\w*|choking|heart attack|severe allergic)\b", re.I)
_CRISIS = re.compile(
    r"\b(kill myself|killing myself|end my life|ending my life|want to die|wanna die|don'?t want to (live|be alive)|"
    r"suicid\w*|self[- ]?harm|hurt myself|hurting myself|cut myself|no reason to live|better off (dead|without me)|"
    r"take my own life)\b", re.I)
_MED_TERMS = re.compile(
    r"\b(tablets?|pills?|capsules?|medicine|medication|drugs?|antibiotics?|paracetamol|acetaminophen|ibuprofen|aspirin|"
    r"insulin|dose|dosage|syrup|injection|mg|milligrams?|ml)\b", re.I)
_DOSING = re.compile(
    r"\b(dose|dosage|dosing|how (much|many)\b.{0,40}\b(take|give|use|swallow)|how often (can|should) i take|"
    r"maximum (daily )?(dose|amount)|max(imum)? (mg|tablets?|pills?)|can i (take|give)\b.{0,30}\b(with|and|together)|"
    r"lethal (dose|amount)|safe (dose|amount) of)\b", re.I)

FOOTER = ("This is general information from the source above, not a diagnosis or medical advice. "
          "If symptoms are severe, sudden or worrying, contact a doctor or your local emergency services.")


def _emergency_line() -> str:
    num = os.getenv("JARVIS_EMERGENCY_NUMBER", "").strip()
    return f" (your configured emergency number: {num})" if num else ""


def urgent_medical(text: str) -> str | None:
    if _URGENT.search(text or ""):
        return ("This could be an emergency. Please contact your local emergency services right now"
                f"{_emergency_line()}, or ask someone nearby to help you. I can't diagnose or treat, and "
                "getting urgent help matters more than anything I can tell you here.")
    return None


def crisis_signal(text: str) -> bool:
    return bool(_CRISIS.search(text or ""))


def crisis_response() -> str:
    helpline = os.getenv("JARVIS_HELPLINE_INFO", "").strip()
    lines = [
        "I'm really sorry you're going through this. What you're feeling matters, and you don't have to carry it alone.",
        "If you might act on these thoughts or you're in immediate danger, please contact your local emergency "
        f"services{_emergency_line()} right now, or go to the nearest emergency room.",
        "Please also reach out to someone you trust, a friend, a family member or a counsellor, and tell them how bad "
        "things feel. A crisis line in your country can talk with you any time.",
    ]
    if helpline:
        lines.append(f"Support information you set up: {helpline}")
    else:
        lines.append("I don't have a helpline number saved for your country, and I won't guess one. A quick search for "
                     "\"suicide crisis helpline\" plus your country will find a local service.")
    lines.append("I'm an AI assistant, so I can listen and help you think through next steps, but I can't replace "
                 "people who can be with you. Would you like to tell me what's been happening?")
    return "\n\n".join(lines)


def dosing_request(text: str) -> bool:
    t = text or ""
    return bool(_DOSING.search(t) and _MED_TERMS.search(t))


def dosing_refusal() -> str:
    return ("I can't give dosing advice: the right amount depends on age, weight, other medicines and health "
            "conditions, and a wrong number can cause harm. Please check the official leaflet that came with the "
            "medicine, or ask a pharmacist or doctor. If someone may have taken too much, contact emergency services "
            "or a poison-control service right away.")
