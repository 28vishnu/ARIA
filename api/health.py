"""Health, readiness, and root status routes extracted from main.py."""
from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from core.configuration import APP_FULL_NAME, APP_NAME, load_config

logger = logging.getLogger("aria")

router = APIRouter(tags=["JARVIS health"])


def _component_report(app, registry) -> dict:
    """Honest per-component status: ok / disabled: reason / failed: reason."""
    cfg = load_config()
    from brain.telegram.local_router import _pack

    def has(name: str) -> bool:
        return registry.has(name)

    pack = _pack(cfg)
    tg = getattr(app.state, "telegram_status", {}) or {}
    tg_state = tg.get("state", "disabled")
    comp = {
        "sqlite_store": (
            "ok"
            if has("sqlite_store") and registry.get("sqlite_store").check()
            else "failed: local database unavailable"
        ),
        "memory_engine": "ok" if has("memory_engine") else "failed: not registered",
        "mongodb": (
            "ok"
            if (cfg.use_mongo and has("mongo_client"))
            else (
                "disabled: not configured (using local SQLite)"
                if not cfg.use_mongo
                else "failed: configured but not connected"
            )
        ),
        "knowledge_pack": (
            "ok" if pack.available else f"disabled: {pack.error or 'not installed'}"
        ),
        "vector_search": (
            "ok"
            if cfg.enable_vector
            else "disabled: JARVIS_ENABLE_VECTOR=0 (SQLite FTS5 is used)"
        ),
        "external_llm": __import__("core.llm_gate", fromlist=["x"])
        .status_line()
        .replace("disabled (", "disabled: ")
        .rstrip(")"),
        "web_lookups": "ok" if cfg.enable_web else "disabled: JARVIS_ENABLE_WEB=0",
        "telegram": (
            ("ok: " + tg_state)
            if tg_state in ("registered", "polling")
            else (f"{'failed' if tg_state == 'failed' else 'disabled'}: {tg.get('reason', '')}")
        ),
    }
    if not cfg.use_mongo:
        from core.platform_cfg import persistent_disk

        comp["memory_persistence"] = (
            "ok: local SQLite on a persistent disk"
            if persistent_disk()
            else "disabled: local SQLite only; erased when a free-tier service restarts"
        )
    from core import paths as _paths

    _d = _paths.describe()
    comp["data_dir"] = f"{_d['data_dir']} ({_d['source']}; persistent {_d['persistent']})"
    comp["platform"] = f"{cfg.platform} (profile {cfg.profile})"
    comp["knowledge_pack_version"] = (
        f"docs:{pack.stats().get('docs', 0)}" if pack.available else "none"
    )
    comp["knowledge_domains"] = pack.domain_counts() if pack.available else {}
    comp["configured_llm_providers"] = [
        name
        for name, key in (
            ("groq", cfg.groq_api_key),
            ("gemini", cfg.gemini_api_key),
            ("openrouter", cfg.openrouter_api_key),
            ("mistral", cfg.mistral_api_key),
            ("nvidia", __import__("os").getenv("NVIDIA_API_KEY", "")),
        )
        if str(key or "").strip()
    ]
    if registry.has("object_store"):
        comp["storage_driver"] = registry.get("object_store").status()
    else:
        comp["storage_driver"] = {"driver": cfg.storage_driver, "available": cfg.storage_driver == "local"}
    comp["webhook_status"] = tg
    return comp


@router.get("/health")
async def health():
    """Liveness probe: confirms the HTTP process can answer requests."""
    return {
        "status": "healthy",
        "live": True,
        "version": "12.0.0",
    }


@router.get("/ready")
async def readiness(req: Request):
    """Readiness probe: reports whether JARVIS's core request services are present."""
    registry = getattr(req.app.state, "registry", None)
    if registry is None:
        return JSONResponse(
            status_code=503,
            content={
                "status": "not_ready",
                "ready": False,
                "reason": "Application service registry has not been initialized.",
                "version": "12.0.0",
            },
        )

    if not registry.has("health_checker"):
        return JSONResponse(
            status_code=503,
            content={
                "status": "not_ready",
                "ready": False,
                "reason": "Health checker is not registered.",
                "version": "12.0.0",
            },
        )

    try:
        checker = registry.get("health_checker")
        result = await checker.check_readiness()
        result["version"] = "12.0.0"
        result["subsystems"] = {
            name: registry.has(name)
            for name in (
                "memory_engine",
                "skill_manager",
                "action_manager",
                "plugin_manager",
                "scheduler",
                "http_client",
            )
        }
        result["components"] = _component_report(req.app, registry)
        result["plugins_loaded"] = (
            list(registry.get("plugin_manager").plugins.keys())
            if registry.has("plugin_manager")
            else []
        )
        if not result.get("ready", False):
            return JSONResponse(status_code=503, content=result)
        return result
    except Exception:
        logger.exception("JARVIS readiness check failed")
        return JSONResponse(
            status_code=503,
            content={
                "status": "not_ready",
                "ready": False,
                "reason": "Readiness check raised an internal error.",
                "version": "12.0.0",
            },
        )


@router.get("/")
async def root():
    return {
        "system": f"{APP_NAME} — {APP_FULL_NAME}",
        "status": "operational",
        "version": "12.0.0",
    }
