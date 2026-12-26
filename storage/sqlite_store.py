"""JARVIS local storage: one SQLite file (stdlib, WAL), no MongoDB required.

Two layers share the same database file:

1. Typed tables for the Telegram MVP (conversations, user_memory, kv_state,
   processed_updates, audit_log) created by a migrations table.
2. ``SqliteDatabase``: a small Motor/PyMongo-compatible async document API
   (``db["collection"].find_one/find/insert_one/update_one/...``) so the existing
   MemoryEngine and DocumentRepository run unchanged on SQLite.

Never executes user text as SQL: every value is a bound parameter and table
names are fixed. Documents are matched in Python, which is fine for personal-scale data.
"""
from __future__ import annotations

import copy
import json
import logging
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

logger = logging.getLogger("aria")

MIGRATIONS: list[tuple[int, str, str]] = [
    (1, "core_tables", """
        CREATE TABLE IF NOT EXISTS conversations(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            chat_id TEXT NOT NULL, role TEXT NOT NULL, content TEXT NOT NULL,
            created_at REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS ix_conv_chat ON conversations(chat_id, id);
        CREATE TABLE IF NOT EXISTS user_memory(
            user_id TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL,
            updated_at REAL NOT NULL, PRIMARY KEY(user_id, key));
        CREATE TABLE IF NOT EXISTS kv_state(
            key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS processed_updates(
            update_id TEXT PRIMARY KEY, seen_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS audit_log(
            id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL,
            actor TEXT NOT NULL, action TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '');
    """),
    (2, "document_store", """
        CREATE TABLE IF NOT EXISTS documents_store(
            collection TEXT NOT NULL, _id TEXT NOT NULL, body TEXT NOT NULL,
            PRIMARY KEY(collection, _id));
    """),
]


class SqliteStore:
    """Thread-safe wrapper around one SQLite connection (WAL)."""

    def __init__(self, path: str | Path | None = None) -> None:
        if path is None:
            from core import paths as _p

            path = _p.state_db()
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False, timeout=30)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            if self.path != ":memory:":
                self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
        self._migrate()

    # -- plumbing ---------------------------------------------------------
    def _migrate(self) -> None:
        with self._lock, self._conn:
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations("
                "version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at REAL NOT NULL)")
            done = {r[0] for r in self._conn.execute("SELECT version FROM schema_migrations")}
            for version, name, sql in MIGRATIONS:
                if version in done:
                    continue
                self._conn.executescript(sql)
                self._conn.execute(
                    "INSERT INTO schema_migrations(version,name,applied_at) VALUES(?,?,?)",
                    (version, name, time.time()))

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock, self._conn:
            return self._conn.execute(sql, tuple(params))

    def query(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, tuple(params)).fetchall()

    def schema_version(self) -> int:
        return int(self.query("SELECT COALESCE(MAX(version),0) FROM schema_migrations")[0][0])

    def check(self) -> bool:
        try:
            return self.query("SELECT 1")[0][0] == 1
        except Exception:
            logger.exception("[SqliteStore] health check failed")
            return False

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                logger.exception("[SqliteStore] close failed")

    # -- processed updates (durable Telegram dedup) -------------------------
    def claim_update(self, update_id: Any, ttl_seconds: float = 7 * 86400) -> bool:
        """True the first time an update_id is seen, False for duplicates."""
        now = time.time()
        with self._lock, self._conn:
            self._conn.execute("DELETE FROM processed_updates WHERE seen_at < ?", (now - ttl_seconds,))
            cur = self._conn.execute(
                "INSERT OR IGNORE INTO processed_updates(update_id, seen_at) VALUES(?,?)",
                (str(update_id), now))
            return cur.rowcount == 1

    # -- conversations ------------------------------------------------------
    def add_message(self, chat_id: Any, role: str, content: str) -> None:
        if not (content or "").strip():
            return
        self.execute("INSERT INTO conversations(chat_id,role,content,created_at) VALUES(?,?,?,?)",
                     (str(chat_id), role, content, time.time()))

    def recent_messages(self, chat_id: Any, limit: int = 20) -> list[dict]:
        rows = self.query(
            "SELECT role, content, created_at FROM conversations WHERE chat_id=? ORDER BY id DESC LIMIT ?",
            (str(chat_id), int(limit)))
        return [dict(r) for r in reversed(rows)]

    def clear_conversation(self, chat_id: Any) -> int:
        return self.execute("DELETE FROM conversations WHERE chat_id=?", (str(chat_id),)).rowcount

    # -- user memory (key/value facts) ----------------------------------------
    def remember(self, user_id: Any, key: str, value: str) -> None:
        self.execute(
            "INSERT INTO user_memory(user_id,key,value,updated_at) VALUES(?,?,?,?) "
            "ON CONFLICT(user_id,key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (str(user_id), key, value, time.time()))

    def recall(self, user_id: Any) -> dict[str, str]:
        return {r["key"]: r["value"] for r in self.query(
            "SELECT key,value FROM user_memory WHERE user_id=? ORDER BY updated_at", (str(user_id),))}

    def forget(self, user_id: Any, key: str) -> bool:
        return self.execute("DELETE FROM user_memory WHERE user_id=? AND key=?",
                            (str(user_id), key)).rowcount > 0

    # -- kv / audit -------------------------------------------------------------
    def kv_set(self, key: str, value: Any) -> None:
        self.execute(
            "INSERT INTO kv_state(key,value,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (key, json.dumps(value), time.time()))

    def kv_get(self, key: str, default: Any = None) -> Any:
        rows = self.query("SELECT value FROM kv_state WHERE key=?", (key,))
        return json.loads(rows[0][0]) if rows else default

    def audit(self, actor: str, action: str, detail: str = "") -> None:
        self.execute("INSERT INTO audit_log(ts,actor,action,detail) VALUES(?,?,?,?)",
                     (time.time(), str(actor), action, detail[:2000]))

    def backup(self, dest: str | Path) -> str:
        """Consistent online backup (safe while the app runs)."""
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        target = sqlite3.connect(str(dest))
        try:
            with self._lock:
                self._conn.backup(target)
        finally:
            target.close()
        return str(dest)


# ===========================================================================
# Mongo-compatible async document API
# ===========================================================================
_DATE = "$__date__"


def _enc(v: Any) -> Any:
    if isinstance(v, datetime):
        return {_DATE: v.isoformat()}
    if isinstance(v, dict):
        return {str(k): _enc(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set)):
        return [_enc(x) for x in v]
    return v


def _dec(v: Any) -> Any:
    if isinstance(v, dict):
        if set(v) == {_DATE}:
            return datetime.fromisoformat(v[_DATE])
        return {k: _dec(x) for k, x in v.items()}
    if isinstance(v, list):
        return [_dec(x) for x in v]
    return v


def _get(doc: dict, path: str) -> tuple[bool, Any]:
    cur: Any = doc
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return False, None
    return True, cur


def _cmp_ok(val: Any, op: str, arg: Any) -> bool:
    try:
        if op == "$eq":
            return val == arg or (isinstance(val, list) and arg in val)
        if op == "$ne":
            return not _cmp_ok(val, "$eq", arg)
        if op == "$in":
            return any(_cmp_ok(val, "$eq", a) for a in arg)
        if op == "$nin":
            return not any(_cmp_ok(val, "$eq", a) for a in arg)
        if op == "$gt":
            return val is not None and val > arg
        if op == "$gte":
            return val is not None and val >= arg
        if op == "$lt":
            return val is not None and val < arg
        if op == "$lte":
            return val is not None and val <= arg
        if op == "$regex":
            return isinstance(val, str) and re.search(arg, val) is not None
    except TypeError:
        return False
    raise NotImplementedError(f"unsupported query operator {op}")


def _match(doc: dict, flt: dict | None) -> bool:
    for key, cond in (flt or {}).items():
        if key == "$or":
            if not any(_match(doc, f) for f in cond):
                return False
            continue
        if key == "$and":
            if not all(_match(doc, f) for f in cond):
                return False
            continue
        found, val = _get(doc, key)
        if isinstance(cond, dict) and cond and all(k.startswith("$") for k in cond):
            flags = re.I if "i" in str(cond.get("$options", "")) else 0
            for op, arg in cond.items():
                if op == "$options":
                    continue
                if op == "$exists":
                    if bool(arg) != found:
                        return False
                    continue
                if op == "$regex":
                    ok = isinstance(val, str) and re.search(arg, val, flags) is not None
                else:
                    ok = _cmp_ok(val, op, arg)
                if not ok:
                    return False
        else:
            if not (found and _cmp_ok(val, "$eq", cond)) and not (not found and cond is None):
                return False
    return True


def _set_path(doc: dict, path: str, value: Any) -> None:
    parts = path.split(".")
    cur = doc
    for p in parts[:-1]:
        cur = cur.setdefault(p, {})
    cur[parts[-1]] = value


def _apply_update(doc: dict, update: dict, inserting: bool) -> None:
    for op, fields in update.items():
        if op == "$set":
            for k, v in fields.items():
                _set_path(doc, k, copy.deepcopy(v))
        elif op == "$setOnInsert":
            if inserting:
                for k, v in fields.items():
                    _set_path(doc, k, copy.deepcopy(v))
        elif op == "$inc":
            for k, v in fields.items():
                found, cur = _get(doc, k)
                _set_path(doc, k, (cur if found and cur is not None else 0) + v)
        elif op == "$unset":
            for k in fields:
                doc.pop(k, None)
        elif op in ("$push", "$addToSet"):
            for k, v in fields.items():
                found, cur = _get(doc, k)
                lst = list(cur) if found and isinstance(cur, list) else []
                if op == "$push" or v not in lst:
                    lst.append(copy.deepcopy(v))
                _set_path(doc, k, lst)
        else:
            raise NotImplementedError(f"unsupported update operator {op}")


class _Result:
    def __init__(self, **kw: Any) -> None:
        self.__dict__.update(kw)


class _Cursor:
    def __init__(self, docs: list[dict]) -> None:
        self._docs = docs
        self._sort: list[tuple[str, int]] = []
        self._limit = 0
        self._skip = 0

    def sort(self, key: Any, direction: int = 1) -> "_Cursor":
        self._sort = [(key, direction)] if isinstance(key, str) else [(k, d) for k, d in key]
        return self

    def limit(self, n: int) -> "_Cursor":
        self._limit = int(n)
        return self

    def skip(self, n: int) -> "_Cursor":
        self._skip = int(n)
        return self

    def _result(self) -> list[dict]:
        docs = list(self._docs)
        for key, direction in reversed(self._sort):
            def sk(d: dict, key: str = key) -> tuple:
                found, v = _get(d, key)
                return (0, "") if not found or v is None else (1, v)
            try:
                docs.sort(key=sk, reverse=direction < 0)
            except TypeError:
                docs.sort(key=lambda d, key=key: str(_get(d, key)[1]), reverse=direction < 0)
        docs = docs[self._skip:]
        return docs[: self._limit] if self._limit else docs

    async def to_list(self, length: int | None = None) -> list[dict]:
        out = self._result()
        return out[:length] if length else out

    def __aiter__(self):
        self._it = iter(self._result())
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration


class SqliteCollection:
    def __init__(self, store: SqliteStore, name: str) -> None:
        self._s, self.name = store, name

    def _all(self) -> list[dict]:
        rows = self._s.query("SELECT _id, body FROM documents_store WHERE collection=?", (self.name,))
        out = []
        for r in rows:
            d = _dec(json.loads(r["body"]))
            d["_id"] = r["_id"] if "_id" not in d else d["_id"]
            out.append(d)
        return out

    def _write(self, doc: dict) -> None:
        body = {k: v for k, v in doc.items() if k != "_id"}
        self._s.execute(
            "INSERT INTO documents_store(collection,_id,body) VALUES(?,?,?) "
            "ON CONFLICT(collection,_id) DO UPDATE SET body=excluded.body",
            (self.name, str(doc["_id"]), json.dumps(_enc(body))))

    async def create_index(self, *a: Any, **k: Any) -> str:
        return "noop"  # documents are matched in Python; indexes are a no-op

    async def find_one(self, flt: dict | None = None, *a: Any, **k: Any) -> dict | None:
        for d in self._all():
            if _match(d, flt):
                return d
        return None

    def find(self, flt: dict | None = None, *a: Any, **k: Any) -> _Cursor:
        return _Cursor([d for d in self._all() if _match(d, flt)])

    async def count_documents(self, flt: dict | None = None, *a: Any, **k: Any) -> int:
        return sum(1 for d in self._all() if _match(d, flt))

    async def insert_one(self, doc: dict) -> _Result:
        doc = copy.deepcopy(doc)
        doc.setdefault("_id", uuid.uuid4().hex)
        if self._s.query("SELECT 1 FROM documents_store WHERE collection=? AND _id=?",
                         (self.name, str(doc["_id"]))):
            raise ValueError(f"duplicate _id {doc['_id']!r} in {self.name}")
        self._write(doc)
        return _Result(inserted_id=doc["_id"], acknowledged=True)

    async def update_one(self, flt: dict, update: dict, upsert: bool = False, *a: Any, **k: Any) -> _Result:
        for d in self._all():
            if _match(d, flt):
                _apply_update(d, update, inserting=False)
                self._write(d)
                return _Result(matched_count=1, modified_count=1, upserted_id=None, acknowledged=True)
        if upsert:
            doc = {kk: vv for kk, vv in (flt or {}).items()
                   if not kk.startswith("$") and not isinstance(vv, dict)}
            _apply_update(doc, update, inserting=True)
            doc.setdefault("_id", uuid.uuid4().hex)
            self._write(doc)
            return _Result(matched_count=0, modified_count=0, upserted_id=doc["_id"], acknowledged=True)
        return _Result(matched_count=0, modified_count=0, upserted_id=None, acknowledged=True)

    async def update_many(self, flt: dict, update: dict, *a: Any, **k: Any) -> _Result:
        n = 0
        for d in self._all():
            if _match(d, flt):
                _apply_update(d, update, inserting=False)
                self._write(d)
                n += 1
        return _Result(matched_count=n, modified_count=n, acknowledged=True)

    async def delete_one(self, flt: dict) -> _Result:
        for d in self._all():
            if _match(d, flt):
                self._s.execute("DELETE FROM documents_store WHERE collection=? AND _id=?",
                                (self.name, str(d["_id"])))
                return _Result(deleted_count=1, acknowledged=True)
        return _Result(deleted_count=0, acknowledged=True)

    async def delete_many(self, flt: dict | None = None) -> _Result:
        n = 0
        for d in self._all():
            if _match(d, flt):
                self._s.execute("DELETE FROM documents_store WHERE collection=? AND _id=?",
                                (self.name, str(d["_id"])))
                n += 1
        return _Result(deleted_count=n, acknowledged=True)


class SqliteDatabase:
    """Drop-in for ``AsyncIOMotorClient()[name]`` on the subset JARVIS uses."""

    def __init__(self, store: SqliteStore) -> None:
        self.store = store

    def __getitem__(self, name: str) -> SqliteCollection:
        return SqliteCollection(self.store, name)

    def __getattr__(self, name: str) -> SqliteCollection:
        if name.startswith("_"):
            raise AttributeError(name)
        return SqliteCollection(self.store, name)
