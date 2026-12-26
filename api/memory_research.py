"""Owner-authenticated typed-memory, research and answer-verification endpoints (Phase 5).

All routes sit behind the app's private-access middleware (they are NOT in its public allowlist).
"""
from __future__ import annotations

from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from brain.memory.jarvis_memory_system import MEMORY_KINDS, JarvisMemorySystem

router = APIRouter(tags=["JARVIS memory & research"])
_fallback: JarvisMemorySystem | None = None


def memory_system(request: Request) -> JarvisMemorySystem:
    global _fallback
    registry = getattr(request.app.state, "registry", None)
    if registry is not None and registry.has("jarvis_memory_system"):
        return registry.get("jarvis_memory_system")
    if _fallback is None:
        _fallback = JarvisMemorySystem()
    return _fallback


class TypedMemoryIn(BaseModel):
    kind: str
    content: str = Field(min_length=1, max_length=4000)
    source: str = "owner_api"
    confidence: float = 0.85
    ttl_seconds: int | None = Field(default=None, ge=1)


class EditIn(BaseModel):
    content: str = Field(min_length=1, max_length=4000)


class SummarizeIn(BaseModel):
    turns: list[dict[str, Any]]
    session_id: str = "default"


class ResearchIn(BaseModel):
    query: str = Field(min_length=2, max_length=500)
    allow_domains: list[str] | None = None


class VerifyIn(BaseModel):
    answer: str
    evidence: list[dict[str, Any]]


@router.get("/memory/typed")
async def list_typed(request: Request, kind: str | None = None, limit: int = 100):
    if kind and kind not in MEMORY_KINDS:
        raise HTTPException(400, f"kind must be one of {list(MEMORY_KINDS)}")
    items = await memory_system(request).list_memories(kind=kind, limit=min(max(limit, 1), 500))
    return {"kinds": list(MEMORY_KINDS), "count": len(items), "items": items}


@router.post("/memory/typed")
async def add_typed(body: TypedMemoryIn, request: Request):
    if body.kind not in MEMORY_KINDS:
        raise HTTPException(400, f"kind must be one of {list(MEMORY_KINDS)}")
    res = await memory_system(request).remember_typed(
        body.kind, body.content, source=body.source, confidence=body.confidence, ttl_seconds=body.ttl_seconds)
    if not res.get("success"):
        raise HTTPException(422, res.get("reason", "rejected"))
    return res


@router.get("/memory/typed/export")
async def export_typed(request: Request):
    return await memory_system(request).export_memories()


@router.get("/memory/typed/{memory_id}")
async def view_typed(memory_id: str, request: Request):
    rec = await memory_system(request).view_memory(memory_id)
    if rec is None:
        raise HTTPException(404, "memory not found")
    return rec


@router.put("/memory/typed/{memory_id}")
async def edit_typed(memory_id: str, body: EditIn, request: Request):
    res = await memory_system(request).edit_memory(memory_id, body.content)
    if not res.get("success"):
        raise HTTPException(404, res.get("reason", "memory not found"))
    return res


@router.delete("/memory/typed/{memory_id}")
async def forget_typed(memory_id: str, request: Request):
    res = await memory_system(request).forget_by_id(memory_id)
    if not res.get("success"):
        raise HTTPException(404, "memory not found")
    return res


@router.post("/memory/consolidate")
async def consolidate(request: Request):
    return await memory_system(request).consolidate_memories()


@router.post("/memory/summarize")
async def summarize(body: SummarizeIn, request: Request):
    res = await memory_system(request).summarize_conversation(body.turns, session_id=body.session_id)
    if not res.get("success"):
        raise HTTPException(422, res.get("reason", "nothing to summarize"))
    return res


@router.post("/research/query")
async def research(body: ResearchIn, request: Request):
    from brain.research.web_research import get_research_service

    svc = get_research_service()
    registry = getattr(request.app.state, "registry", None)
    if svc.router_v2 is None and registry is not None and registry.has("llm_router"):
        svc.router_v2 = getattr(registry.get("llm_router"), "v2", None)
    out = await svc.research(body.query, allow_domains=set(body.allow_domains) if body.allow_domains else None)
    return asdict(out)


@router.post("/research/verify")
async def verify(body: VerifyIn):
    from brain.verification.claim_verifier import verify_claims

    return verify_claims(body.answer, body.evidence)
