"""Phase 7 learning from verified outcomes (deterministic, bounded, no model training).

What it learns, and from what:
* VERIFIED outcomes only: a step is a lesson when the runner actually executed it and its result passed (or failed)
  the step's expectation. Nothing is learned from unverified output.
* ``winning_args``: if a step passed only after a self-correction retry, those arguments are preferred next time.
* repeated failure: a step that failed twice or more with no success gets a visible warning in the next plan.
* Owner corrections are stored as ``owner_stated`` and ``verified: False``. They are shown with that label and can add a
  warning to a plan, but they are never treated as facts and never change an answer.
"""
from __future__ import annotations

import hashlib
import re
import time
from typing import Any

MAX_LESSONS, MAX_CORRECTIONS = 200, 50
INDEX, CORR = "wf:index", "wf:corrections"


def _norm(args: dict) -> str:
    return re.sub(r"\s+", " ", " ".join(f"{k}={v}" for k, v in sorted((args or {}).items())).lower())[:300]


def key_for(tool: str, args: dict) -> str:
    return hashlib.sha1(f"{tool}|{_norm(args)}".encode()).hexdigest()[:16]


class WorkflowLearning:
    def __init__(self, store: Any, clock=time.time) -> None:
        self.store, self._clock = store, clock

    def _get(self, key: str) -> dict | None:
        return self.store.kv_get(f"wf:l:{key}")

    def _put(self, key: str, lesson: dict) -> None:
        idx = [k for k in (self.store.kv_get(INDEX) or []) if k != key][-(MAX_LESSONS - 1):] + [key]
        self.store.kv_set(INDEX, idx)
        self.store.kv_set(f"wf:l:{key}", lesson)

    def record_task(self, t: dict) -> int:
        """Learn from a finished task's step log. Idempotent per task."""
        if t.get("learned") or t.get("status") not in ("done", "partial", "failed"):
            return 0
        n = 0
        for e in t.get("step_log", []):
            if e["status"] not in ("ok", "failed"):
                continue                                         # skipped steps teach nothing
            k = key_for(e["tool"], e["args"])
            les = self._get(k) or {"tool": e["tool"], "args": e["args"], "ok": 0, "fail": 0, "winning_args": None,
                                   "last_error": "", "updated": 0}
            if e["status"] == "ok":
                les["ok"] += 1
                if e.get("retries") and e.get("final_args") != e["args"]:
                    les["winning_args"] = e["final_args"]
            else:
                les["fail"] += 1
                les["last_error"] = str(e.get("reason", ""))[:160]
            les["updated"] = self._clock()
            self._put(k, les)
            n += 1
        t["learned"] = True
        return n

    def apply(self, steps: list[dict]) -> list[str]:
        notes = []
        for s in steps:
            les = self._get(key_for(s["tool"], s["args"]))
            if not les:
                continue
            if les["ok"] >= 1 and les.get("winning_args") and les["winning_args"] != s["args"]:
                s["alt_args"] = [s["args"]] + [a for a in s.get("alt_args", []) if a != les["winning_args"]]
                s["args"] = les["winning_args"]
                notes.append(f"{s['id']}: using the arguments that worked last time.")
            elif les["fail"] >= 2 and les["ok"] == 0:
                s["warning"] = f"this failed {les['fail']} times before ({les['last_error'] or 'no detail'})"
                notes.append(f"{s['id']}: {s['warning']}.")
        return notes

    # ---- owner corrections (unverified by definition)
    def add_correction(self, chat_id: str, text: str, task_id: str = "") -> dict:
        items = self.store.kv_get(CORR) or []
        rec = {"id": f"c{len(items) + 1 + int(self._clock()) % 1000}", "chat_id": str(chat_id), "text": str(text)[:300],
               "task_id": task_id, "status": "owner_stated", "verified": False, "at": self._clock()}
        self.store.kv_set(CORR, (items + [rec])[-MAX_CORRECTIONS:])
        return rec

    def corrections(self, chat_id: str) -> list[dict]:
        return [c for c in (self.store.kv_get(CORR) or []) if c["chat_id"] == str(chat_id)]

    def stats(self) -> dict:
        lessons = [self._get(k) for k in (self.store.kv_get(INDEX) or [])]
        lessons = [x for x in lessons if x]
        return {"lessons": len(lessons), "verified_ok": sum(x["ok"] for x in lessons), "failures": sum(x["fail"] for x in lessons),
                "preferred_args": sum(1 for x in lessons if x.get("winning_args")),
                "warnings": [f"{x['tool']}: failed {x['fail']}x ({x['last_error']})" for x in lessons if x["fail"] >= 2 and x["ok"] == 0][:5]}
