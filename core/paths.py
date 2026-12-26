"""Single source of truth for EVERY filesystem location JARVIS uses. Never raises on permission problems.

DATA_DIR resolution (first writable wins; writability is tested by really creating and deleting a temp file):
  JARVIS_DATA_DIR -> ARIA_DATA_DIR -> legacy /var/data (only if it exists AND is writable) -> <repo>/data -> <tmp>/jarvis_data
Explicitly configured file paths (ARIA_OPEN_KNOWLEDGE_DB, ARIA_ALERT_DB_PATH, JARVIS_DB_PATH, ...) are honoured when their folder is
writable; otherwise the file keeps its name but lands in DATA_DIR, with ONE warning. Legacy DB filenames are never renamed.
Non-root containers, read-only root filesystems and hosts without a persistent disk therefore start normally and say so in
/status and scripts/doctor.py (``describe()``). Everything uses pathlib: Windows and Linux safe.
"""
from __future__ import annotations

import logging
import os
import shutil
import tempfile
import threading
from pathlib import Path

logger = logging.getLogger("aria")
BASE_DIR = Path(__file__).resolve().parents[1]
_LEGACY_DATA = Path("/var/data")
_lock = threading.Lock()
_choice: dict | None = None
_warned: set[str] = set()


def _warn_once(key: str, msg: str, *args) -> None:
    if key not in _warned:
        _warned.add(key)
        logger.warning(msg, *args)


def probe_writable(directory: Path) -> tuple[bool, str]:
    """Create the directory if needed and prove it is writable by creating and removing a real file."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".jarvis_write_test_", delete=True):
            pass
        return True, ""
    except OSError as exc:
        return False, f"{exc.__class__.__name__}: {exc.strerror or exc}"


def _candidates() -> list[tuple[str, Path]]:
    out: list[tuple[str, Path]] = []
    for env in ("JARVIS_DATA_DIR", "ARIA_DATA_DIR"):
        v = os.getenv(env, "").strip()
        if v:
            out.append((env, Path(v).expanduser()))
    if _LEGACY_DATA.is_dir():
        out.append(("legacy /var/data", _LEGACY_DATA))
    out.append(("repository data folder", BASE_DIR / "data"))
    out.append(("temporary folder", Path(tempfile.gettempdir()) / "jarvis_data"))
    return out


def _decide() -> dict:
    global _choice
    with _lock:
        if _choice is not None:
            return _choice
        notes: list[str] = []
        for label, cand in _candidates():
            ok, why = probe_writable(cand)
            if ok:
                is_tmp = label == "temporary folder"
                explicit = label in ("JARVIS_DATA_DIR", "ARIA_DATA_DIR", "legacy /var/data")
                persistent = "no" if is_tmp else ("yes" if os.getenv("JARVIS_DATA_PERSISTENT") == "1" else "unknown")
                if label == "repository data folder" and os.getenv("RENDER"):
                    persistent = "no"                     # image filesystem on Render is ephemeral
                _choice = {"path": cand, "source": label, "writable": True, "persistent": persistent,
                           "fallback_reasons": notes, "explicit": explicit}
                break
            notes.append(f"{label} ({cand}): {why}")
        else:                                              # nothing writable at all: run with a private temp dir
            cand = Path(tempfile.mkdtemp(prefix="jarvis_data_"))
            _choice = {"path": cand, "source": "private temporary folder", "writable": True, "persistent": "no",
                       "fallback_reasons": notes, "explicit": False}
        if notes:
            logger.warning("[Paths] data directory: %s (%s). Skipped: %s", _choice["path"], _choice["source"], "; ".join(notes))
        else:
            logger.info("[Paths] data directory: %s (%s)", _choice["path"], _choice["source"])
        return _choice


def reset_for_tests() -> None:
    global _choice
    with _lock:
        _choice = None
        _warned.clear()


def data_dir() -> Path:
    return _decide()["path"]


def is_ephemeral() -> bool:
    """True when stored files may not survive a restart (temp fallback, Render image disk, or an unmounted free-tier host)."""
    ch = _decide()
    if ch["persistent"] == "yes":
        return False
    if ch["persistent"] == "no":
        return True
    from core.platform_cfg import platform
    return platform() == "render" and ch["source"] != "legacy /var/data"


def describe() -> dict:
    ch = _decide()
    try:
        free = shutil.disk_usage(ch["path"]).free
    except OSError:
        free = -1
    return {"data_dir": str(ch["path"]), "source": ch["source"], "writable": ch["writable"], "persistent": ch["persistent"],
            "ephemeral_notice": is_ephemeral(), "free_mb": free // (1024 * 1024) if free >= 0 else None,
            "fallback_reasons": ch["fallback_reasons"]}


def _sub(*parts: str) -> Path:
    """data_dir()/parts, created lazily; falls back to the temp folder if even that fails."""
    p = data_dir().joinpath(*parts)
    ok, why = probe_writable(p)
    if ok:
        return p
    alt = Path(tempfile.gettempdir()) / "jarvis_data" / Path(*parts)
    _warn_once(f"sub:{p}", "[Paths] %s is not writable (%s); using %s", p, why, alt)
    alt.mkdir(parents=True, exist_ok=True)
    return alt


def resolve_file(explicit: str | os.PathLike | None, env: tuple[str, ...], filename: str, legacy_names: tuple[str, ...] = ()) -> Path:
    """A writable file location. explicit -> env vars -> DATA_DIR/<filename>. An unwritable folder triggers a fallback, never an error."""
    wanted = [str(explicit)] if explicit else []
    wanted += [os.getenv(e, "").strip() for e in env if os.getenv(e, "").strip()]
    for w in wanted:
        p = Path(w).expanduser()
        ok, why = probe_writable(p.parent)
        if ok:
            return p
        fallback = data_dir() / p.name
        _warn_once(f"file:{p}", "[Paths] cannot use %s (%s); using %s instead", p, why, fallback)
        return fallback
    for name in (filename, *legacy_names):                    # keep legacy filenames when they already exist
        if (data_dir() / name).exists():
            return data_dir() / name
    return data_dir() / filename


# ---------------------------------------------------------------- named locations
def state_db(explicit: str | None = None) -> Path:
    return resolve_file(explicit, ("JARVIS_DB_PATH",), "jarvis.db")


def knowledge_db() -> Path:
    """READ-ONLY knowledge pack: env override, else the pack baked into the image (<repo>/data), else DATA_DIR. Never created."""
    env = os.getenv("JARVIS_KNOWLEDGE_DB", "").strip()
    if env:
        return Path(env).expanduser()
    baked = BASE_DIR / "data" / "knowledge.db"
    return baked if baked.is_file() else data_dir() / "knowledge.db"


def open_knowledge_db(explicit: str | None = None) -> Path:
    return resolve_file(explicit, ("ARIA_OPEN_KNOWLEDGE_DB",), "aria_open_knowledge.sqlite3")


def alerts_db(explicit: str | None = None) -> Path:
    return resolve_file(explicit, ("ARIA_ALERT_DB_PATH",), "aria_alerts.sqlite3", ("alerts.sqlite3",))


def workspace_db(explicit: str | None = None) -> Path:
    return resolve_file(explicit, ("ARIA_WORKSPACE_DB_PATH",), "aria_workspace.sqlite3")


def proactive_db(explicit: str | None = None) -> Path:
    return resolve_file(explicit, ("ARIA_PROACTIVE_DB_PATH",), "aria_proactive.sqlite3")


def learned_db() -> Path:
    return resolve_file(None, ("JARVIS_LEARNED_DB",), "jarvis_learned.db")


def tasks_json() -> Path:
    return resolve_file(None, (), "tasks.json")


def knowledge_dir() -> Path:
    baked = BASE_DIR / "data" / "knowledge"
    return baked if baked.is_dir() else _sub("knowledge")


def vector_dir() -> Path:
    for env in ("JARVIS_VECTOR_PERSIST_PATH", "RENDER_PERSISTENT_DIR"):
        v = os.getenv(env, "").strip()
        if v and probe_writable(Path(v).expanduser())[0]:
            return Path(v).expanduser()
    return _sub("aria_vectors")


def cache_dir() -> Path:
    return _sub("cache")


def backups_dir() -> Path:
    return _sub("backups")


def logs_dir() -> Path:
    return _sub("logs")


def workspaces_dir() -> Path:
    v = os.getenv("JARVIS_WORKSPACE_DIR", "").strip()
    if v and probe_writable(Path(v).expanduser())[0]:
        return Path(v).expanduser()
    return _sub("workspaces")


def engineering_workspace() -> Path:
    v = os.getenv("ARIA_ENGINEERING_WORKSPACE_DIR", "").strip()
    if v and probe_writable(Path(v).expanduser())[0]:
        return Path(v).expanduser()
    return _sub("engineering-workspace")


def file_workspace() -> Path:
    v = os.getenv("ARIA_FILE_WORKSPACE", "").strip()
    if v and probe_writable(Path(v).expanduser())[0]:
        return Path(v).expanduser()
    return _sub("files")


def repository_root() -> Path:
    """The project checkout (never the current working directory)."""
    return BASE_DIR
