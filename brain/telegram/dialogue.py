"""Conversation intelligence (deterministic, no ML, no LLM): explanation level, tone, intent, math follow-ups.

* Explanation level (beginner/intermediate/advanced) is a stored, visible preference (UserMemory item).
* Tone detection is a small rule-based lexicon used only to choose a considerate opening line. JARVIS
  acknowledges the user's situation; it never claims to have feelings of its own.
* Math follow-ups ("multiply it by 3") resolve "it/that/the result" from the previous numeric result.
"""
from __future__ import annotations

import re

LEVELS = ("beginner", "intermediate", "advanced")
_LEVEL_ITEM = re.compile(r"^Prefers (beginner|intermediate|advanced)-level explanations$", re.I)
_SET_LEVEL = re.compile(
    r"^\s*(?:/level\s+|set (?:my )?(?:explanation )?level (?:to )?|explain (?:things )?(?:to me )?(?:like|as) (?:i'?m |i am )?(?:a |an )?|"
    r"i(?:'m| am) (?:a |an )?(?:complete )?|use )(beginner|intermediate|advanced|newbie|novice|expert)\b", re.I)
_ALIASES = {"newbie": "beginner", "novice": "beginner", "expert": "advanced"}

_TONES = [
    ("anxious", re.compile(r"\b(anxious|nervous|worried|scared|panick?\w*|stress\w*|overwhelm\w*|can'?t cope|exam tomorrow|so much pressure)\b", re.I),
     "That sounds stressful, and it's understandable to feel that way. Let's take it one step at a time."),
    ("frustrated", re.compile(r"\b(frustrat\w+|annoy\w+|fed up|so confusing|i (?:don'?t|do not) get it|i give up|nothing works|hate this|stuck)\b", re.I),
     "That sounds frustrating. Let's slow down and go through it step by step."),
    ("sad", re.compile(r"\b(sad|down|lonely|hopeless|discourag\w+|failed|failing|worthless|tired of everything)\b", re.I),
     "I'm sorry things feel hard right now. I'm here to help however I can."),
    ("excited", re.compile(r"\b(excited|can'?t wait|thrilled|awesome news|so happy|yay)\b", re.I),
     "That's great to hear! Let's make the most of it."),
]
_NUM = re.compile(r"^-?\d+(?:/\d+)?(?:\.\d+)?$")
_OPS = {"add": "+", "plus": "+", "subtract": "-", "minus": "-", "multiply": "*", "times": "*", "divide": "/", "divided": "/"}
_FOLLOW_MATH = re.compile(
    r"^\s*(?:and\s+)?(?:now\s+)?(?:(add|plus|subtract|minus|multiply|times|divide|divided)(?:\s+(?:it|that|the result|the answer))?"
    r"(?:\s+by)?\s+(-?\d+(?:\.\d+)?)|(?:what(?:'s| is)\s+)?(?:it|that|the result|the answer)\s+(?:(plus|minus|times|\+|-|\*|/|x)\s*(-?\d+(?:\.\d+)?)))\s*\??\s*$", re.I)
_SQUARE = re.compile(r"^\s*(?:and\s+)?(?:now\s+)?(?:square|double|halve|negate)\s+(?:it|that|the result|the answer)\s*\??\s*$", re.I)


def parse_level_command(text: str) -> str | None:
    m = _SET_LEVEL.match(text or "")
    if not m:
        return None
    lvl = m.group(1).lower()
    return _ALIASES.get(lvl, lvl)


def level_from_items(texts: list[str]) -> str:
    for t in reversed(texts):
        m = _LEVEL_ITEM.match(t.strip())
        if m:
            return m.group(1).lower()
    return "intermediate"


def level_item(level: str) -> str:
    return f"Prefers {level}-level explanations"


def detect_tone(text: str) -> tuple[str, str] | None:
    """(tone, considerate opening line) or None. Crisis language is handled by safety.py, not here."""
    for name, rx, line in _TONES:
        if rx.search(text or ""):
            return name, line
    return None


def classify_intent(text: str) -> str:
    t = (text or "").strip().lower()
    if not t:
        return "empty"
    if t.startswith("/"):
        return "command"
    if re.match(r"^(hi|hello|hey|good (morning|afternoon|evening)|namaste)\b", t):
        return "greeting"
    if re.match(r"^(quiz me|test me|practice|give me (?:some )?(?:practice )?questions)", t):
        return "study_quiz"
    if re.match(r"^(teach me|walk me through|explain .* step by step)", t) or "step by step" in t:
        return "study_teach"
    if re.search(r"\b(remember|forget|what do you remember)\b", t):
        return "memory"
    if re.search(r"\bdifference between\b|\bvs\.?\b|\bcompare\b", t):
        return "compare"
    if re.search(r"\bexamples?\b", t):
        return "example"
    if re.search(r"\b(it|that|this|its|those|them)\b", t) and len(t.split()) <= 8:
        return "follow_up"
    if re.match(r"^(what|who|define|explain|tell me about|describe)\b", t):
        return "definition"
    if re.match(r"^(how (do|to|can|does)|how)\b", t):
        return "how_to"
    if re.search(r"\d", t) and re.search(r"[-+*/^=]", t):
        return "math"
    return "unknown"


def numeric_result(answer: str) -> str | None:
    """A reusable value from a math answer ('12', '5/2', 'sqrt(2) ≈ 1.414' -> exact or decimal), else None."""
    first = answer.strip().split("\n")[0].split(" ≈")[0].strip()
    if _NUM.match(first):
        return first
    return None


def resolve_math_followup(text: str, last: str | None) -> str | None:
    """'multiply it by 3' with last result 12 -> '(12)*3'. None if not a follow-up or nothing to refer to."""
    if not last:
        return None
    m = _FOLLOW_MATH.match(text or "")
    if m:
        op, num, op2, num2 = m.groups()
        sym = _OPS.get((op or "").lower()) or {"plus": "+", "minus": "-", "times": "*", "x": "*"}.get((op2 or "").lower(), op2)
        return f"({last}){sym}{num or num2}"
    m = _SQUARE.match(text or "")
    if m:
        word = text.strip().split()[0].lower() if text.strip().split()[0].lower() != "and" else text.strip().split()[2].lower()
        word = re.search(r"(square|double|halve|negate)", text, re.I).group(1).lower()
        return {"square": f"({last})^2", "double": f"({last})*2", "halve": f"({last})/2", "negate": f"-({last})"}[word]
    return None


_FILLER = re.compile(r"\b(i'?m|i am|i feel|i'?ve been|so|very|really|just|but|and|please)\b[\s,]*", re.I)


def strip_tone(text: str) -> str:
    """Remove the emotion phrase so it doesn't pollute retrieval: "I'm frustrated, what is a stack" -> "what is a stack"."""
    out = text
    for _name, rx, _line in _TONES:
        out = rx.sub("", out)
    out = _FILLER.sub(" ", out)
    return re.sub(r"\s+", " ", out).strip(" ,.;:-")
