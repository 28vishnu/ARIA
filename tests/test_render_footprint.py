"""Render free-tier guards: no heavy optional deps at runtime unless explicitly enabled."""
import subprocess
import sys
import textwrap

from core.null_vector import NullVectorCollection


def test_null_vector_is_chroma_shaped_and_empty():
    v = NullVectorCollection()
    v.add(ids=["1"], documents=["x"])
    v.delete(ids=["1"])
    assert v.query(query_texts=["x"])["documents"] == [[]]
    assert v.get(ids=["1"])["ids"] == [] and v.count() == 0


def _probe(code: str) -> str:
    out = subprocess.run([sys.executable, "-c", textwrap.dedent(code)], capture_output=True, text=True,
                         timeout=180)
    assert out.returncode == 0, out.stderr[-800:]
    return out.stdout.strip()


def test_runtime_does_not_import_heavy_modules_by_default(tmp_path):
    res = _probe(f"""
        import os, sys
        os.environ.update(JARVIS_DB_PATH=r"{tmp_path / 'f.db'}", ALLOWED_TELEGRAM_USER_ID="1")
        os.environ.pop("MONGODB_URI", None); os.environ.pop("JARVIS_ENABLE_VECTOR", None)
        import asyncio, main
        from fastapi.testclient import TestClient
        with TestClient(main.app) as c:
            c.get("/health")
            print(asyncio.run(main.process_task("What is binary search?", "c", "r", main.app.state))[:0])
        bad = [m for m in ("torch", "chromadb", "sentence_transformers", "sympy", "onnxruntime", "pandas")
               if m in sys.modules]
        print("LOADED=" + ",".join(bad))
    """)
    assert [l for l in res.splitlines() if l.startswith("LOADED=")] == ["LOADED="], res


def test_sympy_loaded_only_for_math_requests(tmp_path):
    res = _probe(f"""
        import os, sys, asyncio
        os.environ.update(JARVIS_DB_PATH=r"{tmp_path / 'g.db'}", ALLOWED_TELEGRAM_USER_ID="1")
        os.environ.pop("MONGODB_URI", None)
        import main
        from fastapi.testclient import TestClient
        with TestClient(main.app) as c:
            before = "sympy" in sys.modules
            r = asyncio.run(main.process_task("2+2*5", "c", "r", main.app.state))
            print(before, "sympy" in sys.modules, r)
    """)
    assert [l for l in res.splitlines() if l.startswith("False ") or l.startswith("True ")] == ["False True 12"], res


def test_idle_and_peak_memory_budget_enforced(tmp_path):
    """Render free tier: idle RSS < 250 MB, peak < 400 MB (512 MB hard limit)."""
    res = _probe(f"""
        import os, asyncio
        os.environ.update(JARVIS_DB_PATH=r"{tmp_path / 'm.db'}", ALLOWED_TELEGRAM_USER_ID="1")
        for n in ("MONGODB_URI", "JARVIS_ENABLE_VECTOR"):
            os.environ.pop(n, None)
        from core.cache_budget import rss_mb
        import main
        from fastapi.testclient import TestClient
        with TestClient(main.app) as c:
            c.get("/health")
            idle = rss_mb()
            for i in range(30):
                c.get("/ready")
            asyncio.run(main.process_task("2+2*5", "c", "r", main.app.state))   # loads sympy (worst lazy import)
            asyncio.run(main.process_task("What is binary search?", "c", "r", main.app.state))
            peak = rss_mb()
        print(f"MEM idle={{idle:.0f}} peak={{peak:.0f}}")
    """)
    line = [l for l in res.splitlines() if l.startswith("MEM ")][-1]
    idle, peak = (int(x.split("=")[1]) for x in line.split()[1:])
    assert idle < 250, line
    assert peak < 400, line
