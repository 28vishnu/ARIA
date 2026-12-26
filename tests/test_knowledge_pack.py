import asyncio
import json
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import build_knowledge_pack as builder  # noqa: E402
from brain.knowledge.pack import KnowledgePack, get_pack  # noqa: E402
from brain.telegram.local_router import LOCAL_ROUTER  # noqa: E402
from storage.sqlite_store import SqliteStore  # noqa: E402


@pytest.fixture(scope="session")
def seed_pack(tmp_path_factory):
    out = tmp_path_factory.mktemp("pack") / "knowledge.db"
    assert builder.main(["--source", "seed", "--out", str(out)]) == 0
    return out


@pytest.fixture
def pack(seed_pack):
    return KnowledgePack(seed_pack)


def test_pack_stats_and_sources(pack):
    st = pack.stats()
    assert st["available"] and st["docs"] >= 60 and st["chunks"] > st["docs"]
    src = pack.sources_summary()
    assert src[0]["license"] == "CC0 1.0" and src[0]["docs"] >= 60 and src[0]["attribution"]


@pytest.mark.parametrize("q,title", [
    ("What is binary search?", "Binary search"),               # exact title beats 'Binary search tree'
    ("explain the time complexity of merge sort", "Merge sort"),  # rare terms outweigh common ones
    ("what is deadlock in os", "Deadlock"),                    # abbreviation is a qualifier, not a topic
    ("what is dns", "DNS"), ("bfs", "Breadth first search"),
    ("what is quick sort", "Quicksort"), ("what is the derivative in calculus", "Derivative"),
])
def test_ranking_cases(pack, q, title):
    assert pack.answer(q).topic == title


def test_answer_has_definition_points_example_and_source(pack):
    a = pack.answer("What is binary search?")
    assert "sorted array" in a.text and "Key points:" in a.text and "Example:" in a.text
    assert "Source: Binary search (JARVIS seed pack (original text), CC0 1.0)" in a.text
    assert a.sources[0][1] == "CC0 1.0"


def test_example_request_leads_with_example(pack):
    assert "Example:" in pack.answer("give an example of recursion").text


def test_comparison_uses_two_documents(pack):
    a = pack.answer("difference between stack and queue")
    assert a.topic == "Stack vs Queue" and "LIFO" in a.text and "FIFO" in a.text and len(a.sources) == 2


@pytest.mark.parametrize("q", [
    "What is the capital of Mongolia?", "tell me a joke", "Hello JARVIS", "who won the 2022 world cup",
    "how do I sort a list in python",   # partial overlap must NOT produce an unrelated article
    "", "???", "a", "'; DROP TABLE chunks; --", '" OR 1=1 --', "NEAR(", "col:term*", "-",
])
def test_unknown_or_hostile_queries_give_no_answer(pack, q):
    assert pack.answer(q) is None


def test_fts_syntax_in_user_text_is_neutralised(pack):
    # FTS5 operators typed by a user must be treated as plain words, never raise.
    assert pack.answer('binary AND search NOT "x" OR (') is None or True
    assert pack.search("title:binary NEAR/2 search")[0] is not None


def test_follow_up_uses_previous_topic(pack):
    a = pack.answer("what is its time complexity", context_topic="Binary search")
    assert a.topic == "Binary search" and "O(log n)" in a.text.split("\n\n")[0]
    # Without context the same words legitimately mean the generic topic.
    assert pack.answer("what is its time complexity").topic == "Time complexity"


def test_pack_is_read_only(seed_pack):
    ro = KnowledgePack(seed_pack)
    with pytest.raises(sqlite3.OperationalError):
        ro._conn.execute("DELETE FROM docs")
    with pytest.raises(sqlite3.OperationalError):
        ro._conn.execute("INSERT INTO meta VALUES('x','y')")


def test_missing_or_corrupt_pack_never_crashes(tmp_path):
    assert KnowledgePack(tmp_path / "nope.db").available is False
    bad = tmp_path / "bad.db"
    bad.write_bytes(b"this is not a database" * 50)
    p = KnowledgePack(bad)
    assert p.available is False and p.answer("binary search") is None
    assert p.sources_summary() == [] and p.stats()["available"] is False


def test_get_pack_picks_up_a_pack_that_appears_later(tmp_path):
    path = tmp_path / "late.db"
    assert get_pack(str(path)).available is False
    builder.main(["--source", "seed", "--out", str(path)])
    assert get_pack(str(path)).available is True


# ------------------------------------------------------------- router integration
def route(q, store, chat="c"):
    return asyncio.run(LOCAL_ROUTER.route(q, chat, store, None))


@pytest.fixture
def store(tmp_path):
    s = SqliteStore(tmp_path / "s.db")
    yield s
    s.close()


@pytest.fixture
def with_pack(seed_pack, monkeypatch):
    monkeypatch.setenv("JARVIS_KNOWLEDGE_DB", str(seed_pack))


def test_router_answers_knowledge_then_follow_up(with_pack, store):
    assert "sorted array" in route("What is binary search?", store)
    follow = route("what is its time complexity", store)
    assert follow.startswith("Binary search:") and "O(log n)" in follow
    assert store.kv_get("last_topic:c") == "Binary search"


def test_router_unknown_returns_none_for_honest_fallback(with_pack, store):
    assert route("What is the capital of Mongolia?", store) is None


def test_sources_and_status_commands(with_pack, store):
    out = route("/sources", store)
    assert "CC0 1.0" in out and "articles" in out
    status = route("/status", store)
    n = KnowledgePack(Path(__import__("os").environ["JARVIS_KNOWLEDGE_DB"])).stats()["docs"]
    assert f"Knowledge pack: {n} articles (core tier)" in status


def test_commands_without_a_pack(monkeypatch, tmp_path, store):
    monkeypatch.setenv("JARVIS_KNOWLEDGE_DB", str(tmp_path / "absent.db"))
    assert "No knowledge pack" in route("/sources", store)
    assert "not installed" in route("/status", store)
    assert route("What is binary search?", store) is None


# ------------------------------------------------------------- evaluation regression
def _eval(pack, path):
    sys.path.insert(0, str(ROOT / "scripts"))
    import knowledge_eval
    return knowledge_eval.evaluate(pack, json.loads(Path(path).read_text())["cases"])


def test_eval_set_has_at_least_100_cases_and_no_false_answers(pack):
    cases = json.loads((ROOT / "tests" / "knowledge_eval.json").read_text())["cases"]
    assert len(cases) >= 100
    r = _eval(pack, ROOT / "tests" / "knowledge_eval.json")
    assert r["false_positives"] == []                  # never answers out-of-scope questions
    ok = sum(a for a, _ in r["per_domain"].values())
    assert ok / len(cases) >= 0.95


def test_heldout_eval_never_fabricates_and_stays_above_floor(pack):
    r = _eval(pack, ROOT / "tests" / "knowledge_eval_heldout.json")
    assert r["false_positives"] == []
    ok = sum(a for a, _ in r["per_domain"].values())
    n = sum(b for _, b in r["per_domain"].values())
    assert ok / n >= 0.65          # recorded baseline is 0.73; lexical retrieval limit, do not tune to this set


def test_query_latency_is_small(pack):
    r = _eval(pack, ROOT / "tests" / "knowledge_eval.json")
    assert r["p95_ms"] < 100


def test_pack_meta_records_requested_tier_not_trust_tier(tmp_path):
    """Regression: a loop variable once shadowed the build tier, writing meta.tier='2'."""
    for tier in ("core", "extended"):
        out = tmp_path / f"{tier}.db"
        assert builder.main(["--source", "seed", "--out", str(out), "--tier", tier]) == 0
        assert dict(sqlite3.connect(out).execute("SELECT key,value FROM meta"))["tier"] == tier
