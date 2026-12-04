"""Deterministic natural-language time parsing for reminders (no LLM). Timezone-aware (JARVIS_TIMEZONE)."""
from __future__ import annotations

import os
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

_WD = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_MON = {m: i for i, m in enumerate("january february march april may june july august september october november december".split(), 1)}
_MON_RX = "|".join(list(_MON) + [m[:3] for m in _MON])
_NUMWORDS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
             "nine": 9, "ten": 10, "fifteen": 15, "twenty": 20, "thirty": 30, "half an": 0.5, "half a": 0.5}
_REL = re.compile(r"\bin (\d+(?:\.\d+)?|half an?|an?|one|two|three|four|five|six|seven|eight|nine|ten|fifteen|twenty|thirty) "
                  r"(minutes?|mins?|hours?|hrs?|days?|weeks?)\b", re.I)
_TIME = re.compile(r"\b(?:at |@ ?)?(\d{1,2})(?::(\d{2}))? ?(am|pm|a\.m\.|p\.m\.)(?!\w)|\b(?:at )(\d{1,2}):(\d{2})\b|\bat (\d{1,2})(?![\d:])\b|\b([01]?\d|2[0-3]):([0-5]\d)\b", re.I)
_DAYPART = {"noon": (12, 0), "midnight": (0, 0), "this morning": (9, 0), "in the morning": (9, 0), "morning": (9, 0),
            "afternoon": (15, 0), "evening": (18, 0), "tonight": (20, 0), "night": (21, 0)}


def tz() -> ZoneInfo:
    try:
        return ZoneInfo(os.getenv("JARVIS_TIMEZONE", "UTC") or "UTC")
    except Exception:
        return ZoneInfo("UTC")


def now_local(clock_ts: float | None = None) -> datetime:
    import time
    return datetime.fromtimestamp(clock_ts if clock_ts is not None else time.time(), tz())


def parse_when(text: str, now: datetime) -> tuple[datetime | None, str, str]:
    """(when, task_text_without_time_words, error). error is a short question if the time is unclear."""
    t = text
    low = t.lower()
    spans: list[tuple[int, int]] = []
    m = _REL.search(low)
    if m:
        n = _NUMWORDS.get(m.group(1).lower(), None)
        n = n if n is not None else float(m.group(1))
        unit = m.group(2).lower()
        delta = timedelta(minutes=n) if unit.startswith("min") else timedelta(hours=n) if unit.startswith(("hour", "hr")) \
            else timedelta(days=n) if unit.startswith("day") else timedelta(weeks=n)
        spans.append(m.span())
        return now + delta, _strip(t, spans), ""
    day = None
    for word, delta in (("tomorrow", 1), ("today", 0), ("tonight", 0)):
        mm = re.search(rf"\b{word}\b", low)
        if mm:
            day = (now + timedelta(days=delta)).date()
            spans.append(mm.span())
            break
    if day is None:
        mm = re.search(rf"\b(next |this |on )?({'|'.join(_WD)})\b", low)
        if mm:
            ahead = (_WD.index(mm.group(2)) - now.weekday()) % 7
            if mm.group(1) and mm.group(1).strip() == "next":
                ahead = ahead + 7 if ahead else 7
            elif ahead == 0:
                ahead = 7
            day = (now + timedelta(days=ahead)).date()
            spans.append(mm.span())
    if day is None:
        for rx, mi, di in ((re.compile(rf"\b(?:on )?(\d{{1,2}})(?:st|nd|rd|th)? (?:of )?({_MON_RX})\b(?:,? (\d{{4}}))?", re.I), 2, 1),
                           (re.compile(rf"\b(?:on )?({_MON_RX})\.? (\d{{1,2}})(?:st|nd|rd|th)?\b(?:,? (\d{{4}}))?", re.I), 1, 2)):
            mm = rx.search(t)
            if mm:
                key = mm.group(mi).lower()
                mon = _MON.get(key) or next(v for k, v in _MON.items() if k.startswith(key[:3]))
                year = int(mm.group(3)) if mm.group(3) else now.year
                try:
                    d = datetime(year, mon, int(mm.group(di))).date()
                except ValueError:
                    return None, t, "That date doesn't exist. Which day do you mean?"
                if not mm.group(3) and d < now.date():
                    d = d.replace(year=year + 1)
                day = d
                spans.append(mm.span())
                break
        if day is None:
            mm = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", t)
            if mm:
                try:
                    day = datetime(int(mm.group(1)), int(mm.group(2)), int(mm.group(3))).date()
                    spans.append(mm.span())
                except ValueError:
                    return None, t, "That date doesn't exist. Which day do you mean?"
    hm = None
    for ph, (h, mi) in _DAYPART.items():
        mm = re.search(rf"\b{ph}\b", low)
        if mm and hm is None:
            hm = (h, mi)
            spans.append(mm.span())
    mm = _TIME.search(t)
    if mm:
        g = mm.groups()
        if g[2]:
            h, mi = int(g[0]), int(g[1] or 0)
            h = h % 12 + (12 if g[2].lower().startswith("p") else 0)
        elif g[3]:
            h, mi = int(g[3]), int(g[4])
        elif g[5]:
            h, mi = int(g[5]), 0
        else:
            h, mi = int(g[6]), int(g[7])
        if 0 <= h <= 23:
            hm = (h, mi)
            spans.append(mm.span())
    if day is None and hm is None:
        return None, t, "When should I remind you? For example “at 5pm”, “tomorrow at 9”, or “in 2 hours”."
    tzinfo = now.tzinfo
    if day is None:
        cand = datetime.combine(now.date(), datetime.min.time(), tzinfo).replace(hour=hm[0], minute=hm[1])
        day_dt = cand if cand > now else cand + timedelta(days=1)
    else:
        h, mi = hm if hm else (9, 0)
        day_dt = datetime.combine(day, datetime.min.time(), tzinfo).replace(hour=h, minute=mi)
        if day_dt <= now:
            return None, t, "That time has already passed. When should I remind you?"
    return day_dt, _strip(t, spans), ""


def _strip(text: str, spans: list[tuple[int, int]]) -> str:
    out = text
    for a, b in sorted(spans, reverse=True):
        out = out[:a] + " " + out[b:]
    out = re.sub(r"\b(remind me|set (?:a )?reminder|please|to|about|that|at|on|in the|by)\b", " ", out, count=0, flags=re.I) \
        if False else re.sub(r"^\s*(?:please\s+)?(?:remind me|set (?:a )?reminder)\s*(?:to|about|that)?\s*", "", out, flags=re.I)
    out = re.sub(r"\b(?:at|on|by|in)\s*$", "", re.sub(r"\s+", " ", out).strip(" ,.-"), flags=re.I)
    return re.sub(r"\s+", " ", out).strip(" ,.-")
