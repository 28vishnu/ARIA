"""Phase 3 persistence, object store, /ready, and backup->wipe->restore tests.

Note: The backup -> wipe -> restore round-trip test uses SqliteDatabase (a MongoDB/Motor
API-compatible SQLite store) rather than a live MongoDB Atlas cluster.
"""
from __future__ import annotations

import asyncio
from fastapi.testclient import TestClient
import pytest

import main
from scripts.backup_restore import export_backup, restore_backup
from storage.object_store import LocalObjectStore, S3ObjectStore, build_object_store
from storage.sqlite_store import SqliteDatabase, SqliteStore


def test_local_object_store_roundtrip_and_traversal_guard(tmp_path):
    store = LocalObjectStore(root=tmp_path)
    store.put_bytes("backups/test.json", b'{"ok":true}')
    assert store.exists("backups/test.json")
    assert store.get_bytes("backups/test.json") == b'{"ok":true}'
    assert store.list_keys("backups/") == ["backups/test.json"]
    assert store.delete("backups/test.json") is True
    assert not store.exists("backups/test.json")

    with pytest.raises(ValueError):
        store.put_bytes("../escape.txt", b"bad")


def test_s3_object_store_with_mocked_client(monkeypatch):
    class FakeBody:
        def __init__(self, data: bytes):
            self._data = data

        def read(self):
            return self._data

    class FakeS3Client:
        def __init__(self):
            self.objects = {}

        def put_object(self, Bucket, Key, Body, ContentType=""):
            self.objects[(Bucket, Key)] = Body

        def get_object(self, Bucket, Key):
            return {"Body": FakeBody(self.objects[(Bucket, Key)])}

        def head_object(self, Bucket, Key):
            if (Bucket, Key) not in self.objects:
                raise KeyError(Key)

        def list_objects_v2(self, Bucket, Prefix=""):
            return {"Contents": [{"Key": k} for (b, k) in sorted(self.objects) if b == Bucket and k.startswith(Prefix)]}

        def delete_object(self, Bucket, Key):
            self.objects.pop((Bucket, Key), None)

    monkeypatch.setenv("JARVIS_STORAGE_DRIVER", "s3")
    monkeypatch.setenv("JARVIS_S3_BUCKET", "jarvis-test-bucket")
    assert isinstance(build_object_store(), S3ObjectStore)

    s3 = S3ObjectStore(bucket="jarvis-test-bucket", client=FakeS3Client())
    s3.put_bytes("backups/a.json", b"hello")
    assert s3.exists("backups/a.json")
    assert s3.get_bytes("backups/a.json") == b"hello"
    assert s3.list_keys("backups/") == ["backups/a.json"]
    assert s3.delete("backups/a.json") is True


def test_ready_reports_phase3_fields_and_requires_persistence_when_flagged(monkeypatch, tmp_path):
    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "jarvis.db"))
    monkeypatch.setenv("JARVIS_REQUIRE_PERSISTENCE", "0")
    with TestClient(main.app) as c:
        ok = c.get("/ready")
        assert ok.status_code == 200
        comps = ok.json()["components"]
        for key in ("knowledge_pack_version", "configured_llm_providers", "storage_driver", "webhook_status"):
            assert key in comps

    monkeypatch.setenv("JARVIS_REQUIRE_PERSISTENCE", "1")
    with TestClient(main.app) as c:
        fail = c.get("/ready")
        assert fail.status_code == 503
        assert fail.json()["ready"] is False


def test_backup_wipe_restore_roundtrip_on_sqlite_mongo_compat(tmp_path):
    """Backup -> wipe -> restore round trip (uses SQLite-backed Mongo-compatible SqliteDatabase)."""
    src_store = SqliteStore(tmp_path / "src.db")
    dst_store = SqliteStore(tmp_path / "dst.db")
    obj_store = LocalObjectStore(root=tmp_path / "objects")
    try:
        src_db = SqliteDatabase(src_store)
        dst_db = SqliteDatabase(dst_store)

        async def _run():
            await src_db["memory"].insert_one({"_id": "m1", "text": "remember this"})
            await src_db["conversations"].insert_one({"_id": "c1", "role": "user", "content": "hi"})
            await src_db["app_security"].insert_one({"_id": "424242", "token_version": 2})

            exported = await export_backup(src_db, obj_store, key="backups/drill.json")
            assert exported["counts"]["memory"] == 1
            assert exported["counts"]["conversations"] == 1
            assert exported["counts"]["app_security"] == 1

            # Wipe source collections to prove restore works into empty DB
            await src_db["memory"].delete_many({})
            await src_db["conversations"].delete_many({})
            assert await src_db["memory"].find_one({"_id": "m1"}) is None

            restored = await restore_backup(dst_db, obj_store, key="backups/drill.json")
            assert restored["restored"]["memory"] == 1
            assert (await dst_db["memory"].find_one({"_id": "m1"}))["text"] == "remember this"
            assert (await dst_db["conversations"].find_one({"_id": "c1"}))["content"] == "hi"
            assert (await dst_db["app_security"].find_one({"_id": "424242"}))["token_version"] == 2

        asyncio.run(_run())
    finally:
        src_store.close()
        dst_store.close()
