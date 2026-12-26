"""The ONE user-controlled long-term memory.

Namespaces (never mixed, separate collections):
  * ``memory_items``  what the owner asked JARVIS to remember (this class, user-visible, editable, deletable)
  * ``external_info`` facts retrieved from outside (web/API), labelled and expiring, never listed as memory
  * conversation history lives in SQLite ``conversations`` (session context), knowledge in the read-only pack

Backed by the Mongo-style async document API, so the same code runs on local SQLite
(``SqliteDatabase``) and on a real external MongoDB (Motor).
Rules: secrets are never stored; sensitive facts only after explicit owner confirmation;
inferred facts are only ever *proposed* ("Save this? yes/no"); optional encryption with JARVIS_MEMORY_KEY.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from brain.memory.sensitive import classify
from core.crypto import SecretBox, SecretBoxError, memory_box

logger = logging.getLogger("aria")
ITEMS = "memory_items"
EXTERNAL = "external_info"
PROPOSAL_TTL_SECONDS = 600.0
MAX_ITEM_CHARS = 400
MAX_ITEMS_PER_USER = 500
UNREADABLE = "[unreadable: wrong or missing JARVIS_MEMORY_KEY]"


@dataclass
class Item:
    seq: int
    text: str
    source: str            # "explicit" | "inferred"
    sensitive: bool
    created_at: str
    updated_at: str


@dataclass
class AddResult:
    status: str            # saved | duplicate | refused_secret | needs_sensitive_confirm | too_long | full | error
    item: Item | None = None
    reason: str = ""


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip()).rstrip(" .!")


class UserMemory:
    def __init__(self, db: Any, box: SecretBox | None = None, clock=time.time) -> None:
        self.db = db
        self._box = box
        self._clock = clock

    @property
    def box(self) -> SecretBox:
        return self._box if self._box is not None else memory_box()

    # ---------------------------------------------------------------- helpers
    def _enc(self, text: str) -> str:
        try:
            return self.box.encrypt(text)
        except SecretBoxError:
            logger.error("[Memory] encryption unavailable; refusing to store plaintext")
            raise

    def _item(self, doc: dict) -> Item:
        try:
            text = self.box.decrypt(doc["text"])
        except SecretBoxError:
            text = UNREADABLE
        return Item(doc["seq"], text, doc.get("source", "explicit"), bool(doc.get("sensitive")),
                    doc["created_at"].isoformat() if hasattr(doc["created_at"], "isoformat") else str(doc["created_at"]),
                    doc["updated_at"].isoformat() if hasattr(doc["updated_at"], "isoformat") else str(doc["updated_at"]))

    async def _saved_docs(self, user_id: str) -> list[dict]:
        docs = await self.db[ITEMS].find({"user_id": user_id, "status": "saved"}).to_list(MAX_ITEMS_PER_USER + 1)
        return sorted(docs, key=lambda d: d["seq"])

    async def _next_seq(self, user_id: str) -> int:
        docs = await self.db[ITEMS].find({"user_id": user_id}).to_list(MAX_ITEMS_PER_USER * 2)
        return max([d.get("seq", 0) for d in docs] + [0]) + 1

    # ---------------------------------------------------------------- save / list
    async def add(self, user_id: str, text: str, source: str = "explicit", allow_sensitive: bool = False) -> AddResult:
        text = _norm(text)
        if not text:
            return AddResult("error", reason="empty")
        if len(text) > MAX_ITEM_CHARS:
            return AddResult("too_long", reason=f"limit is {MAX_ITEM_CHARS} characters")
        verdict = classify(text)
        if verdict.kind == "secret":
            return AddResult("refused_secret", reason=verdict.reason)
        if verdict.kind == "sensitive" and not allow_sensitive:
            return AddResult("needs_sensitive_confirm", reason=verdict.reason)
        existing = await self._saved_docs(str(user_id))
        if len(existing) >= MAX_ITEMS_PER_USER:
            return AddResult("full", reason=f"limit is {MAX_ITEMS_PER_USER} items")
        for d in existing:
            try:
                if _norm(self.box.decrypt(d["text"])).lower() == text.lower():
                    return AddResult("duplicate", self._item(d))
            except SecretBoxError:
                continue
        now = _now()
        doc = {"user_id": str(user_id), "seq": await self._next_seq(str(user_id)), "text": self._enc(text),
               "source": source, "status": "saved", "sensitive": verdict.kind == "sensitive",
               "created_at": now, "updated_at": now}
        await self.db[ITEMS].insert_one(doc)
        return AddResult("saved", self._item(doc))

    async def list(self, user_id: str) -> list[Item]:
        return [self._item(d) for d in await self._saved_docs(str(user_id))]

    async def _select(self, user_id: str, selector: str | int) -> list[dict]:
        docs = await self._saved_docs(str(user_id))
        sel = str(selector).strip().lstrip("#")
        if sel.isdigit():
            return [d for d in docs if d["seq"] == int(sel)]
        needle = _norm(sel).lower()
        out = []
        for d in docs:
            try:
                if needle and needle in self.box.decrypt(d["text"]).lower():
                    out.append(d)
            except SecretBoxError:
                continue
        return out

    async def forget(self, user_id: str, selector: str | int) -> list[Item]:
        """Delete matching items (by number or text). Returns what was deleted."""
        found = await self._select(user_id, selector)
        for d in found:
            await self.db[ITEMS].delete_one({"_id": d["_id"]})
        return [self._item(d) for d in found]

    async def forget_all(self, user_id: str) -> int:
        res = await self.db[ITEMS].delete_many({"user_id": str(user_id)})
        return getattr(res, "deleted_count", 0)

    async def correct(self, user_id: str, selector: str | int, new_text: str, allow_sensitive: bool = False) -> AddResult:
        new_text = _norm(new_text)
        verdict = classify(new_text)
        if verdict.kind == "secret":
            return AddResult("refused_secret", reason=verdict.reason)
        if verdict.kind == "sensitive" and not allow_sensitive:
            return AddResult("needs_sensitive_confirm", reason=verdict.reason)
        found = await self._select(user_id, selector)
        if len(found) != 1:
            return AddResult("error", reason="no match" if not found else "more than one match, use the number")
        if not new_text or len(new_text) > MAX_ITEM_CHARS:
            return AddResult("too_long" if new_text else "error", reason="invalid text")
        await self.db[ITEMS].update_one({"_id": found[0]["_id"]},
                                        {"$set": {"text": self._enc(new_text), "updated_at": _now(),
                                                  "sensitive": verdict.kind == "sensitive"}})
        doc = await self.db[ITEMS].find_one({"_id": found[0]["_id"]})
        return AddResult("saved", self._item(doc))

    async def export(self, user_id: str) -> str:
        items = await self.list(user_id)
        return json.dumps({"exported_at": _now().isoformat(),
                           "items": [dict(id=i.seq, text=i.text, source=i.source, sensitive=i.sensitive,
                                          created_at=i.created_at, updated_at=i.updated_at) for i in items]},
                          indent=2, ensure_ascii=False)

    # ---------------------------------------------------------------- proposals / confirmations
    async def set_pending(self, user_id: str, kind: str, text: str = "", sensitive: bool = False,
                          source: str = "inferred") -> None:
        """One pending question per user: kind = save | forget_all."""
        await self.db[ITEMS].delete_many({"user_id": str(user_id), "status": "pending"})
        await self.db[ITEMS].insert_one({"user_id": str(user_id), "status": "pending", "kind": kind,
                                         "text": self._enc(text) if text else "", "sensitive": sensitive,
                                         "source": source, "seq": 0, "created_at": _now(), "updated_at": _now(),
                                         "expires": self._clock() + PROPOSAL_TTL_SECONDS})

    async def pending(self, user_id: str) -> dict | None:
        doc = await self.db[ITEMS].find_one({"user_id": str(user_id), "status": "pending"})
        if doc is None:
            return None
        if doc.get("expires", 0) < self._clock():
            await self.db[ITEMS].delete_one({"_id": doc["_id"]})
            return None
        if doc.get("text"):
            try:
                doc["plain"] = self.box.decrypt(doc["text"])
            except SecretBoxError:
                doc["plain"] = ""
        return doc

    async def resolve_pending(self, user_id: str, accept: bool) -> tuple[str, Any]:
        """Returns (kind, result). Accepting a 'save' stores it; accepting 'forget_all' deletes everything."""
        doc = await self.pending(user_id)
        if doc is None:
            return "none", None
        await self.db[ITEMS].delete_one({"_id": doc["_id"]})
        if not accept:
            return doc["kind"], None
        if doc["kind"] == "forget_all":
            return "forget_all", await self.forget_all(user_id)
        res = await self.add(user_id, doc["plain"], source=doc.get("source", "inferred"),
                             allow_sensitive=bool(doc.get("sensitive")))
        return "save", res

    # ---------------------------------------------------------------- external information namespace
    async def put_external(self, key: str, value: str, url: str = "", ttl_seconds: float = 3600.0) -> None:
        """Retrieved-from-outside information: labelled, expiring, NEVER mixed into user memory."""
        await self.db[EXTERNAL].update_one({"key": key}, {"$set": {"key": key, "value": value[:4000], "url": url,
                                                                   "label": "retrieved information (not memory)",
                                                                   "retrieved_at": _now(),
                                                                   "expires": self._clock() + ttl_seconds}}, upsert=True)

    async def get_external(self, key: str) -> dict | None:
        doc = await self.db[EXTERNAL].find_one({"key": key})
        if doc and doc.get("expires", 0) < self._clock():
            await self.db[EXTERNAL].delete_one({"_id": doc["_id"]})
            return None
        return doc

    async def purge_external(self) -> int:
        docs = await self.db[EXTERNAL].find({}).to_list(10_000)
        n = 0
        for d in docs:
            if d.get("expires", 0) < self._clock():
                await self.db[EXTERNAL].delete_one({"_id": d["_id"]})
                n += 1
        return n
