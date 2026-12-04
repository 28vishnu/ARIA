import asyncio
from datetime import datetime, timezone

import pytest

from storage.sqlite_store import SqliteDatabase, SqliteStore


def run(c):
    return asyncio.run(c)


@pytest.fixture
def store(tmp_path):
    s = SqliteStore(tmp_path / "t.db")
    yield s
    s.close()


def test_migrations_and_wal(store):
    assert store.schema_version() >= 2
    assert store.query("PRAGMA journal_mode")[0][0].lower() == "wal"
    names = {r[0] for r in store.query("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"conversations", "user_memory", "kv_state", "processed_updates", "audit_log",
            "schema_migrations"} <= names


def test_migrations_are_idempotent(tmp_path):
    p = tmp_path / "m.db"
    SqliteStore(p).close()
    s = SqliteStore(p)
    assert len(s.query("SELECT * FROM schema_migrations")) == s.schema_version()


def test_claim_update_dedup_survives_restart(tmp_path):
    p = tmp_path / "d.db"
    s = SqliteStore(p)
    assert s.claim_update(5) is True
    assert s.claim_update(5) is False
    s.close()
    assert SqliteStore(p).claim_update(5) is False


def test_conversation_context_and_clear(store):
    for i in range(5):
        store.add_message("c1", "user", f"q{i}")
    store.add_message("c2", "user", "other")
    store.add_message("c1", "assistant", "   ")  # empty ignored
    assert [m["content"] for m in store.recent_messages("c1", 3)] == ["q2", "q3", "q4"]
    assert store.clear_conversation("c1") == 5
    assert store.recent_messages("c1") == [] and len(store.recent_messages("c2")) == 1


def test_user_memory_roundtrip_and_injection_strings(store):
    evil = "x'; DROP TABLE user_memory;--"
    store.remember("u", evil, "v1")
    store.remember("u", evil, "v2")
    assert store.recall("u") == {evil: "v2"}
    assert store.forget("u", evil) is True and store.recall("u") == {}


def test_kv_and_audit(store):
    store.kv_set("k", {"a": [1, 2]})
    assert store.kv_get("k") == {"a": [1, 2]} and store.kv_get("zz", 7) == 7
    store.audit("owner", "approve", "x")
    assert store.query("SELECT actor, action FROM audit_log")[0]["action"] == "approve"


def test_backup_is_readable(store, tmp_path):
    store.remember("u", "k", "v")
    dest = store.backup(tmp_path / "bk" / "b.db")
    s2 = SqliteStore(dest)
    assert s2.recall("u") == {"k": "v"}


# ---- Mongo-compatible document API (used by the legacy MemoryEngine) ----
def test_documents_crud_datetime_and_restart(tmp_path):
    p = tmp_path / "doc.db"
    db = SqliteDatabase(SqliteStore(p))
    col = db["personal_memory"]
    now = datetime.now(timezone.utc)
    r = run(col.insert_one({"key": "fav", "value": "teal", "updated_at": now}))
    assert r.inserted_id
    db.store.close()
    col2 = SqliteDatabase(SqliteStore(p))["personal_memory"]
    got = run(col2.find_one({"key": "fav"}))
    assert got["value"] == "teal" and got["updated_at"] == now


def test_update_operators_and_upsert(store):
    col = SqliteDatabase(store)["c"]
    res = run(col.update_one({"key": "a"}, {"$set": {"v": 1}, "$setOnInsert": {"created": 1},
                                           "$inc": {"n": 2}}, upsert=True))
    assert res.upserted_id
    run(col.update_one({"key": "a"}, {"$set": {"v": 5}, "$setOnInsert": {"created": 99}, "$inc": {"n": 1}},
                       upsert=True))
    d = run(col.find_one({"key": "a"}))
    assert (d["v"], d["created"], d["n"]) == (5, 1, 3)


def test_query_operators_sort_limit(store):
    col = SqliteDatabase(store)["c"]
    for i, cat in enumerate(["personal", "document", "fact", "document_chunk", "goal"]):
        run(col.insert_one({"key": f"k{i}", "category": cat, "n": i, "value": f"Hello World {i}"}))
    out = run(col.find({"category": {"$nin": ["document", "document_chunk"]}}).sort("n", -1).limit(2).to_list(10))
    assert [d["n"] for d in out] == [4, 2]
    assert run(col.count_documents({"value": {"$regex": "hello", "$options": "i"}})) == 5
    assert run(col.count_documents({"$or": [{"n": 0}, {"n": 3}]})) == 2
    assert run(col.count_documents({"category": {"$in": ["fact"]}})) == 1


def test_delete_and_many(store):
    col = SqliteDatabase(store)["c"]
    for i in range(3):
        run(col.insert_one({"key": f"k{i}", "grp": "a"}))
    assert run(col.delete_one({"key": "k0"})).deleted_count == 1
    assert run(col.delete_one({"key": "nope"})).deleted_count == 0
    ids = [d["_id"] for d in run(col.find({}).to_list(10))]
    assert run(col.update_many({"_id": {"$in": ids}}, {"$set": {"x": 1}})).modified_count == 2
    assert run(col.delete_many({"grp": "a"})).deleted_count == 2


def test_unsupported_operator_fails_loudly(store):
    col = SqliteDatabase(store)["c"]
    run(col.insert_one({"a": 1}))
    with pytest.raises(NotImplementedError):
        run(col.find_one({"a": {"$weird": 1}}))
