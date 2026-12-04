import json
import sqlite3
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_knowledge_pack as builder  # noqa: E402
import knowledge_policy as pol  # noqa: E402


# ------------------------------------------------------------------ licence policy
@pytest.mark.parametrize("text,ok", [
    ("CC BY-SA 4.0", True), ("CC BY 4.0", True), ("CC0 1.0", True), ("Public Domain", True), ("PSF-2.0", True),
    ("MIT", True), ("CC BY-SA 3.0 IGO", True),
    ("CC BY-NC-SA 3.0 IGO", False), ("CC BY-NC 4.0", False), ("CC BY-ND 4.0", False), ("unknown", False),
    ("All rights reserved", False), ("", False), ("   ", False), ("varies by publication", False),
    ("Some custom EULA", False),
])
def test_license_allowlist(text, ok):
    assert pol.validate_license(text)[0] is ok


def test_license_normalisation():
    assert pol.normalize_license("CC BY-SA 4.0") == "CC-BY-SA-4.0"
    assert pol.normalize_license("cc by 4.0") == "CC-BY-4.0"
    assert pol.normalize_license("CC0") == "CC0-1.0"


def test_every_registry_source_has_a_decision_and_unsafe_ones_are_blocked():
    rows = {r["source"]: r for r in pol.policy_report()}
    assert set(rows) == set(pol.registry_ids()) and len(rows) == 21
    assert all(r["decision"] != "UNREVIEWED" for r in rows.values())
    assert rows["who"]["decision"] == "DENIED" and rows["rss_feeds"]["decision"] == "DENIED"
    assert rows["arxiv"]["decision"] == "METADATA_ONLY" and rows["pubmed"]["decision"] == "METADATA_ONLY"
    assert all(not r["verified"] for r in rows.values()), "decisions must stay 'verify before building'"
    for r in rows.values():                        # every ingestable source has an allowlisted licence
        if r["decision"] == "INGEST_CANDIDATE":
            assert pol.validate_license(r["license"])[0], r["source"]


def test_domain_classification_uses_taxonomy_ids():
    tax = {d["id"] for d in json.loads((ROOT / "brain/knowledge/knowledge_taxonomy.json").read_text())["domains"]}
    assert pol.classify_domain("Photosynthesis", "plants cell organism") == "biology"
    assert pol.classify_domain("X", "", "programming") == "computer_science"
    assert pol.classify_domain("Zzz", "nothing relevant") == "general"
    assert set(pol.DOMAIN_KEYWORDS) <= tax


# ------------------------------------------------------------------ builder enforcement
def write_jsonl(path, rows):
    path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")


def build(tmp_path, rows, **kw):
    src = tmp_path / "in.jsonl"
    write_jsonl(src, rows)
    out = tmp_path / "out.db"
    opts = ["--source", f"jsonl:{src}", "--out", str(out)] + kw.get("args", [])
    assert builder.main(opts) == 0
    return out


def row(title, text, lic="CC BY-SA 4.0", **extra):
    return dict(title=title, text=text, license=lic, source="src1", source_name="Source One",
                attribution="by authors", url=f"https://example.org/{title}", **extra)


def test_builder_rejects_unlicensed_nc_and_unknown(tmp_path, capsys):
    out = build(tmp_path, [
        row("Good", "A good open article about prime numbers and theorems."),
        row("NoLic", "text " * 20, lic=""), row("NC", "other text " * 20, lic="CC BY-NC 4.0"),
        row("Unk", "third text " * 20, lic="unknown"),
    ])
    con = sqlite3.connect(out)
    assert [r[0] for r in con.execute("SELECT title FROM docs")] == ["Good"]
    stats = json.loads(capsys.readouterr().out.split("Existing pack")[0].strip().rsplit("{", 1)[-1].join(["{", ""]))
    assert stats["no_license"] == 1 and stats["license_rejected"] == 2 and stats["added"] == 1


def test_provenance_columns_are_recorded(tmp_path):
    out = build(tmp_path, [row("Prime number", "A prime number has exactly two divisors. " * 5, domain="mathematics")])
    con = sqlite3.connect(out)
    d = con.execute("SELECT source_id,url,license,license_id,attribution,domain,retrieved,hash,trust_tier,simhash "
                    "FROM docs").fetchone()
    assert d[0] == "src1" and d[1].startswith("https://example.org") and d[2] == "CC BY-SA 4.0"
    assert d[3] == "CC-BY-SA-4.0" and d[4] == "by authors" and d[5] == "mathematics_statistics"
    assert len(d[7]) == 64 and d[8] == 2 and len(d[9]) == 16
    s = con.execute("SELECT trust_tier, license_id FROM sources").fetchone()
    assert s == (2, "CC-BY-SA-4.0")
    assert {"fetch_state", "meta"} <= {r[0] for r in con.execute("SELECT name FROM sqlite_master")}
    assert dict(con.execute("SELECT key,value FROM meta"))["schema_version"] == "2"


def test_exact_and_near_duplicates_are_dropped(tmp_path, capsys):
    base = ("Binary search finds an item in a sorted list by halving the range each step. "
            "It compares the middle element and discards half. ") * 4
    out = build(tmp_path, [
        row("Binary search", base),
        row("Binary search", base),                                    # exact duplicate
        row("Binary search (copy)", base.replace("halving", "halving ") + " Also."),   # near duplicate
        row("Totally different", "Photosynthesis converts light energy into chemical energy in plants. " * 5),
    ])
    titles = sorted(r[0] for r in sqlite3.connect(out).execute("SELECT title FROM docs"))
    assert titles == ["Binary search", "Totally different"]


def test_simhash_separates_distinct_texts_and_matches_near_copies():
    a = "the quick brown fox jumps over the lazy dog near the river bank " * 6
    b = a + " extra"
    c = "completely unrelated sentence about quantum chromodynamics and gluons " * 6
    ham = lambda x, y: bin(x ^ y).count("1")
    assert ham(builder.simhash64(a), builder.simhash64(b)) <= 3
    assert ham(builder.simhash64(a), builder.simhash64(c)) > 10


def test_seed_pack_has_no_false_near_duplicates(tmp_path, capsys):
    out = tmp_path / "seed.db"
    assert builder.main(["--source", "seed", "--out", str(out)]) == 0
    assert sqlite3.connect(out).execute("SELECT count(*) FROM docs").fetchone()[0] >= 62


# ------------------------------------------------------------------ HTTP adapter (real local server)
class Site:
    def __init__(self):
        self.version = "v1"
        self.log: list[tuple[str, str]] = []   # (path, "200"/"304")
        site = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                if self.path == "/robots.txt":
                    return self._send(200, "User-agent: *\nDisallow: /private/\n", "text/plain")
                if self.path == "/docs/a":
                    etag = f'"{site.version}"'
                    if self.headers.get("If-None-Match") == etag:
                        site.log.append((self.path, "304"))
                        self.send_response(304)
                        self.end_headers()
                        return
                    site.log.append((self.path, "200"))
                    body = (f"<html><head><title>T</title></head><body><nav>menu</nav><main><h1>Python lists</h1>"
                            f"<p>Lists are mutable sequences. Revision {site.version}.</p>"
                            f"<p>They support append and sort operations.</p></main></body></html>")
                    return self._send(200, body, "text/html", {"ETag": etag})
                site.log.append((self.path, "200"))
                self._send(200, "<html><body><h1>secret</h1><p>x</p></body></html>", "text/html")

            def _send(self, code, body, ctype, extra=None):
                data = body.encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

        self.server = HTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()


@pytest.fixture
def site():
    s = Site()
    yield s
    s.stop()


def http_build(tmp_path, site, update=False, extra_lines=()):
    urls = tmp_path / "urls.tsv"
    urls.write_text("\n".join([f"python_docs\t{site.url}/docs/a", f"python_docs\t{site.url}/private/x",
                               *extra_lines]), encoding="utf-8")
    out = tmp_path / "http.db"
    args = ["--source", f"http:{urls}", "--out", str(out), "--rate-limit", "0"]
    assert builder.main(args + (["--update"] if update else [])) == 0
    return out


def test_http_adapter_honours_robots_and_records_provenance(tmp_path, site, capsys):
    out = http_build(tmp_path, site)
    con = sqlite3.connect(out)
    docs = con.execute("SELECT title,url,license,license_id,trust_tier,etag,domain FROM docs").fetchall()
    assert len(docs) == 1 and docs[0][0] == "Python lists" and docs[0][2] == "PSF-2.0" and docs[0][4] == 1
    assert docs[0][5] == '"v1"' and docs[0][6] == "computer_science"
    assert "/private/x" not in [p for p, _ in site.log], "robots.txt disallowed path must never be requested"
    assert con.execute("SELECT etag FROM fetch_state").fetchone()[0] == '"v1"'
    text = con.execute("SELECT group_concat(text) FROM chunks").fetchone()[0]
    assert "menu" not in text and "Lists are mutable" in text           # navigation stripped


def test_update_only_refetches_changed_pages(tmp_path, site):
    http_build(tmp_path, site)
    assert site.log == [("/docs/a", "200")]
    http_build(tmp_path, site, update=True)                              # unchanged -> 304, no body download
    assert site.log[-1] == ("/docs/a", "304") and len(site.log) == 2
    con = sqlite3.connect(tmp_path / "http.db")
    assert con.execute("SELECT count(*) FROM docs").fetchone()[0] == 1   # carried over, pack still complete
    assert "Revision v1" in con.execute("SELECT group_concat(text) FROM chunks").fetchone()[0]
    site.version = "v2"                                                  # page changes upstream
    http_build(tmp_path, site, update=True)
    assert site.log[-1] == ("/docs/a", "200")
    con = sqlite3.connect(tmp_path / "http.db")
    assert "Revision v2" in con.execute("SELECT group_concat(text) FROM chunks").fetchone()[0]
    assert con.execute("SELECT etag FROM docs").fetchone()[0] == '"v2"'


def test_http_adapter_skips_sources_that_are_not_ingestable(tmp_path, site):
    out = http_build(tmp_path, site, extra_lines=[f"who\t{site.url}/docs/a", f"rss_feeds\t{site.url}/docs/a",
                                                  f"unknown_src\t{site.url}/docs/a"])
    assert sqlite3.connect(out).execute("SELECT count(*) FROM docs").fetchone()[0] == 1
    assert [p for p, _ in site.log].count("/docs/a") == 1                # denied/unknown sources never fetched


def test_unreadable_robots_is_conservative(tmp_path):
    urls = tmp_path / "u.tsv"
    urls.write_text("python_docs\thttp://127.0.0.1:9/x", encoding="utf-8")   # nothing listens on port 9
    out = tmp_path / "o.db"
    assert builder.main(["--source", f"http:{urls}", "--out", str(out), "--rate-limit", "0"]) == 0
    assert sqlite3.connect(out).execute("SELECT count(*) FROM docs").fetchone()[0] == 0


def test_policy_report_cli(capsys):
    assert builder.main(["--policy-report"]) == 0
    out = capsys.readouterr().out
    assert "who" in out and "DENIED" in out and "not legal advice" in out.lower()
