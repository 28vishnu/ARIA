#!/usr/bin/env python
"""Startup self-check: component status, memory use, and missing config NAMES (never values).

  python scripts/doctor.py          exit 0 = can run, 1 = a required item is missing
"""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def rss_mb() -> float:
    try:
        for line in open("/proc/self/status"):
            if line.startswith("VmRSS"):
                return int(line.split()[1]) / 1024
    except OSError:
        pass
    try:
        import resource
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    except Exception:
        return -1.0


def main() -> int:
    from core import telegram_setup as ts
    from core.configuration import load_config

    ts.apply_owner_alias()
    cfg = load_config()
    required, optional, problems = [], [], []
    print("JARVIS doctor\n")

    def row(name: str, state: str, note: str = "") -> None:
        print(f"  {name:<24} {state:<9} {note}")

    print("Python / packages")
    row("python", "ok" if sys.version_info >= (3, 11) else "FAIL", sys.version.split()[0])
    for mod in ("fastapi", "uvicorn", "httpx", "sympy"):
        try:
            __import__(mod)
            row(mod, "ok")
        except ImportError:
            row(mod, "MISSING", "pip install -r requirements.txt")
            problems.append(mod)
    for mod, why in (("chromadb", "JARVIS_ENABLE_VECTOR=1"), ("motor", "MongoDB"), ("sentence_transformers", "local embeddings")):
        try:
            __import__(mod)
            row(mod, "ok", "(optional)")
        except ImportError:
            row(mod, "absent", f"(optional: {why})")

    print("\nConfiguration (names only)")
    if not ts.bot_token():
        required.append("TELEGRAM_TOKEN")
    if not os.getenv("ALLOWED_TELEGRAM_USER_ID", "").strip():
        required.append("ALLOWED_TELEGRAM_USER_ID (or JARVIS_OWNER_IDS)")
    for name in ("MONGODB_URI", "TELEGRAM_WEBHOOK_SECRET", "RENDER_EXTERNAL_URL", "KNOWLEDGE_PACK_URL"):
        if not os.getenv(name, "").strip():
            optional.append(name)
    for n in required:
        row(n, "MISSING", "required")
    for n in optional:
        row(n, "unset", "optional")
    row("platform / profile", "ok", f"{cfg.platform} / {cfg.profile}")
    from core import paths as _paths
    _d = _paths.describe()
    row("data directory", "ok" if _d["writable"] else "FAIL", f"{_d['data_dir']} ({_d['source']}); writable {'yes' if _d['writable'] else 'no'}; "
        f"persistent {_d['persistent']}; free {_d['free_mb']} MB")
    for why in _d["fallback_reasons"]:
        row("  skipped", "info", why[:100])
    row("mode", "ok", cfg.telegram_mode)
    row("external LLM", "off" if cfg.strict_no_llm else "allowed", "ARIA_STRICT_NO_LLM")

    print("\nStorage")
    try:
        from storage.sqlite_store import SqliteStore
        store = SqliteStore(cfg.db_path)
        row("local database", "ok", f"{cfg.db_path} (schema {store.schema_version()})")
        store.close()
    except Exception as exc:
        row("local database", "FAIL", exc.__class__.__name__)
        problems.append("local database")
    from brain.knowledge.pack import KnowledgePack
    kp = Path(cfg.knowledge_db)
    kp = kp if kp.is_absolute() or kp.exists() else ROOT / kp
    pack = KnowledgePack(kp)
    if pack.available:
        st = pack.stats()
        row("knowledge pack", "ok", f"{st['docs']} articles, {kp.stat().st_size / 1e6:.1f} MB")
    else:
        row("knowledge pack", "MISSING", f"{pack.error}; run scripts/fetch_knowledge_pack.py")
    from core.platform_cfg import persistent_disk
    if not persistent_disk():
        row("persistence", "WARN" if not cfg.use_mongo else "ok",
            "chat memory is erased on restart (no MONGODB_URI)" if not cfg.use_mongo else "external database")

    print(f"\nMemory: {rss_mb():.0f} MB resident (Render free tier limit: 512 MB)")
    if required or problems:
        print(f"\nNOT READY. Missing required: {', '.join(required + problems)}")
        return 1
    print("\nReady to run.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
