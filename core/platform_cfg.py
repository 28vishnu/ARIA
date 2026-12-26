"""Hosting platform awareness: JARVIS_PLATFORM = render | oracle | local (auto-detected), JARVIS_DATA_DIR."""
from __future__ import annotations

import os
from pathlib import Path

PLATFORMS = ("render", "oracle", "local")


def platform() -> str:
    raw = os.getenv("JARVIS_PLATFORM", "").strip().lower()
    if raw in PLATFORMS:
        return raw
    return "render" if (os.getenv("RENDER") or os.getenv("RENDER_EXTERNAL_URL")) else "local"


def data_dir() -> Path:
    """Where persistent local files live (SQLite, workspaces). On Render this is ephemeral; on Oracle/local it persists."""
    from core import paths

    return paths.data_dir()


def persistent_disk() -> bool:
    from core import paths

    return not paths.is_ephemeral()
