"""Study helper built ONLY from the knowledge pack (deterministic, no LLM): teach step by step and quiz.

Quiz questions are cloze (fill-the-blank) items cut from article text, plus 'which term is this?' from the
definition. Answers are checked by normalised matching. State lives in kv_state so it survives restarts.
If the topic isn't in the pack, JARVIS says so instead of inventing questions.
"""
from __future__ import annotations

import difflib
import re
from typing import Any

_START = re.compile(r"^\s*(?:please\s+)?(?:quiz me|test me|give me (?:some )?(?:practice )?questions|practice(?: questions)?)"
                    r"(?:\s+(?:on|about|for))?\s+(.+?)\W*$", re.I)
_TEACH = re.compile(r"^\s*(?:please\s+)?(?:teach me(?: about)?|walk me through|help me (?:learn|understand))\s+(.+?)(?:\s+step by step)?\W*$|"
                    r"^\s*explain\s+(.+?)\s+step by step\W*$", re.I)
_STOP = re.compile(r"^\s*(stop quiz|quit|exit|end quiz|stop|cancel)\W*$", re.I)
_SKIP = re.compile(r"^\s*(skip|pass|next|i don'?t know|idk|show answer|answer|give up)\W*$", re.I)
_HINT = re.compile(r"^\s*hint\W*$", re.I)
_STOPWORDS = set("which their there these those about because between during through another within without "
                 "should would could might using usually often never always every other while where".split())


def topic_of(text: str) -> tuple[str, str] | None:
    m = _START.match(text or "")
    if m:
        return "quiz", m.group(1).strip()
    m = _TEACH.match(text or "")
    if m:
        return "teach", (m.group(1) or m.group(2)).strip()
    return None


def _cloze(sentence: str) -> tuple[str, str] | None:
    cands = [m for m in re.finditer(r"O\([^)]{1,14}\)", sentence)]
    cands += [m for m in re.finditer(r"\b\d[\d,.]*(?:\s?(?:percent|%|days|years|degrees|metres|m/s|bits|bytes))?", sentence)]
    cands += [m for m in re.finditer(r"\b[A-Za-z][A-Za-z-]{6,}\b", sentence) if m.group().lower() not in _STOPWORDS]
    for m in cands:
        ans = m.group().strip()
        if 1 < len(ans) <= 28:
            return sentence[:m.start()] + "_____" + sentence[m.end():], ans
    return None


def build_items(parts: dict, limit: int = 5) -> list[dict]:
    title, items = parts["title"], []
    d = re.sub(re.escape(title), "_____", parts["definition"], flags=re.I)
    if "_____" in d:
        items.append({"q": f"Which term is being described? {d}", "a": title})
    for p in parts["points"]:
        c = _cloze(p)
        if c:
            items.append({"q": f"Fill in the blank: {c[0]}", "a": c[1]})
    if parts.get("example"):
        c = _cloze(parts["example"])
        if c and len(items) < limit:
            items.append({"q": f"Fill in the blank (example): {c[0]}", "a": c[1]})
    return items[:limit]


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower())


def is_correct(user: str, answer: str) -> bool:
    u, a = _norm(user), _norm(answer)
    if not u or not a:
        return False
    return a in u or u == a or difflib.SequenceMatcher(None, u, a).ratio() >= 0.82


def _source_line(parts: dict) -> str:
    return f"Source: {parts['title']} ({parts['source']}, {parts['license']})"


def teach(parts: dict) -> str:
    lines = [f"Let's learn “{parts['title']}” step by step.", "", f"Step 1, what it is: {parts['definition']}"]
    for i, p in enumerate(parts["points"][:5], start=2):
        lines.append(f"Step {i}: {p}")
    if parts.get("example"):
        lines.append(f"Example: {parts['example']}")
    qs = build_items(parts, 2)
    if qs:
        lines += ["", "Check yourself:"] + [f"{i}. {q['q']}" for i, q in enumerate(qs, start=1)]
        lines.append(f"Say “quiz me on {parts['title']}” and I'll check your answers.")
    lines += ["", _source_line(parts)]
    return "\n".join(lines)


def _key(chat: str) -> str:
    return f"quiz:{chat}"


def start_quiz(store: Any, chat: str, parts: dict) -> str:
    items = build_items(parts)
    if not items:
        return f"“{parts['title']}” is in my knowledge base, but it's too short to make good questions from. Try “teach me {parts['title']}”."
    store.kv_set(_key(chat), {"topic": parts["title"], "items": items, "i": 0, "score": 0, "hints": 0,
                              "source": _source_line(parts)})
    return (f"Quiz on {parts['title']}: {len(items)} questions. Send “hint”, “skip” or “stop quiz” any time.\n\n"
            f"Q1. {items[0]['q']}")


def active(store: Any, chat: str) -> dict | None:
    return store.kv_get(_key(chat)) if store is not None else None


def handle_answer(store: Any, chat: str, text: str) -> str | None:
    st = active(store, chat)
    if not st:
        return None
    if _STOP.match(text):
        store.kv_set(_key(chat), None)
        return f"Quiz stopped. You got {st['score']} of {st['i']} answered correctly."
    item = st["items"][st["i"]]
    if _HINT.match(text):
        a = item["a"]
        st["hints"] += 1
        store.kv_set(_key(chat), st)
        return f"Hint: the answer starts with “{a[0]}” and has {len(a)} characters."
    skipped = bool(_SKIP.match(text))
    right = (not skipped) and is_correct(text, item["a"])
    st["score"] += 1 if right else 0
    feedback = ("Correct!" if right else f"The answer was: {item['a']}.") if not skipped else f"The answer was: {item['a']}."
    st["i"] += 1
    if st["i"] >= len(st["items"]):
        store.kv_set(_key(chat), None)
        return (f"{feedback}\n\nQuiz finished: {st['score']} out of {len(st['items'])}. "
                f"{'Great work!' if st['score'] == len(st['items']) else 'Say “teach me ' + st['topic'] + '” to review it.'}\n{st['source']}")
    store.kv_set(_key(chat), st)
    return f"{feedback}\n\nQ{st['i'] + 1}. {st['items'][st['i']]['q']}"
