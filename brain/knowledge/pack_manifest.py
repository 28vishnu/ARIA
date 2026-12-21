"""Versioned knowledge-pack manifest, checksum verification and truthful readiness.

The manifest (``<pack>.manifest.json``) is written next to a pack at build/install time. It never replaces the
``.sha256`` sidecar or ``KNOWLEDGE_PACK_URL`` / ``KNOWLEDGE_PACK_SHA256`` handling; it adds auditable metadata.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MANIFEST_VERSION = 1
_SHA_CACHE: dict[tuple[str, int, int], str] = {}


def manifest_path(pack: Path) -> Path:
    return Path(str(pack) + ".manifest.json")


def file_sha256(path: Path) -> str:
    st = path.stat()
    key = (str(path.resolve()), st.st_size, int(st.st_mtime_ns))
    if key not in _SHA_CACHE:
        h = hashlib.sha256()
        with path.open("rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        _SHA_CACHE.clear()
        _SHA_CACHE[key] = h.hexdigest()
    return _SHA_CACHE[key]


def _ro(path: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True, timeout=5)


def inspect_pack(pack: Path) -> dict[str, Any]:
    """Facts read directly from the pack (never from memory or docs)."""
    con = _ro(pack)
    try:
        meta = {k: v for k, v in con.execute("SELECT key,value FROM meta")}
        docs = con.execute("SELECT count(*) FROM docs").fetchone()[0]
        chunks = con.execute("SELECT count(*) FROM chunks").fetchone()[0]
        sources = [
            {"id": r[0], "name": r[1], "license": r[2], "attribution": r[3], "docs": r[4]}
            for r in con.execute(
                "SELECT s.id,s.name,s.license,s.attribution,count(d.id) FROM sources s "
                "LEFT JOIN docs d ON d.source_id=s.id GROUP BY s.id ORDER BY 5 DESC")
        ]
        unlicensed = con.execute(
            "SELECT count(*) FROM docs WHERE coalesce(license,'')=''").fetchone()[0]
    finally:
        con.close()
    return {"meta": meta, "docs": docs, "chunks": chunks, "sources": sources, "unlicensed_docs": unlicensed}


def build_manifest(pack: Path) -> dict[str, Any]:
    info = inspect_pack(pack)
    meta = info["meta"]
    licenses: dict[str, int] = {}
    for s in info["sources"]:
        licenses[s["license"] or "unknown"] = licenses.get(s["license"] or "unknown", 0) + int(s["docs"])
    return {
        "manifest_version": MANIFEST_VERSION,
        "pack_file": pack.name,
        "schema_version": meta.get("schema_version", "unknown"),
        "tier": meta.get("tier", "unknown"),
        "built_at": meta.get("built_at"),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "size_bytes": pack.stat().st_size,
        "sha256": file_sha256(pack),
        "docs": info["docs"],
        "chunks": info["chunks"],
        "unlicensed_docs": info["unlicensed_docs"],
        "licenses": licenses,
        "sources": info["sources"],
    }


def write_manifest(pack: Path) -> Path:
    out = manifest_path(pack)
    tmp = out.with_suffix(".tmp")
    tmp.write_text(json.dumps(build_manifest(pack), indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(out)
    return out


def verify_manifest(pack: Path) -> dict[str, Any]:
    """Compare the manifest with the actual file and contents. Reports problems; never repairs silently."""
    mp = manifest_path(pack)
    if not mp.is_file():
        return {"present": False, "valid": False, "errors": ["manifest_missing"]}
    try:
        man = json.loads(mp.read_text(encoding="utf-8"))
    except Exception:
        return {"present": True, "valid": False, "errors": ["manifest_unreadable"]}
    errors: list[str] = []
    if man.get("sha256") != file_sha256(pack):
        errors.append("sha256_mismatch")
    try:
        info = inspect_pack(pack)
        if man.get("docs") != info["docs"]:
            errors.append("doc_count_mismatch")
        if man.get("chunks") != info["chunks"]:
            errors.append("chunk_count_mismatch")
    except Exception:
        errors.append("pack_unreadable")
    expected = os.getenv("KNOWLEDGE_PACK_SHA256", "").strip().lower()
    if expected and expected != str(man.get("sha256", "")).lower():
        errors.append("differs_from_KNOWLEDGE_PACK_SHA256")
    return {"present": True, "valid": not errors, "errors": errors, "manifest_version": man.get("manifest_version"),
            "pack_built_at": man.get("built_at")}


def readiness(docs: int, chunks: int, built_at: str | None, *, unlicensed: int = 0) -> dict[str, Any]:
    """Truthful readiness: never reports 'ready' for a seed-sized pack."""
    min_docs = int(os.getenv("JARVIS_KNOWLEDGE_MIN_DOCS", "1000") or 1000)
    age_days = None
    if built_at:
        try:
            dt = datetime.fromisoformat(str(built_at).replace("Z", "+00:00"))
            age_days = max(0, (datetime.now(timezone.utc) - dt).days)
        except ValueError:
            pass
    reasons: list[str] = []
    if docs <= 0 or chunks <= 0:
        state = "empty"
        reasons.append("pack contains no documents")
    elif docs < min_docs:
        state = "seed_only" if docs < max(100, min_docs // 10) else "partial"
        reasons.append(f"{docs} documents is below the {min_docs}-document readiness threshold")
    else:
        state = "ready"
    if unlicensed:
        reasons.append(f"{unlicensed} documents have no license recorded")
    freshness = "unknown" if age_days is None else ("stale" if age_days > 180 else "fresh")
    if freshness == "stale":
        reasons.append(f"pack is {age_days} days old")
    return {"state": state, "ready": state == "ready" and not unlicensed, "min_docs": min_docs,
            "age_days": age_days, "freshness": freshness, "reasons": reasons}
