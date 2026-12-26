"""Read-only unified integration status endpoint for ARIA.

Reports configuration and local token-record presence only. It does not call
external providers, expose secrets, or mutate user data.
"""
from __future__ import annotations

from core import paths as _paths
import os
import sqlite3
from pathlib import Path
from typing import Any

from fastapi import APIRouter

router = APIRouter(tags=["ARIA JARVIS status"])


def _db_path() -> str:
    return str(_paths.alerts_db())


def _table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1", (table,)
    ).fetchone()
    return row is not None


def build_status(db_path: str | None = None, env: dict[str, str] | None = None) -> dict[str, Any]:
    """Build a safe status summary; injectable arguments make this testable."""
    environ = env if env is not None else os.environ
    path = db_path if db_path is not None else (environ.get("ARIA_ALERT_DB_PATH") or str(_paths.alerts_db()))
    result: dict[str, Any] = {
        "service": "ARIA JARVIS integrations",
        "database": {"configured": bool(path), "exists": Path(path).exists() if path != ":memory:" else True},
        "integrations": {
            "telegram_notifications": {"configured": bool((environ.get("TELEGRAM_BOT_TOKEN") or environ.get("TELEGRAM_TOKEN")) and (environ.get("ADMIN_CHAT_ID") or environ.get("TELEGRAM_CHAT_ID")))},
            "github_webhook": {"configured": bool(environ.get("GITHUB_WEBHOOK_SECRET"))},
            "gmail_readonly": {"connected": False, "scope": "read-only"},
            "google_calendar_readonly": {"connected": False, "scope": "read-only"},
            "google_drive_readonly": {"connected": False, "scope": "read-only"},
        },
        "alerts": {"pending_urgent": None, "pending_digest": None},
        "notes": [
            "Connected means an encrypted token record exists locally; it does not prove the provider token is currently valid.",
            "This endpoint never returns tokens, OAuth secrets, webhook secrets, email contents, or file contents.",
        ],
    }
    if path == ":memory:" or Path(path).exists():
        try:
            conn = sqlite3.connect(path, timeout=3)
            conn.row_factory = sqlite3.Row
            try:
                tables = {
                    name: _table_exists(conn, name)
                    for name in ("gmail_oauth_tokens", "calendar_oauth_tokens", "drive_oauth_tokens", "alerts")
                }
                result["database"]["readable"] = True
                for key, table in (("gmail_readonly", "gmail_oauth_tokens"), ("google_calendar_readonly", "calendar_oauth_tokens"), ("google_drive_readonly", "drive_oauth_tokens")):
                    if tables[table]:
                        row = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()
                        result["integrations"][key]["connected"] = int(row["n"]) > 0
                    else:
                        result["integrations"][key]["token_store_initialized"] = False
                if tables["alerts"]:
                    rows = conn.execute("SELECT status, COUNT(*) AS n FROM alerts GROUP BY status").fetchall()
                    counts = {row["status"]: int(row["n"]) for row in rows}
                    result["alerts"]["pending_urgent"] = counts.get("pending_immediate", 0)
                    result["alerts"]["pending_digest"] = counts.get("pending_digest", 0)
                else:
                    result["alerts"]["pending_urgent"] = 0
                    result["alerts"]["pending_digest"] = 0
            finally:
                conn.close()
        except (sqlite3.Error, OSError):
            result["database"]["readable"] = False
    else:
        result["database"]["readable"] = False

    from brain.llm.router_v2 import resolve_llm_mode
    from core.configuration import load_config

    cfg = load_config()
    llm_mode = resolve_llm_mode(dict(environ))
    configured_providers = [
        name
        for name, env_key in (
            ("mistral", "MISTRAL_API_KEY"),
            ("groq", "GROQ_API_KEY"),
            ("gemini", "GEMINI_API_KEY"),
            ("openrouter", "OPENROUTER_API_KEY"),
            ("nvidia", "NVIDIA_API_KEY"),
            ("ollama", "OLLAMA_BASE_URL"),
            ("openai_compatible_local", "LOCAL_LLM_BASE_URL"),
        )
        if str(environ.get(env_key, "")).strip()
    ]
    def _has_mod(mod: str) -> bool:
        try:
            __import__(mod)
            return True
        except ImportError:
            return False

    result["capabilities"] = {
        "llm_mode": llm_mode,
        "llm_enabled": llm_mode != "off" and bool(configured_providers),
        "configured_llm_providers": configured_providers,
        "local_knowledge_pack": _paths.knowledge_db().is_file(),
        "vector_search": bool(cfg.enable_vector and _has_mod("chromadb")),
        "web_search": bool(cfg.enable_web and str(environ.get("TAVILY_API_KEY", "")).strip()),
        "voice_tts": _has_mod("edge_tts"),
        "voice_stt": False,
        "ocr": _has_mod("rapidocr_onnxruntime"),
        "mongodb": bool(cfg.use_mongo and str(environ.get("MONGODB_URI", "")).strip()),
        "storage_driver": cfg.storage_driver,
    }
    return result


@router.get("/jarvis/status")
def jarvis_status():
    """Owner-authenticated by default under ARIA's existing auth middleware."""
    return build_status()
