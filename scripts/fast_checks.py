#!/usr/bin/env python
"""The three fast checks after every unit: (1) compileall + imports, (2) empty-env /health 200, (3) smoke test.
   python scripts/fast_checks.py [module ...]   prints 3 short lines; exit code 1 on any failure."""
from __future__ import annotations

import importlib
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def check_compile(mods: list[str]) -> str:
    r = subprocess.run([sys.executable, "-m", "compileall", "-q", "-x", r"(venv|node_modules|\.git)", str(ROOT)],
                       capture_output=True, text=True)
    if r.returncode:
        return "FAIL compile: " + (r.stdout + r.stderr)[-300:]
    sys.path.insert(0, str(ROOT))
    for m in ["main", *mods]:
        try:
            importlib.import_module(m)
        except Exception as exc:
            return f"FAIL import {m}: {exc.__class__.__name__}: {exc}"
    return "ok compile + imports"


def check_health() -> str:
    port = 8793
    env = {"PATH": os.environ.get("PATH", ""), "HOME": tempfile.gettempdir(), "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
           "JARVIS_DB_PATH": str(Path(tempfile.mkdtemp()) / "fc.db")}
    p = subprocess.Popen([sys.executable, "-m", "uvicorn", "main:app", "--port", str(port)], cwd=ROOT, env=env,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(120):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=1) as r:
                    return f"ok /health {r.status} (empty env)"
            except Exception:
                time.sleep(0.5)
        return "FAIL /health never came up"
    finally:
        p.terminate()
        p.wait(timeout=15)


def check_smoke() -> str:
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "e2e_telegram_smoke.py")], capture_output=True, text=True,
                       timeout=600, cwd=ROOT)
    lines = [l for l in r.stdout.splitlines() if l.startswith("FAIL") or "passed" in l]
    return ("ok smoke " if r.returncode == 0 else "FAIL smoke ") + "; ".join(lines)[-200:]


if __name__ == "__main__":
    results = [check_compile(sys.argv[1:]), check_health(), check_smoke()]
    for line in results:
        print(line)
    sys.exit(1 if any(x.startswith("FAIL") for x in results) else 0)
