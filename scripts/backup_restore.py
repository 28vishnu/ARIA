"""Backup and restore durable JARVIS collections and knowledge manifest via ObjectStore."""
from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core import paths as _paths
from storage.object_store import ObjectStore, build_object_store

DURABLE_COLLECTIONS = (
    "memory",
    "user_memory",
    "conversations",
    "tasks",
    "approvals",
    "audit_log",
    "app_security",
    "durable_jobs",
    "tick_claims",
)


def _knowledge_manifest() -> dict[str, Any]:
    kp = _paths.knowledge_db()
    if not kp.is_file():
        return {"available": False, "path": str(kp)}
    try:
        from brain.knowledge.pack import KnowledgePack

        pack = KnowledgePack(kp)
        st = pack.stats() if pack.available else {}
        return {
            "available": pack.available,
            "path": str(kp),
            "size_bytes": kp.stat().st_size,
            "docs": st.get("docs", 0),
        }
    except Exception as exc:
        return {"available": False, "path": str(kp), "error": exc.__class__.__name__}


async def export_backup(
    db: Any,
    store: ObjectStore,
    *,
    collections: Iterable[str] = DURABLE_COLLECTIONS,
    key: str | None = None,
) -> dict[str, Any]:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup_key = key or f"backups/jarvis-backup-{ts}.json"
    exported: dict[str, list[dict[str, Any]]] = {}
    counts: dict[str, int] = {}

    for col_name in collections:
        col = db[col_name]
        cursor = col.find({})
        docs = await cursor.to_list(length=100_000)
        exported[col_name] = docs
        counts[col_name] = len(docs)

    payload = {
        "schema_version": 1,
        "created_at": ts,
        "database": "aria_db",
        "knowledge_manifest": _knowledge_manifest(),
        "collections": exported,
    }
    raw = json.dumps(payload, default=str, indent=2).encode("utf-8")
    store.put_bytes(backup_key, raw, content_type="application/json")
    return {
        "key": backup_key,
        "bytes": len(raw),
        "counts": counts,
        "knowledge_manifest": payload["knowledge_manifest"],
    }


async def restore_backup(
    db: Any,
    store: ObjectStore,
    *,
    key: str,
) -> dict[str, Any]:
    raw = store.get_bytes(key)
    payload = json.loads(raw.decode("utf-8"))
    collections = payload.get("collections") or {}
    restored: dict[str, int] = {}

    for col_name, docs in collections.items():
        col = db[col_name]
        n = 0
        for doc in docs:
            doc_copy = dict(doc)
            doc_id = doc_copy.get("_id")
            if doc_id is not None:
                await col.update_one({"_id": doc_id}, {"$set": doc_copy}, upsert=True)
            else:
                await col.insert_one(doc_copy)
            n += 1
        restored[col_name] = n

    return {
        "key": key,
        "restored": restored,
        "knowledge_manifest": payload.get("knowledge_manifest", {}),
    }


def _main() -> int:
    import argparse
    from core.configuration import load_config
    from storage.sqlite_store import SqliteDatabase, SqliteStore

    parser = argparse.ArgumentParser(description="JARVIS backup/restore utility")
    parser.add_argument("command", choices=("backup", "restore"))
    parser.add_argument("--key", default="", help="Object-store key for backup/restore")
    args = parser.parse_args()

    cfg = load_config()
    store = build_object_store(cfg.storage_driver)

    async def _run():
        sqlite_store = SqliteStore(cfg.db_path)
        db = SqliteDatabase(sqlite_store)
        try:
            if args.command == "backup":
                res = await export_backup(db, store, key=args.key or None)
            else:
                if not args.key:
                    raise SystemExit("--key is required for restore")
                res = await restore_backup(db, store, key=args.key)
            print(json.dumps(res, indent=2))
        finally:
            sqlite_store.close()

    asyncio.run(_run())
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
