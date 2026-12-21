#!/usr/bin/env python
"""Build the read-only JARVIS knowledge pack (SQLite FTS5). Run on YOUR PC, not on Render.

Examples (PowerShell):
  python scripts/build_knowledge_pack.py --dry-run --source seed
  python scripts/build_knowledge_pack.py --source seed --out data/knowledge.db
  python scripts/build_knowledge_pack.py --source wikipedia-xml:C:\\dumps\\simplewiki-latest-pages-articles.xml.bz2 ^
         --titles brain/knowledge/core_topics.txt --lang simple --tier core
  python scripts/build_knowledge_pack.py --source jsonl:C:\\data\\openstax.jsonl --tier extended

Guarantees: resumable (checkpoint table), deduplicating (content hash), license-aware (documents
without a license are SKIPPED and counted), size-budgeted per tier, atomic output (rename at the end).
Never deletes existing data: the old pack is kept as <out>.bak when replaced.
See docs/JARVIS_KNOWLEDGE_BUILD.md for sources and licences.
"""
from __future__ import annotations

import argparse
import bz2
import hashlib
import json
import re
import sqlite3
import sys
import time
import urllib.error
import urllib.request
import urllib.robotparser
from pathlib import Path
from typing import Iterable, Iterator
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import knowledge_policy as policy  # noqa: E402
TIER_BUDGET_MB = {"core": 150, "extended": 400}
LARGE_DOWNLOAD_MB = 500
USER_AGENT = "JARVIS-knowledge-builder/1.0 (personal assistant; contact: set JARVIS_CONTACT)"
SCHEMA = """
CREATE TABLE meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE sources(id TEXT PRIMARY KEY, name TEXT, license TEXT, attribution TEXT, url TEXT,
                     trust_tier INTEGER, official INTEGER, terms_url TEXT, license_id TEXT);
CREATE TABLE docs(id INTEGER PRIMARY KEY, source_id TEXT, title TEXT, url TEXT, license TEXT, attribution TEXT,
                  domain TEXT, retrieved TEXT, hash TEXT UNIQUE, trust_tier INTEGER, simhash TEXT,
                  etag TEXT, last_modified TEXT, license_id TEXT);
CREATE TABLE chunks(id INTEGER PRIMARY KEY, doc_id INTEGER, ord INTEGER, title TEXT, text TEXT);
CREATE INDEX ix_chunks_doc ON chunks(doc_id, ord);
CREATE TABLE fetch_state(url TEXT PRIMARY KEY, etag TEXT, last_modified TEXT, content_hash TEXT, retrieved_at TEXT);
CREATE TABLE build_state(source TEXT, key TEXT, PRIMARY KEY(source, key));
CREATE VIRTUAL TABLE chunks_fts USING fts5(title, text, content='chunks', content_rowid='id',
                                           tokenize='porter unicode61 remove_diacritics 2');
"""


# ----------------------------------------------------------------------------- adapters
def adapter_seed(_arg: str, _opts) -> Iterator[dict]:
    seed_dir = Path(__import__("os").environ.get("JARVIS_SEED_DIR") or ROOT / "data" / "seed_knowledge")
    for path in sorted(seed_dir.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        src = data["source"]
        for d in data["docs"]:
            yield dict(source=src, key=f"{path.name}:{d['title']}", title=d["title"], url=d.get("url", ""),
                       domain=d.get("domain", ""), chunks=d["chunks"], retrieved=data.get("retrieved", ""))


def adapter_jsonl(arg: str, _opts) -> Iterator[dict]:
    """Generic adapter. One JSON object per line: title, text, url, license, source, attribution, domain."""
    for n, line in enumerate(Path(arg).open(encoding="utf-8")):
        if not line.strip():
            continue
        r = json.loads(line)
        src_id = r.get("source", Path(arg).stem)
        yield dict(source=dict(id=src_id, name=r.get("source_name", src_id), license=r.get("license", ""),
                               attribution=r.get("attribution", ""), url=r.get("source_url", "")),
                   key=f"{src_id}:{n}", title=r.get("title", ""), url=r.get("url", ""), domain=r.get("domain", ""),
                   chunks=chunk_text(r.get("text", "")), retrieved=r.get("retrieved", ""))


_TEMPLATE = re.compile(r"\{\{[^{}]*\}\}")
_TABLE = re.compile(r"\{\|.*?\|\}", re.S)
_REF = re.compile(r"<ref[^>]*?/>|<ref[^>]*?>.*?</ref>", re.S)
_TAG = re.compile(r"<[^>]+>")
_LINK = re.compile(r"\[\[(?:[^|\]]*\|)?([^\]]+)\]\]")
_EXTLINK = re.compile(r"\[https?://\S+(?:\s+([^\]]+))?\]")


def clean_wikitext(text: str) -> str:
    text = _REF.sub("", text)
    text = _TABLE.sub("", text)
    for _ in range(6):  # nested templates
        new = _TEMPLATE.sub("", text)
        if new == text:
            break
        text = new
    text = re.sub(r"\[\[(?:File|Image|Category):[^\]]*\]\]", "", text, flags=re.I)
    text = _LINK.sub(r"\1", text)
    text = _EXTLINK.sub(lambda m: m.group(1) or "", text)
    text = _TAG.sub("", text).replace("'''", "").replace("''", "")
    text = re.sub(r"^=+\s*(.*?)\s*=+\s*$", r"\1", text, flags=re.M)
    text = re.sub(r"^[*#:;]+\s*", "- ", text, flags=re.M)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def adapter_wikipedia_xml(arg: str, opts) -> Iterator[dict]:
    """Stream an official *-pages-articles.xml(.bz2) dump. License: CC BY-SA 4.0 (+GFDL on older text)."""
    import xml.etree.ElementTree as ET
    wanted = None
    if opts.titles:
        wanted = {l.strip().lower() for l in Path(opts.titles).read_text(encoding="utf-8").splitlines()
                  if l.strip() and not l.startswith("#")}
    lang = opts.lang
    host = "simple.wikipedia.org" if lang == "simple" else f"{lang}.wikipedia.org"
    src = dict(id=f"wikipedia_{lang}", name=f"Wikipedia ({lang})", license="CC BY-SA 4.0",
               attribution=f"Text from Wikipedia ({host}), available under CC BY-SA 4.0; "
                           "see each article's page history for authors.", url=f"https://{host}")
    opener = bz2.open if arg.endswith(".bz2") else open
    with opener(arg, "rb") as fh:
        title, ns, redirect, body = "", "0", False, ""
        for _ev, el in ET.iterparse(fh, events=("end",)):
            tag = el.tag.rsplit("}", 1)[-1]
            if tag == "title":
                title = el.text or ""
            elif tag == "ns":
                ns = el.text or "0"
            elif tag == "redirect":
                redirect = True
            elif tag == "text":
                body = el.text or ""
            elif tag == "page":
                if ns == "0" and not redirect and body and (wanted is None or title.lower() in wanted):
                    text = clean_wikitext(body)[:9000]
                    if len(text) > 200:
                        yield dict(source=src, key=f"{src['id']}:{title}", title=title,
                                   url=f"https://{host}/wiki/{title.replace(' ', '_')}", domain="",
                                   chunks=chunk_text(text), retrieved=time.strftime("%Y-%m-%d"))
                title, ns, redirect, body = "", "0", False, ""
                el.clear()


def simhash64(text: str) -> int:
    """64-bit SimHash over word 3-grams: near-duplicate texts differ in only a few bits."""
    words = re.findall(r"[a-z0-9]+", text.lower())[:300]
    grams = [" ".join(words[i:i + 3]) for i in range(max(1, len(words) - 2))]
    acc = [0] * 64
    for g in grams:
        h = int.from_bytes(hashlib.blake2b(g.encode(), digest_size=8).digest(), "big")
        for bit in range(64):
            acc[bit] += 1 if (h >> bit) & 1 else -1
    return sum(1 << bit for bit in range(64) if acc[bit] > 0)


class NearDupIndex:
    """LSH over 4 x 16-bit bands: candidates share a band; confirm with Hamming distance <= 3."""

    def __init__(self, max_distance: int = 3) -> None:
        self.bands: list[dict[int, list[int]]] = [{} for _ in range(4)]
        self.max_distance = max_distance

    def add_or_match(self, fp: int) -> bool:
        keys = [(fp >> (16 * i)) & 0xFFFF for i in range(4)]
        for i, k in enumerate(keys):
            for other in self.bands[i].get(k, ()):
                if bin(fp ^ other).count("1") <= self.max_distance:
                    return True
        for i, k in enumerate(keys):
            self.bands[i].setdefault(k, []).append(fp)
        return False


def _html_to_doc(html: str) -> tuple[str, str]:
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer", "aside", "form", "noscript"]):
        tag.decompose()
    title = (soup.find("h1") or soup.find("title"))
    title = title.get_text(" ", strip=True) if title else ""
    root = soup.find("main") or soup.find("article") or soup.body or soup
    text = "\n\n".join(p.get_text(" ", strip=True) for p in root.find_all(["p", "li", "pre"]) if p.get_text(strip=True))
    return title, text


def adapter_http(arg: str, opts) -> Iterator[dict]:
    """Official pages from a TSV list: ``source_id<TAB>url``. Polite and incremental:
    honours robots.txt, rate-limits, and uses conditional GET (ETag / Last-Modified) so that with --update
    only changed pages are downloaded; unchanged ones are carried over from the previous pack."""
    prev = _load_prev_state(getattr(opts, "base", None))
    ua = f"{USER_AGENT.split(' (')[0]} (+contact: {__import__('os').environ.get('JARVIS_CONTACT', 'set JARVIS_CONTACT')})"
    robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
    for line in Path(arg).read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        sid, _, url = line.partition("\t")
        sid, url = sid.strip(), url.strip()
        pol = policy.SOURCE_POLICY.get(sid)
        if pol is None or pol.decision != "INGEST_CANDIDATE":
            yield dict(skip="source_not_ingestable", key=f"{sid}:{url}")
            continue
        host = f"{urlparse(url).scheme}://{urlparse(url).netloc}"
        if host not in robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                req = urllib.request.Request(host + "/robots.txt", headers={"User-Agent": ua})
                with urllib.request.urlopen(req, timeout=20) as r:
                    rp.parse(r.read().decode("utf-8", "ignore").splitlines())
            except urllib.error.HTTPError as exc:
                rp.parse([] if exc.code in (404, 410) else ["User-agent: *", "Disallow: /"])
            except Exception:
                rp.parse(["User-agent: *", "Disallow: /"])   # cannot read robots.txt: be conservative
            robots[host] = rp
        if not robots[host].can_fetch(ua, url):
            yield dict(skip="robots_denied", key=f"{sid}:{url}")
            continue
        headers = {"User-Agent": ua}
        old = prev.get(url)
        if old and getattr(opts, "update", False):
            if old["etag"]:
                headers["If-None-Match"] = old["etag"]
            if old["last_modified"]:
                headers["If-Modified-Since"] = old["last_modified"]
        time.sleep(max(0.0, opts.rate_limit))
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30) as r:
                body = r.read().decode("utf-8", "ignore")
                etag, lm = r.headers.get("ETag", ""), r.headers.get("Last-Modified", "")
        except urllib.error.HTTPError as exc:
            if exc.code == 304 and old:
                yield dict(unchanged=True, key=f"{sid}:{url}", prev=old, url=url)
                continue
            yield dict(skip=f"http_{exc.code}", key=f"{sid}:{url}")
            continue
        except Exception:
            yield dict(skip="network_error", key=f"{sid}:{url}")
            continue
        title, text = _html_to_doc(body)
        src = dict(id=sid, name=sid, license=pol.license, attribution=f"Source: {url}. {pol.note}", url=host,
                   trust_tier=pol.trust_tier, official=int(pol.official), terms_url="")
        yield dict(source=src, key=f"{sid}:{url}", title=title, url=url, domain=pol.domains[0] if len(pol.domains) == 1 else "",
                   chunks=chunk_text(text), retrieved=time.strftime("%Y-%m-%d"), etag=etag, last_modified=lm,
                   content_hash=hashlib.sha256(body.encode()).hexdigest())


def _load_prev_state(base) -> dict:
    out: dict = {}
    if not base or not Path(base).is_file():
        return out
    con = sqlite3.connect(f"file:{Path(base).resolve().as_posix()}?mode=ro", uri=True)
    try:
        for url, etag, lm, d in con.execute("SELECT f.url, f.etag, f.last_modified, d.id FROM fetch_state f "
                                            "JOIN docs d ON d.url = f.url"):
            out[url] = dict(etag=etag or "", last_modified=lm or "", doc_id=d, base=str(base))
    except sqlite3.DatabaseError:
        pass
    finally:
        con.close()
    return out


def _carry_over(prev: dict) -> dict:
    """Rebuild a record for an unchanged page from the previous pack."""
    con = sqlite3.connect(f"file:{Path(prev['base']).resolve().as_posix()}?mode=ro", uri=True)
    try:
        d = con.execute("SELECT d.source_id, d.title, d.url, d.domain, d.retrieved, s.name, s.license, s.attribution, "
                        "s.url, s.trust_tier, s.official, s.terms_url FROM docs d JOIN sources s ON s.id=d.source_id "
                        "WHERE d.id=?", (prev["doc_id"],)).fetchone()
        chunks = [r[0] for r in con.execute("SELECT text FROM chunks WHERE doc_id=? ORDER BY ord", (prev["doc_id"],))]
    finally:
        con.close()
    src = dict(id=d[0], name=d[5], license=d[6], attribution=d[7], url=d[8], trust_tier=d[9], official=d[10], terms_url=d[11])
    return dict(source=src, key=f"{d[0]}:{d[2]}", title=d[1], url=d[2], domain=d[3], chunks=chunks, retrieved=d[4],
                etag=prev["etag"], last_modified=prev["last_modified"], content_hash="")


ADAPTERS = {"seed": adapter_seed, "jsonl": adapter_jsonl, "wikipedia-xml": adapter_wikipedia_xml, "http": adapter_http}
# Rough size hints shown by --dry-run when a file/URL size is unknown. Verify against the source before use.
SIZE_HINTS_MB = {"seed": 0.1, "wikipedia-xml": "simplewiki articles dump is roughly 300 MB compressed; "
                 "enwiki is about 20+ GB compressed (use --titles to select)", "jsonl": "size of your file"}


# ----------------------------------------------------------------------------- helpers
def chunk_text(text: str, target: int = 800) -> list[str]:
    paras = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    chunks, cur = [], ""
    for p in paras:
        if cur and len(cur) + len(p) > target:
            chunks.append(cur)
            cur = p
        else:
            cur = f"{cur}\n\n{p}".strip()
    if cur:
        chunks.append(cur)
    return chunks


def doc_hash(title: str, chunks: list[str]) -> str:
    norm = re.sub(r"\s+", " ", (title + " " + " ".join(chunks)).lower()).strip()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def download(url: str, dest: Path, sha256: str | None, yes_large: bool, rate_s: float) -> Path:
    """Resumable download (HTTP Range). Refuses > 500 MB without --yes-large. Verifies SHA256 if given."""
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as r:
        size = int(r.headers.get("Content-Length", 0))
    print(f"Remote size: {size / 1e6:.1f} MB")
    if size > LARGE_DOWNLOAD_MB * 1e6 and not yes_large:
        sys.exit(f"Refusing to download {size / 1e6:.0f} MB (> {LARGE_DOWNLOAD_MB} MB) without --yes-large.")
    have = dest.stat().st_size if dest.exists() else 0
    if have < size:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Range": f"bytes={have}-"})
        with urllib.request.urlopen(req, timeout=60) as r, dest.open("ab") as out:
            while chunk := r.read(1 << 20):
                out.write(chunk)
                time.sleep(rate_s)
    if sha256:
        h = hashlib.sha256()
        with dest.open("rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
        if h.hexdigest().lower() != sha256.lower():
            sys.exit("SHA256 mismatch: download is corrupt or the file changed.")
    return dest


def plan(specs: list[str], tier: str) -> None:
    print(f"DRY RUN: tier={tier} (budget {TIER_BUDGET_MB[tier]} MB of text)")
    for spec in specs:
        kind, _, arg = spec.partition(":")
        if kind not in ADAPTERS:
            print(f"  ! unknown source kind {kind!r}")
            continue
        size = f"{Path(arg).stat().st_size / 1e6:.1f} MB on disk" if arg and Path(arg).is_file() else SIZE_HINTS_MB.get(kind)
        print(f"  - {kind:14s} {arg or '(bundled)'}  size: {size}")
    print("Nothing was downloaded or written. Downloads over "
          f"{LARGE_DOWNLOAD_MB} MB require --yes-large and your explicit confirmation.")


# ----------------------------------------------------------------------------- build
def build(specs: list[str], out: Path, tier: str, opts) -> dict:
    out.parent.mkdir(parents=True, exist_ok=True)
    work = out.with_suffix(out.suffix + ".building")
    fresh = not work.exists() or not opts.resume
    if fresh and work.exists():
        work.unlink()
    db = sqlite3.connect(work)
    try:
        db.execute("PRAGMA journal_mode=OFF")
        db.execute("PRAGMA synchronous=OFF")
        if fresh:
            db.executescript(SCHEMA)
        budget = TIER_BUDGET_MB[tier] * 1_000_000
        used = db.execute("SELECT coalesce(sum(length(text)),0) FROM chunks").fetchone()[0]
        stats = dict(added=0, duplicate=0, near_duplicate=0, no_license=0, license_rejected=0, resumed_skip=0, empty=0,
                     over_budget=0, unchanged=0, robots_denied=0, skipped_other=0)
        neardup = NearDupIndex()
        for spec in specs:
            kind, _, arg = spec.partition(":")
            for rec in ADAPTERS[kind](arg, opts):
                if rec.get("skip"):
                    stats["robots_denied" if rec["skip"] == "robots_denied" else "skipped_other"] += 1
                    continue
                if rec.get("unchanged"):
                    stats["unchanged"] += 1
                    rec = _carry_over(rec["prev"])
                if db.execute("SELECT 1 FROM build_state WHERE source=? AND key=?", (kind, rec["key"])).fetchone():
                    stats["resumed_skip"] += 1
                    continue
                src, chunks = rec["source"], [c for c in rec["chunks"] if c.strip()]
                if not src.get("license", "").strip():
                    stats["no_license"] += 1          # license-aware: never ingest unlicensed text
                    continue
                ok, _why = policy.validate_license(src["license"])
                if not ok:
                    stats["license_rejected"] += 1    # NC/ND/unknown/not on the allowlist
                    continue
                if not chunks or not rec["title"].strip():
                    stats["empty"] += 1
                    continue
                size = sum(len(c) for c in chunks)
                if used + size > budget:
                    stats["over_budget"] += 1
                    continue
                h = doc_hash(rec["title"], chunks)
                if db.execute("SELECT 1 FROM docs WHERE hash=?", (h,)).fetchone():
                    stats["duplicate"] += 1
                    continue
                fp = simhash64(rec["title"] + " " + " ".join(chunks)[:800])
                if neardup.add_or_match(fp):
                    stats["near_duplicate"] += 1
                    continue
                lic_id = policy.normalize_license(src["license"])
                lic = src["license"].strip()            # human-readable text is what users see
                domain = policy.classify_domain(rec["title"], " ".join(chunks), rec.get("domain", ""))
                trust = int(src.get("trust_tier") or 2)
                db.execute("INSERT OR IGNORE INTO sources VALUES(?,?,?,?,?,?,?,?,?)",
                           (src["id"], src["name"], lic, src.get("attribution", ""), src.get("url", ""), trust,
                            int(src.get("official") or 0), src.get("terms_url", ""), lic_id))
                cur = db.execute("INSERT INTO docs(source_id,title,url,license,attribution,domain,retrieved,hash,"
                                 "trust_tier,simhash,etag,last_modified,license_id) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                 (src["id"], rec["title"], rec["url"], lic, src.get("attribution", ""), domain,
                                  rec["retrieved"], h, trust, format(fp, "016x"), rec.get("etag", ""),
                                  rec.get("last_modified", ""), lic_id))
                db.executemany("INSERT INTO chunks(doc_id,ord,title,text) VALUES(?,?,?,?)",
                               [(cur.lastrowid, i, rec["title"], c) for i, c in enumerate(chunks)])
                if rec.get("etag") or rec.get("last_modified") or rec.get("content_hash"):
                    db.execute("INSERT OR REPLACE INTO fetch_state VALUES(?,?,?,?,?)",
                               (rec["url"], rec.get("etag", ""), rec.get("last_modified", ""),
                                rec.get("content_hash", ""), rec["retrieved"]))
                db.execute("INSERT INTO build_state VALUES(?,?)", (kind, rec["key"]))
                used += size
                stats["added"] += 1
                if stats["added"] % 500 == 0:
                    db.commit()
                    print(f"  ... {stats['added']} docs, {used / 1e6:.1f} MB text", flush=True)
                    time.sleep(opts.rate_limit)
            db.commit()
        db.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('rebuild')")
        db.executemany("INSERT OR REPLACE INTO meta VALUES(?,?)", [
            ("schema_version", "2"), ("tier", tier), ("built_at", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())),
            ("text_bytes", str(used))])
        db.execute("DROP TABLE build_state")
        db.commit()
        db.execute("ANALYZE")
        db.execute("INSERT INTO chunks_fts(chunks_fts) VALUES('optimize')")
        db.commit()
        db.execute("VACUUM")
        db.close()
        if out.exists():
            bak = out.with_suffix(out.suffix + ".bak")
            out.replace(bak)                       # never delete existing data
            print(f"Existing pack kept as {bak}")
        work.replace(out)
        digest = hashlib.sha256(out.read_bytes()).hexdigest()
        Path(str(out) + ".sha256").write_text(f"{digest}  {out.name}\n")
        try:
            if str(ROOT) not in sys.path:
                sys.path.insert(0, str(ROOT))
            from brain.knowledge.pack_manifest import write_manifest
            write_manifest(out)
        except Exception as exc:                  # manifest is additive metadata; never fail a good build
            print(f"WARNING: could not write manifest: {exc}")
        stats.update(size_mb=round(out.stat().st_size / 1e6, 2), sha256=digest)
        return stats
    except BaseException:
        db.close()   # keep committed batches for --resume; release the lock
        raise


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", action="append", default=[], help="seed | jsonl:PATH | wikipedia-xml:PATH | http:URLS.tsv")
    ap.add_argument("--out", default=str(ROOT / "data" / "knowledge.db"))
    ap.add_argument("--tier", choices=TIER_BUDGET_MB, default="core")
    ap.add_argument("--titles", help="text file of article titles to keep (wikipedia-xml)")
    ap.add_argument("--lang", default="simple", help="wikipedia language code, 'simple' for Simple English")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--policy-report", action="store_true", help="print the licence decision for every registry source")
    ap.add_argument("--update", action="store_true", help="re-fetch only pages whose ETag/Last-Modified changed")
    ap.add_argument("--resume", action="store_true", help="continue an interrupted build")
    ap.add_argument("--rate-limit", type=float, default=0.0, help="seconds to sleep between batches")
    ap.add_argument("--download", help="URL of an official dump to fetch first (resumable)")
    ap.add_argument("--sha256", help="expected checksum of the downloaded file")
    ap.add_argument("--yes-large", action="store_true", help="confirm a download larger than 500 MB")
    opts = ap.parse_args(argv)
    if not opts.source and not opts.policy_report:
        ap.error("--source is required")
    if opts.policy_report:
        for r in policy.policy_report():
            print(f"{r['source']:16} {r['decision']:17} {r['license']:14} {r.get('size', '')[:38]:38} {r.get('note', '')[:70]}")
        print("\nDecisions are the developer's reading of each source's terms (verified=False): re-check the live "
              "terms before building. Not legal advice.")
        return 0
    if opts.dry_run:
        plan(opts.source, opts.tier)
        return 0
    opts.base = opts.out if (opts.update and Path(opts.out).is_file()) else None
    if opts.download:
        dest = Path(opts.download.rsplit("/", 1)[-1])
        download(opts.download, dest, opts.sha256, opts.yes_large, opts.rate_limit)
        print(f"Downloaded to {dest}")
    stats = build(opts.source, Path(opts.out), opts.tier, opts)
    print(json.dumps(stats, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
