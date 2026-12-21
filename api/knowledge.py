"""Knowledge pack status & manifest endpoint reporting real document counts, domains, and freshness."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter

from brain.knowledge.pack import get_pack
from brain.knowledge import pack_manifest
from core import paths as _paths

router = APIRouter(tags=["JARVIS knowledge"])


def build_knowledge_status(pack_path: Path | None = None) -> dict[str, Any]:
    target = pack_path or _paths.knowledge_db()
    pack = get_pack(str(target))
    if not pack.available:
        return {
            "available": False,
            "path": str(target),
            "version": None,
            "sha256": None,
            "docs": 0,
            "chunks": 0,
            "domains": {},
            "sources": [],
            "freshness": "unavailable",
            "error": pack.error,
        }

    st = pack.stats()
    docs, chunks = int(st.get("docs", 0)), int(st.get("chunks", 0))
    sources = pack.sources_summary()
    try:
        sha256 = pack_manifest.file_sha256(target) if target.is_file() else None
        manifest = pack_manifest.verify_manifest(target) if target.is_file() else {"present": False, "valid": False}
    except OSError as exc:
        sha256, manifest = None, {"present": False, "valid": False, "errors": [exc.__class__.__name__]}
    unlicensed = sum(int(x.get("docs") or 0) for x in sources if not (x.get("license") or "").strip())
    ready = pack_manifest.readiness(docs, chunks, st.get("built_at"), unlicensed=unlicensed)
    licenses: dict[str, int] = {}
    for x in sources:
        key = (x.get("license") or "").strip() or "unknown"
        licenses[key] = licenses.get(key, 0) + int(x.get("docs") or 0)
    return {
        "available": True,
        "path": str(target),
        "version": st.get("built_at") or st.get("schema_version") or "1",
        "schema_version": st.get("schema_version"),
        "tier": st.get("tier"),
        "sha256": sha256,
        "docs": docs,
        "chunks": chunks,
        "domains": pack.domain_counts(),
        "sources": sources,
        "licenses": licenses,
        "freshness": st.get("built_at") or "unknown",
        "freshness_state": ready["freshness"],
        "age_days": ready["age_days"],
        "readiness": ready,
        "manifest": manifest,
    }


@router.get("/knowledge/status")
def knowledge_status():
    """Owner-authenticated knowledge pack status (real counts only)."""
    return build_knowledge_status()
