"""Object-store abstraction: LocalObjectStore (dev) and S3ObjectStore (prod)."""
from __future__ import annotations

import os
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from core import paths as _paths


class ObjectStore(ABC):
    driver_name: str = "unknown"

    @abstractmethod
    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        raise NotImplementedError

    @abstractmethod
    def get_bytes(self, key: str) -> bytes:
        raise NotImplementedError

    @abstractmethod
    def exists(self, key: str) -> bool:
        raise NotImplementedError

    @abstractmethod
    def list_keys(self, prefix: str = "") -> list[str]:
        raise NotImplementedError

    @abstractmethod
    def delete(self, key: str) -> bool:
        raise NotImplementedError

    def status(self) -> dict[str, Any]:
        return {"driver": self.driver_name, "available": True}


def _safe_rel_key(key: str) -> Path:
    cleaned = str(key or "").strip().lstrip("/\\")
    if not cleaned or ".." in Path(cleaned).parts:
        raise ValueError(f"Invalid object store key: {key!r}")
    return Path(cleaned)


class LocalObjectStore(ObjectStore):
    driver_name = "local"

    def __init__(self, root: Path | str | None = None) -> None:
        if root is not None:
            self.root = Path(root)
        else:
            env_dir = os.getenv("JARVIS_LOCAL_STORAGE_DIR", "").strip()
            self.root = Path(env_dir).expanduser() if env_dir else (_paths.data_dir() / "object_store")
        self.root.mkdir(parents=True, exist_ok=True)

    def _resolve(self, key: str) -> Path:
        rel = _safe_rel_key(key)
        target = (self.root / rel).resolve()
        if self.root.resolve() not in target.parents and target != self.root.resolve():
            raise ValueError(f"Key escapes object store root: {key!r}")
        return target

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        target = self._resolve(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return str(key)

    def get_bytes(self, key: str) -> bytes:
        target = self._resolve(key)
        if not target.is_file():
            raise FileNotFoundError(key)
        return target.read_bytes()

    def exists(self, key: str) -> bool:
        return self._resolve(key).is_file()

    def list_keys(self, prefix: str = "") -> list[str]:
        norm = prefix.strip().lstrip("/\\").replace("\\", "/")
        out: list[str] = []
        for p in sorted(self.root.rglob("*")):
            if p.is_file():
                rel = p.relative_to(self.root).as_posix()
                if not norm or rel.startswith(norm):
                    out.append(rel)
        return out

    def delete(self, key: str) -> bool:
        target = self._resolve(key)
        if target.is_file():
            target.unlink()
            return True
        return False

    def status(self) -> dict[str, Any]:
        return {"driver": "local", "available": True, "root": str(self.root)}


class S3ObjectStore(ObjectStore):
    driver_name = "s3"

    def __init__(
        self,
        *,
        bucket: str | None = None,
        endpoint_url: str | None = None,
        access_key: str | None = None,
        secret_key: str | None = None,
        region: str | None = None,
        client: Any = None,
    ) -> None:
        self.bucket = (bucket or os.getenv("JARVIS_S3_BUCKET", "")).strip()
        self.endpoint_url = (endpoint_url or os.getenv("JARVIS_S3_ENDPOINT_URL", "")).strip() or None
        self.access_key = (access_key or os.getenv("JARVIS_S3_ACCESS_KEY_ID", "")).strip()
        self.secret_key = (secret_key or os.getenv("JARVIS_S3_SECRET_ACCESS_KEY", "")).strip()
        self.region = (region or os.getenv("JARVIS_S3_REGION", "auto")).strip() or "auto"
        self._client = client

    def _get_client(self) -> Any:
        if self._client is not None:
            return self._client
        if not self.bucket:
            raise RuntimeError("JARVIS_S3_BUCKET is not configured.")
        try:
            import boto3  # type: ignore
        except ImportError as exc:
            raise RuntimeError("S3 storage driver requires boto3 to be installed.") from exc
        self._client = boto3.client(
            "s3",
            endpoint_url=self.endpoint_url,
            aws_access_key_id=self.access_key or None,
            aws_secret_access_key=self.secret_key or None,
            region_name=self.region,
        )
        return self._client

    def put_bytes(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        rel = _safe_rel_key(key).as_posix()
        self._get_client().put_object(Bucket=self.bucket, Key=rel, Body=data, ContentType=content_type)
        return rel

    def get_bytes(self, key: str) -> bytes:
        rel = _safe_rel_key(key).as_posix()
        resp = self._get_client().get_object(Bucket=self.bucket, Key=rel)
        body = resp["Body"]
        return body.read() if hasattr(body, "read") else bytes(body)

    def exists(self, key: str) -> bool:
        rel = _safe_rel_key(key).as_posix()
        try:
            self._get_client().head_object(Bucket=self.bucket, Key=rel)
            return True
        except Exception:
            return False

    def list_keys(self, prefix: str = "") -> list[str]:
        resp = self._get_client().list_objects_v2(Bucket=self.bucket, Prefix=prefix)
        return [item["Key"] for item in resp.get("Contents", [])]

    def delete(self, key: str) -> bool:
        rel = _safe_rel_key(key).as_posix()
        self._get_client().delete_object(Bucket=self.bucket, Key=rel)
        return True

    def status(self) -> dict[str, Any]:
        configured = bool(self.bucket and (self._client is not None or (self.access_key and self.secret_key)))
        return {"driver": "s3", "available": configured, "bucket": self.bucket or None}


def build_object_store(driver: str | None = None) -> ObjectStore:
    selected = (driver or os.getenv("JARVIS_STORAGE_DRIVER", "local")).strip().lower()
    if selected == "s3":
        return S3ObjectStore()
    return LocalObjectStore()
