"""Durable SQLite store behind the canonical typed-memory API.

Responsibility: persist typed memories (``JarvisMemorySystem.remember_typed``) so they survive restarts
without MongoDB. It is additive: it creates its own file and never touches existing databases.

Default location: ``$JARVIS_TYPED_MEMORY_DB`` else ``<data_dir>/typed_memory.sqlite3``.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

_SCHEMA = """
CREATE TABLE IF NOT EXISTS typed_memories (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'user',
    confidence REAL NOT NULL DEFAULT 0.85,
    ttl_seconds INTEGER,
    reinforced INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_typed_memories_kind ON typed_memories(kind);
CREATE TABLE IF NOT EXISTS consolidation_log (
    key TEXT PRIMARY KEY,
    memory_id TEXT,
    created_at TEXT NOT NULL
);
"""

_TOKEN = re.compile(r"[a-z0-9]+")


def normalize(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def content_hash(kind: str, content: str) -> str:
    return hashlib.sha256(f"{kind}:{normalize(content)}".encode("utf-8")).hexdigest()[:24]


def tokenize(text: str) -> list[str]:
    return [t for t in _TOKEN.findall(str(text or "").lower()) if len(t) > 1]


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(ts: str) -> datetime:
    try:
        dt = datetime.fromisoformat(ts)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return _now()


def default_path() -> Path:
    import os

    env = os.getenv("JARVIS_TYPED_MEMORY_DB", "").strip()
    if env:
        return Path(env).expanduser()
    from core import paths

    return paths.data_dir() / "typed_memory.sqlite3"


class TypedMemoryStore:
    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path else default_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False, timeout=10)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def _row(r: sqlite3.Row) -> dict[str, Any]:
        d = dict(r)
        d["metadata"] = json.loads(d.pop("metadata_json") or "{}")
        d["freshness"] = freshness_of(d)
        return d

    def upsert(self, kind: str, content: str, *, source: str, confidence: float,
               ttl_seconds: int | None, metadata: dict[str, Any] | None) -> dict[str, Any]:
        mid = content_hash(kind, content)
        now = _now().isoformat()
        with self._lock:
            cur = self._conn.execute("SELECT * FROM typed_memories WHERE id=?", (mid,)).fetchone()
            if cur:
                merged = {**json.loads(cur["metadata_json"] or "{}"), **(metadata or {})}
                self._conn.execute(
                    "UPDATE typed_memories SET reinforced=reinforced+1, updated_at=?, confidence=?, "
                    "ttl_seconds=COALESCE(?, ttl_seconds), metadata_json=? WHERE id=?",
                    (now, max(float(cur["confidence"]), confidence), ttl_seconds, json.dumps(merged), mid))
            else:
                self._conn.execute(
                    "INSERT INTO typed_memories(id,kind,content,source,confidence,ttl_seconds,reinforced,"
                    "created_at,updated_at,metadata_json) VALUES(?,?,?,?,?,?,1,?,?,?)",
                    (mid, kind, content.strip(), source, confidence, ttl_seconds, now, now,
                     json.dumps(metadata or {})))
            self._conn.commit()
        out = self.get(mid) or {}
        out["created_new"] = cur is None
        return out

    def get(self, mid: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM typed_memories WHERE id=?", (mid,)).fetchone()
        return self._row(r) if r else None

    def list(self, kind: str | None = None, limit: int = 100, include_expired: bool = False) -> list[dict[str, Any]]:
        sql, params = "SELECT * FROM typed_memories", []
        if kind:
            sql += " WHERE kind=?"
            params.append(kind)
        sql += " ORDER BY updated_at DESC LIMIT ?"
        params.append(max(1, int(limit)))
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        items = [self._row(r) for r in rows]
        return items if include_expired else [i for i in items if i["freshness"] != "expired"]

    def update_content(self, mid: str, content: str) -> dict[str, Any]:
        """Edit content. If the new text equals another memory of the same kind, merge into it."""
        with self._lock:
            cur = self._conn.execute("SELECT * FROM typed_memories WHERE id=?", (mid,)).fetchone()
            if not cur:
                return {"success": False, "reason": "not_found"}
            new_id = content_hash(cur["kind"], content)
            now = _now().isoformat()
            if new_id == mid:
                self._conn.execute("UPDATE typed_memories SET content=?, updated_at=? WHERE id=?",
                                   (content.strip(), now, mid))
            elif self._conn.execute("SELECT 1 FROM typed_memories WHERE id=?", (new_id,)).fetchone():
                self._conn.execute("UPDATE typed_memories SET reinforced=reinforced+?, updated_at=? WHERE id=?",
                                   (cur["reinforced"], now, new_id))
                self._conn.execute("DELETE FROM typed_memories WHERE id=?", (mid,))
            else:
                self._conn.execute("UPDATE typed_memories SET id=?, content=?, updated_at=? WHERE id=?",
                                   (new_id, content.strip(), now, mid))
            self._conn.commit()
        return {"success": True, "id": new_id, "content": content.strip(), "merged": new_id != mid}

    def delete(self, mid: str) -> bool:
        with self._lock:
            n = self._conn.execute("DELETE FROM typed_memories WHERE id=?", (mid,)).rowcount
            self._conn.commit()
        return n > 0

    def purge_expired(self) -> int:
        removed = 0
        for item in self.list(limit=100000, include_expired=True):
            if item["freshness"] == "expired" and self.delete(item["id"]):
                removed += 1
        return removed

    def merge_duplicates(self) -> int:
        """Merge rows whose normalized (kind, content) hash differs from their id (legacy/edited rows)."""
        merged = 0
        with self._lock:
            rows = self._conn.execute("SELECT * FROM typed_memories").fetchall()
            for r in rows:
                h = content_hash(r["kind"], r["content"])
                if h == r["id"]:
                    continue
                if self._conn.execute("SELECT 1 FROM typed_memories WHERE id=?", (h,)).fetchone():
                    self._conn.execute("UPDATE typed_memories SET reinforced=reinforced+? WHERE id=?", (r["reinforced"], h))
                    self._conn.execute("DELETE FROM typed_memories WHERE id=?", (r["id"],))
                else:
                    self._conn.execute("UPDATE typed_memories SET id=? WHERE id=?", (h, r["id"]))
                merged += 1
            self._conn.commit()
        return merged

    def consolidation_seen(self, key: str) -> str | None:
        with self._lock:
            r = self._conn.execute("SELECT memory_id FROM consolidation_log WHERE key=?", (key,)).fetchone()
        return r["memory_id"] if r else None

    def consolidation_record(self, key: str, memory_id: str) -> None:
        with self._lock:
            self._conn.execute("INSERT OR REPLACE INTO consolidation_log(key,memory_id,created_at) VALUES(?,?,?)",
                               (key, memory_id, _now().isoformat()))
            self._conn.commit()

    def search(self, query: str, *, kind: str | None = None, context_terms: Iterable[str] = (),
               limit: int = 8) -> list[dict[str, Any]]:
        """Contextual retrieval: IDF-weighted token overlap + context overlap + recency + confidence."""
        q = set(tokenize(query))
        ctx = set(tokenize(" ".join(context_terms))) - q
        items = self.list(kind=kind, limit=5000)
        if not items or not (q or ctx):
            return []
        docs = [set(tokenize(i["content"])) for i in items]
        n = len(docs)
        df: dict[str, int] = {}
        for d in docs:
            for t in d:
                df[t] = df.get(t, 0) + 1

        def idf(t: str) -> float:
            import math
            return math.log(1 + (n - df.get(t, 0) + 0.5) / (df.get(t, 0) + 0.5))

        scored = []
        for item, d in zip(items, docs):
            hit = q & d
            if q and not hit:
                if not (ctx & d):
                    continue
            lex = sum(idf(t) for t in hit) / max(1e-9, sum(idf(t) for t in q) or 1.0)
            cx = 0.15 * (len(ctx & d) / max(1, len(ctx))) if ctx else 0.0
            age_days = max(0.0, (_now() - _parse(item["updated_at"])).total_seconds() / 86400)
            recency = 1.0 / (1.0 + age_days / 90.0)
            score = 0.65 * lex + cx + 0.1 * recency + 0.1 * float(item["confidence"])
            scored.append((score, item))
        scored.sort(key=lambda p: p[0], reverse=True)
        out = []
        for score, item in scored[: max(1, int(limit))]:
            item = dict(item)
            item["score"] = round(min(1.0, score), 3)
            out.append(item)
        return out


def freshness_of(rec: dict[str, Any]) -> str:
    ttl = rec.get("ttl_seconds")
    age = (_now() - _parse(str(rec.get("updated_at") or rec.get("created_at") or ""))).total_seconds()
    if ttl and age > float(ttl):
        return "expired"
    if ttl and age > 0.75 * float(ttl):
        return "stale"
    return "fresh" if age < 90 * 86400 else "aging"


def summarize_turns(turns: list[dict[str, Any]], max_chars: int = 600) -> str:
    """Deterministic extractive summary: owner statements first, then key assistant lines."""
    user_lines, other = [], []
    for t in turns:
        text = " ".join(str(t.get("content") or t.get("text") or "").split())
        if not text:
            continue
        (user_lines if str(t.get("role", "user")).lower() in {"user", "owner", "human"} else other).append(text)
    parts = [f"Owner: {u[:160]}" for u in user_lines[:6]] + [f"Assistant: {o[:120]}" for o in other[:2]]
    out = " | ".join(parts)
    return out[:max_chars].rstrip()
