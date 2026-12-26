import asyncio

import pytest

from core import cache_budget as cb
from core import profile as prof
from core.configuration import load_config


class Clock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t


# ------------------------------------------------------------- ByteBudgetCache
def test_evicts_least_recently_used_by_bytes():
    c = cb.ByteBudgetCache("t", 1500)
    for k in "abc":
        c.put(k, "x" * 300)                       # ~450 bytes each incl. overhead
    c.get("a")                                    # a becomes most recent
    c.put("d", "x" * 300)
    s = c.stats()
    assert s["bytes"] <= 1500 and s["evictions"] >= 1
    assert "a" in c and "d" in c and "b" not in c    # b was the least recently used


def test_budget_is_never_exceeded_under_load():
    c = cb.ByteBudgetCache("t", 20_000)
    for i in range(500):
        c.put(f"k{i}", "y" * (50 + i))
        assert c.stats()["bytes"] <= 20_000


def test_oversized_item_is_rejected_without_flushing_cache():
    c = cb.ByteBudgetCache("t", 1000)
    c.put("keep", "small")
    assert c.put("huge", "z" * 5000) is False
    assert "keep" in c and "huge" not in c and c.stats()["rejected"] == 1


def test_entry_cap_and_overwrite_accounting():
    c = cb.ByteBudgetCache("t", 10_000, max_entries=3)
    for i in range(6):
        c.put(i, "v")
    assert len(c) == 3
    c.put(5, "v" * 100)
    c.put(5, "v")
    only = c.stats()["bytes"]
    c.clear()
    assert c.stats()["bytes"] == 0 and only > 0


def test_ttl_expiry_with_fake_clock():
    clk = Clock()
    c = cb.ByteBudgetCache("t", 10_000, ttl=60, clock=clk)
    c.put("a", 1)
    clk.t = 59
    assert c.get("a") == 1
    clk.t = 200
    assert c.get("a") is None and "a" not in c and c.stats()["bytes"] == 0


def test_dict_like_interface_used_by_llm_router():
    c = cb.ByteBudgetCache("t", 10_000)
    c["k"] = ("answer", 1.0)
    assert c["k"] == ("answer", 1.0) and list(c) == ["k"] and c.pop("k") == ("answer", 1.0)
    with pytest.raises(KeyError):
        c["missing"]
    with pytest.raises(KeyError):
        del c["missing"]


def test_shrink_and_shrink_all_and_registry():
    a, b = cb.ByteBudgetCache("a", 10_000), cb.ByteBudgetCache("b", 10_000)
    for i in range(20):
        a.put(i, "x" * 200)
        b.put(i, "x" * 200)
    before = cb.total_cache_bytes()
    freed = cb.shrink_all(0.25)
    assert freed > 0 and cb.total_cache_bytes() < before
    assert a.stats()["bytes"] <= 2500 and b.stats()["bytes"] <= 2500
    assert a in cb.all_caches() and b in cb.all_caches()


def test_invalid_budget_rejected_and_env_budget(monkeypatch):
    with pytest.raises(ValueError):
        cb.ByteBudgetCache("t", 0)
    monkeypatch.setenv("JARVIS_CACHE_X_KB", "64")
    assert cb.budget_from_env("x", 8) == 64 * 1024
    monkeypatch.setenv("JARVIS_CACHE_X_KB", "junk")
    assert cb.budget_from_env("x", 128) == 128 * 1024           # bad value -> default
    monkeypatch.setenv("JARVIS_CACHE_X_KB", "1")
    assert cb.budget_from_env("x", 128) == 16 * 1024            # floor: a cache is never absurdly tiny


# ------------------------------------------------------------- MemoryGuard
def test_guard_ok_shrunk_critical_and_rate_limit(monkeypatch):
    c = cb.ByteBudgetCache("guarded", 100_000)
    for i in range(50):
        c.put(i, "x" * 500)
    clk, rss = Clock(), [100.0]
    g = cb.MemoryGuard(rss_fn=lambda: rss[0], clock=clk, min_interval=5)
    assert g.check() == "ok" and len(c) == 50
    rss[0] = 400.0
    clk.t = 1
    assert g.check() == "ok"                      # rate limited: not re-read within 5 s
    clk.t = 10
    assert g.check() == "shrunk" and c.stats()["bytes"] <= 25_000
    rss[0] = 480.0
    clk.t = 20
    assert g.check() == "critical" and len(c) == 0
    rss[0] = 120.0
    clk.t = 30
    assert g.check() == "ok" and g.shrinks == 2
    assert set(g.status()) >= {"rss_mb", "soft_mb", "hard_mb", "state", "cache_bytes"}


def test_default_limits_leave_headroom_under_512mb():
    g = cb.MemoryGuard()
    assert g.soft_mb < g.hard_mb < 512 and g.soft_mb <= 400


def test_llm_router_cache_is_byte_budgeted(monkeypatch):
    monkeypatch.setenv("JARVIS_CACHE_LLM_KB", "16")
    from brain.llm.llm_router import LLMRouter
    r = LLMRouter(load_config())
    assert isinstance(r._cache, cb.ByteBudgetCache)
    for i in range(200):
        r._cache[f"q{i}"] = ("a" * 2000, 0.0)
    assert r._cache.stats()["bytes"] <= 16 * 1024 and r._cache.stats()["evictions"] > 0


# ------------------------------------------------------------- profiles
@pytest.fixture(autouse=True)
def clean(monkeypatch):
    for n in ("JARVIS_PROFILE", "RENDER", "RENDER_EXTERNAL_URL", "JARVIS_TELEGRAM_MODE", "JARVIS_ENABLE_VECTOR",
              "MONGODB_URI", "JARVIS_USE_MONGO"):
        monkeypatch.delenv(n, raising=False)


def test_profile_resolution(monkeypatch):
    assert prof.resolve_profile() == "local-full"
    monkeypatch.setenv("RENDER", "true")
    assert prof.resolve_profile() == "render-free"            # auto on Render
    monkeypatch.setenv("JARVIS_PROFILE", "local-full")
    assert prof.resolve_profile() == "local-full"             # explicit wins
    monkeypatch.setenv("JARVIS_PROFILE", "bogus")
    assert prof.resolve_profile() == "render-free"            # invalid -> auto, never crashes


def test_render_free_forces_webhook_and_no_vector(monkeypatch):
    monkeypatch.setenv("JARVIS_PROFILE", "render-free")
    monkeypatch.setenv("JARVIS_TELEGRAM_MODE", "polling")
    monkeypatch.setenv("JARVIS_ENABLE_VECTOR", "1")
    cfg = load_config()
    assert cfg.profile == "render-free" and cfg.telegram_mode == "webhook" and cfg.enable_vector is False


def test_local_full_keeps_polling_and_vector(monkeypatch):
    monkeypatch.setenv("JARVIS_PROFILE", "local-full")
    monkeypatch.setenv("JARVIS_TELEGRAM_MODE", "polling")
    monkeypatch.setenv("JARVIS_ENABLE_VECTOR", "1")
    cfg = load_config()
    assert cfg.telegram_mode == "polling" and cfg.enable_vector is True


def test_require_local_full_gives_honest_message():
    assert prof.require_local_full("Running tests", "local-full") is None
    msg = prof.require_local_full("Running tests", "render-free")
    assert "Running tests" in msg and "local-full" in msg and "shell" in msg


def test_feature_table_explains_why(monkeypatch):
    monkeypatch.setenv("JARVIS_PROFILE", "render-free")
    monkeypatch.setenv("JARVIS_PLATFORM", "render")        # ephemeral-disk host (persistence message is platform based)
    feats = {f.name: f for f in prof.features(load_config())}
    assert feats["code execution (sandbox)"].enabled is False and "local-full" in feats["code execution (sandbox)"].reason
    assert feats["external AI"].enabled is False and "ARIA_STRICT_NO_LLM" in feats["external AI"].reason
    assert "erased on restart" in feats["persistent memory"].reason
    assert feats["knowledge pack"].enabled and feats["maths engine"].enabled


# ------------------------------------------------------------- /status + retrieval cache
def test_status_shows_profile_features_and_memory(monkeypatch, tmp_path):
    from brain.telegram.local_router import LOCAL_ROUTER
    from storage.sqlite_store import SqliteStore
    monkeypatch.setenv("JARVIS_PROFILE", "render-free")
    monkeypatch.setenv("JARVIS_KNOWLEDGE_DB", str(tmp_path / "none.db"))
    out = asyncio.run(LOCAL_ROUTER.route("/status", "c", SqliteStore(tmp_path / "s.db"), None))
    assert "Profile: render-free" in out and "off code execution" in out and "off external AI" in out
    assert "MB used" in out and "caches" in out


def test_retrieval_results_are_cached(monkeypatch, tmp_path):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import build_knowledge_pack
    from brain.telegram import local_router
    from storage.sqlite_store import SqliteStore

    pack_path = tmp_path / "k.db"
    build_knowledge_pack.main(["--source", "seed", "--out", str(pack_path)])
    monkeypatch.setenv("JARVIS_KNOWLEDGE_DB", str(pack_path))
    monkeypatch.setattr(local_router, "_RETRIEVAL", None)
    store = SqliteStore(tmp_path / "c.db")

    async def ask(q):
        return await local_router.LOCAL_ROUTER.route(q, "chat", store, None)
    first = asyncio.run(ask("What is binary search?"))
    store.kv_set("last_topic:chat", "")                   # same context for the repeat
    second = asyncio.run(ask("What is binary search?"))
    unknown = asyncio.run(ask("What is the capital of Mongolia?"))
    unknown2 = asyncio.run(ask("What is the capital of Mongolia?"))
    st = local_router._retrieval_cache().stats()
    assert first == second and unknown is None and unknown2 is None
    assert st["hits"] >= 2 and st["bytes"] <= st["max_bytes"]    # positive AND negative results are cached
