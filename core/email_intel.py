"""Email intelligence WITHOUT an LLM: extractive summary, urgency, deadlines, appointments, action items,
query building and local reply drafts. Messages are processed in memory and never persisted here.

JARVIS can only DRAFT text for you to copy: there is no send, reply, forward, label or delete capability.
A future "send" would need a separate gmail.send scope, a new consent screen and a per-message approval via
the approval gate; it is intentionally not implemented.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta

_URGENT = [("asks for immediate action", r"\b(urgent|asap|immediately|right away|action required|time[- ]sensitive)\b"),
           ("has a deadline", r"\b(deadline|due (?:today|tomorrow|by|on)|overdue|final notice|last chance|expires?)\b"),
           ("is flagged important", r"\b(important|critical|high priority|reminder)\b"),
           ("mentions a short timeframe", r"\b(today|tonight|by (?:eod|end of day|noon|5 ?pm)|within \d+ (?:hours?|days?))\b")]
_ACTION = re.compile(r"(?:^|[.!?]\s+)((?:please|kindly|could you|can you|would you|need you to|make sure|don'?t forget|remember to|"
                     r"let me know|reply by|send me|confirm|review|submit|complete|sign|approve|call me|rsvp)[^.!?\n]{3,140}[.!?]?)", re.I)
_MONTHS = {m: i for i, m in enumerate("january february march april may june july august september october november december".split(), 1)}
_MON_RX = "|".join(list(_MONTHS) + [m[:3] for m in _MONTHS])
_DATE_PATTERNS = [
    re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"),
    re.compile(rf"\b({_MON_RX})\.? (\d{{1,2}})(?:st|nd|rd|th)?(?:,? (\d{{4}}))?\b", re.I),
    re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)? (?:of )?({_MON_RX})\.?(?:,? (\d{{4}}))?\b", re.I),
]
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
_TIME = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s?(am|pm)\b|\b([01]?\d|2[0-3]):([0-5]\d)\b", re.I)
_MEETING = re.compile(r"\b(meeting|call|appointment|interview|demo|webinar|lunch|dinner|catch[- ]up|sync|visit|consultation|exam)\b", re.I)


def clean_body(body: str) -> str:
    out = []
    for line in body.splitlines():
        t = line.strip()
        if t.startswith(">") or re.match(r"^(On .{5,80} wrote:|-----Original Message-----|From: .+@)", t):
            break                                     # quoted history starts here
        if re.match(r"^(--\s*$|regards,?$|best,?$|thanks,?$|sent from my)", t, re.I):
            break
        out.append(line)
    text = "\n".join(out)
    return re.sub(r"https?://\S+", "[link]", text).strip()


def sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n{2,}", re.sub(r"[ \t]+", " ", text)) if len(s.strip()) > 15]


def summarize(body: str, max_sentences: int = 3) -> str:
    sents = sentences(clean_body(body))
    if not sents:
        return ""
    cues = re.compile("|".join(p for _, p in _URGENT) + r"|please|need|must|meeting|invoice|payment|deadline|confirm|schedule", re.I)
    scored = []
    for i, s in enumerate(sents):
        score = (3.0 if i == 0 else 1.5 / (1 + i * 0.3)) + 1.2 * len(cues.findall(s)) - (0.8 if len(s) > 220 else 0)
        scored.append((score, i, s))
    top = sorted(sorted(scored, reverse=True)[:max_sentences], key=lambda x: x[1])
    return " ".join(s[:240] for _, _, s in top)


def urgency(subject: str, body: str) -> tuple[str, list[str]]:
    text = f"{subject}\n{clean_body(body)[:1500]}"
    reasons = [why for why, rx in _URGENT if re.search(rx, text, re.I)]
    level = "high" if len(reasons) >= 2 or any(r in ("asks for immediate action", "has a deadline") for r in reasons) else \
        "normal" if reasons else "low"
    return level, reasons


def _mk(y: int, mth: int, d: int) -> date | None:
    try:
        return date(y, mth, d)
    except ValueError:
        return None


def find_dates(text: str, today: date | None = None) -> list[dict]:
    """Dates mentioned (absolute and relative). Each: {'text', 'date': ISO or None}."""
    today = today or date.today()
    out: list[dict] = []
    for m in _DATE_PATTERNS[0].finditer(text):
        d = _mk(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        out.append({"text": m.group(0), "date": d.isoformat() if d else None})
    for rx, mi, di in ((_DATE_PATTERNS[1], 1, 2), (_DATE_PATTERNS[2], 2, 1)):
        for m in rx.finditer(text):
            mon = _MONTHS.get(m.group(mi).lower()) or next((v for k, v in _MONTHS.items() if k.startswith(m.group(mi).lower()[:3])), 0)
            year = int(m.group(3)) if m.group(3) else today.year
            d = _mk(year, mon, int(m.group(di)))
            if d and not m.group(3) and d < today - timedelta(days=30):
                d = _mk(year + 1, mon, int(m.group(di)))
            out.append({"text": m.group(0), "date": d.isoformat() if d else None})
    low = text.lower()
    for word, delta in (("today", 0), ("tonight", 0), ("tomorrow", 1)):
        if re.search(rf"\b{word}\b", low):
            out.append({"text": word, "date": (today + timedelta(days=delta)).isoformat()})
    for wd in _WEEKDAYS:
        for m in re.finditer(rf"\b(next |this |on )?{wd}\b", low):
            ahead = (_WEEKDAYS.index(wd) - today.weekday()) % 7 or 7
            if (m.group(1) or "").strip() == "next":
                ahead += 7 if ahead < 7 else 0
            out.append({"text": m.group(0).strip(), "date": (today + timedelta(days=ahead)).isoformat()})
    seen, uniq = set(), []
    for x in out:
        if (x["text"].lower(), x["date"]) not in seen:
            seen.add((x["text"].lower(), x["date"]))
            uniq.append(x)
    return uniq[:8]


def action_items(body: str, limit: int = 5) -> list[str]:
    text = clean_body(body)
    items = [m.group(1).strip() for m in _ACTION.finditer(" " + text)]
    seen, out = set(), []
    for i in items:
        k = i.lower()[:60]
        if k not in seen:
            seen.add(k)
            out.append(i[:160])
    return out[:limit]


def appointments(subject: str, body: str, today: date | None = None) -> list[dict]:
    text = f"{subject}. {clean_body(body)}"
    out = []
    for s in sentences(text) or [text]:
        if _MEETING.search(s):
            dates, times = find_dates(s, today), _TIME.findall(s)
            if dates or times:
                t = ""
                if times:
                    a = times[0]
                    t = f"{a[0]}:{a[1] or '00'} {a[2].upper()}" if a[0] else f"{a[3]}:{a[4]}"
                out.append({"what": s[:140], "date": (dates[0]["date"] if dates else None), "time": t})
    return out[:4]


def analyze(msg: dict, today: date | None = None) -> dict:
    body = msg.get("body") or msg.get("snippet", "")
    level, reasons = urgency(msg.get("subject", ""), body)
    return {"from": msg.get("from", ""), "subject": msg.get("subject", ""), "date": msg.get("date", ""),
            "summary": summarize(body), "urgency": level, "urgency_reasons": reasons,
            "deadlines": [d for d in find_dates(body, today) if d["date"]][:4],
            "appointments": appointments(msg.get("subject", ""), body, today), "actions": action_items(body)}


def render_analysis(a: dict) -> str:
    lines = [f"From: {a['from']}\nSubject: {a['subject']}"]
    lines.append(f"Urgency: {a['urgency']}" + (f" ({'; '.join(a['urgency_reasons'])})" if a["urgency_reasons"] else ""))
    if a["summary"]:
        lines.append(f"Summary: {a['summary']}")
    if a["deadlines"]:
        lines.append("Dates mentioned: " + ", ".join(f"{d['text']} ({d['date']})" for d in a["deadlines"]))
    for ap in a["appointments"]:
        lines.append(f"Possible appointment: {ap['what']}" + (f" on {ap['date']}" if ap["date"] else "") + (f" at {ap['time']}" if ap["time"] else ""))
    if a["actions"]:
        lines.append("Action items:\n" + "\n".join(f"• {x}" for x in a["actions"]))
    return "\n".join(lines)


# ------------------------------------------------------------------ search
def build_query(text: str) -> str:
    """'from alice about invoice last week' -> 'from:alice invoice newer_than:7d' (Gmail search syntax)."""
    t = text.strip()
    parts = []
    m = re.search(r"\bfrom ([\w.@+-]+)", t, re.I)
    if m:
        parts.append(f"from:{m.group(1)}")
        t = t.replace(m.group(0), " ")
    m = re.search(r"\b(?:about|subject|regarding)\s+([\w ]{2,40})", t, re.I)
    if m:
        parts.append(f"subject:({m.group(1).strip()})")
        t = t.replace(m.group(0), " ")
    for rx, q in ((r"\btoday\b", "newer_than:1d"), (r"\byesterday\b", "newer_than:2d"), (r"\blast week|this week\b", "newer_than:7d"),
                  (r"\blast month|this month\b", "newer_than:30d"), (r"\bunread\b", "is:unread"), (r"\bimportant\b", "is:important")):
        if re.search(rx, t, re.I):
            parts.append(q)
            t = re.sub(rx, " ", t, flags=re.I)
    rest = re.sub(r"\b(emails?|mails?|messages?|find|search|show|me|my|the|any|with|for|in|inbox)\b", " ", t, flags=re.I).strip()
    if rest:
        parts.append(re.sub(r"[^\w .@-]", "", rest)[:60].strip())
    return " ".join(p for p in parts if p)


# ------------------------------------------------------------------ drafting (text only; never sent)
def _first_name(sender: str) -> str:
    name = re.sub(r"<.*?>", "", sender).strip().strip('"')
    return (name.split()[0] if name and "@" not in name else "there").title()


def draft_reply(a: dict, intent: str, my_name: str = "") -> str:
    hello = f"Hi {_first_name(a['from'])},"
    sign = f"\n\nBest regards,\n{my_name}" if my_name else "\n\nBest regards,"
    topic = f" regarding “{a['subject']}”" if a["subject"] else ""
    bodies = {
        "accept": f"Thank you for your message{topic}. That works for me, and I'm happy to go ahead.",
        "confirm": f"Thanks for reaching out{topic}. I'm confirming that I've received this and will follow up as needed.",
        "decline": f"Thank you for thinking of me{topic}. Unfortunately I won't be able to take this on right now.",
        "more_time": f"Thanks for your message{topic}. I need a little more time to look into this and will get back to you soon.",
        "info": f"Thanks for your message{topic}. Could you share a few more details so I can respond properly?",
    }
    text = bodies.get(intent, bodies["confirm"])
    return (f"DRAFT (I can't send emails: copy this into your mail app and edit it first):\n\n{hello}\n\n{text}{sign}")
