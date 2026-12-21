"""Authoritative local knowledge engine: a read-only SQLite FTS5 (BM25) knowledge pack.

* The pack is built OFFLINE (scripts/build_knowledge_pack.py) and shipped read-only
  (baked into the Docker image). Nothing here writes to it.
* Chunk-level retrieval, BM25 ranking (title weighted), light synonym expansion,
  per-domain boosting, a deterministic confidence score, and a composer that returns
  definition / key points / example / sources.
* Below the confidence threshold it returns None: the caller must say "not in my knowledge
  base" rather than guess. Nothing is ever fabricated.
"""
from __future__ import annotations

import logging
import math
import re
import sqlite3
import threading
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger("aria")

PACK_SCHEMA_VERSION = 1
MIN_CONFIDENCE = 0.55
MIN_COVERAGE = 0.75
MAX_ANSWER_CHARS = 1100

_STOP = frozenset("""
a an the of in on at to for from by with and or but if then so as is are was were be been being am do does did
doing done what whats which who whom whose when where why how can could would should shall will may might must
tell me explain describe define definition meaning mean means about please give show know learn teach understand
i you he she it we they my your his her its our their this that these those there here some any me us
work works working used use using like want need get gets make makes much many very also just really
difference differences between versus vs compare compared comparison differ differs
""".split())
_COMPARE = re.compile(r"\b(difference|differences|differ|differs|versus|vs|compare|compared|comparison)\b", re.I)
# Ordinary English words: on their own (no title match) they are not evidence of a topic.
_COMMON = frozenset("""
near far small large big little long short high low good bad best new old first last next same other another
thing things way ways time times day days year years people person man woman world life part place case point
number value values word words name names line lines side top bottom left right open close start end stop go
come take put set see look find look keep let call try ask turn move play run read write help show hear feel
mean live hold bring happen begin seem talk leave fall cut pick pull push hit hot cold fast slow easy hard
true false real full whole free late early young special clear simple common general main major
""".split())
_PHRASES = {"quick sort": "quicksort", "merge-sort": "merge sort", "big-o": "big o", "oop s": "oops",
            "data structures": "data structure", "hash map": "hash table", "hashmap": "hash table"}
# Generic subject words that qualify a question ("graph in computer science") but are rarely the topic.
_QUALIFIERS = frozenset("computer science programming calculus math maths mathematics physics biology chemistry "
                        "coding code language concept".split())
_FOLLOWUP = re.compile(r"\b(its|it|that|this|those|them|more|another|example|examples|why|instead|else)\b", re.I)
_ABBREV = {
    "bfs": "breadth first search", "dfs": "depth first search", "oop": "object oriented programming",
    "oops": "object oriented programming", "bst": "binary search tree", "dp": "dynamic programming",
    "os": "operating system", "db": "database", "dbms": "database", "ml": "machine learning",
    "dna": "deoxyribonucleic acid", "gcd": "greatest common divisor", "http": "hypertext transfer protocol",
    "dns": "domain name system", "tcp": "transmission control protocol", "ip": "internet protocol",
    "api": "application programming interface", "sql": "structured query language",
}
_ALIASES = {"recursive": "recursion", "sorting": "sort", "sorted": "sort", "searching": "search",
            "graphs": "graph", "trees": "tree", "stacks": "stack", "queues": "queue", "arrays": "array"}
_DOMAIN_HINTS = {
    "computer_science": ("algorithm", "sort", "search", "tree", "graph", "stack", "queue", "complexity", "hash",
                         "database", "sql", "network", "protocol", "thread", "process", "recursion", "python", "code",
                         "coding", "program", "function", "variable", "class", "loop", "git", "api", "compiler"),
    "mathematics_statistics": ("matrix", "derivative", "integral", "probability", "theorem", "prime", "equation",
                               "logarithm", "deviation", "mean", "median", "determinant", "eigenvalue"),
    "physics": ("force", "energy", "gravity", "momentum", "voltage", "current", "wave", "light", "newton"),
    "chemistry": ("atom", "molecule", "element", "acid", "bond", "reaction", "compound", "periodic"),
    "biology": ("cell", "dna", "gene", "photosynthesis", "evolution", "mitosis", "organism", "enzyme"),
    "astronomy_space": ("planet", "star", "galaxy", "orbit", "moon", "universe", "telescope", "solar"),
    "cybersecurity": ("encryption", "phishing", "malware", "firewall", "hash", "password", "injection", "authentication"),
    "artificial_intelligence": ("learning", "neural", "training", "model", "overfitting", "gradient"),
    "economics_finance": ("inflation", "gdp", "demand", "supply", "interest", "market", "opportunity"),
    "history_civilization": ("revolution", "empire", "war", "ancient", "century", "independence", "renaissance"),
    "geography_earth": ("continent", "equator", "latitude", "tectonic", "ocean", "mountain"),
}
_SUFFIXES = ("ing", "ed", "es", "s", "ly")


def _stem(w: str) -> str:
    for suf in _SUFFIXES:
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def tokens(text: str) -> list[str]:
    text = re.sub(r"[’']s\b", "", text.lower())
    return re.findall(r"[a-z0-9+#]+", text)


def content_terms(query: str) -> list[str]:
    out, seen = [], set()
    for t in tokens(query):
        if t in _STOP or len(t) < 2 or t in seen:
            continue
        seen.add(t)
        out.append(t)
    return out


@dataclass
class Hit:
    chunk_id: int
    doc_id: int
    title: str
    text: str
    domain: str
    bm25: float
    confidence: float = 0.0
    raw: float = 0.0
    title_hit: bool = False
    n_terms: int = 0
    coverage: float = 0.0


@dataclass
class Answer:
    text: str
    confidence: float
    topic: str
    sources: list[tuple[str, str, str]] = field(default_factory=list)  # (title, license, url)
    domain: str = ""


def _core_terms(query: str) -> list[str]:
    return KnowledgePack._prepare(query, None)[0]


class KnowledgePack:
    """Thread-safe, read-only handle on one knowledge pack file."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self.error = ""
        if not Path(self.path).is_file():
            self.error = "pack file not found"
            return
        try:
            conn = sqlite3.connect(f"file:{Path(self.path).resolve().as_posix()}?mode=ro", uri=True,
                                   check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA query_only=1")
            conn.execute("PRAGMA cache_size=-4000")        # ~4 MB page cache
            conn.execute("PRAGMA mmap_size=67108864")      # at most 64 MB mapped
            conn.execute("SELECT count(*) FROM chunks_fts LIMIT 1").fetchone()
            self._conn = conn
        except Exception as exc:  # a corrupt/old pack must never crash startup
            logger.exception("[KnowledgePack] cannot open %s", self.path)
            self.error = f"cannot open pack: {exc.__class__.__name__}"

    @property
    def available(self) -> bool:
        return self._conn is not None

    def _q(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._conn.execute(sql, params).fetchall()  # type: ignore[union-attr]

    def stats(self) -> dict:
        if not self.available:
            return {"available": False, "error": self.error}
        meta = {r["key"]: r["value"] for r in self._q("SELECT key,value FROM meta")}
        return {"available": True, "docs": self._q("SELECT count(*) c FROM docs")[0]["c"],
                "chunks": self._q("SELECT count(*) c FROM chunks")[0]["c"], **meta}

    def domain_counts(self) -> dict[str, int]:
        if not self.available:
            return {}
        rows = self._q("SELECT coalesce(nullif(domain, ''), 'general') AS domain, count(*) AS docs FROM docs GROUP BY 1")
        return {str(r["domain"]): int(r["docs"]) for r in rows}

    def sources_summary(self) -> list[dict]:
        if not self.available:
            return []
        return [dict(r) for r in self._q(
            "SELECT s.name, s.license, s.attribution, s.url, count(d.id) docs FROM sources s "
            "LEFT JOIN docs d ON d.source_id=s.id GROUP BY s.id ORDER BY docs DESC")]

    # ------------------------------------------------------------------ search
    def _df(self, term: str) -> int:
        try:
            return self._q("SELECT count(*) c FROM chunks_fts WHERE chunks_fts MATCH ?", (f'"{term}"',))[0]["c"]
        except sqlite3.OperationalError:
            return 0

    def _idf(self, term: str) -> float:
        n = self._n_chunks()
        return math.log(1 + n / (1 + self._df(term)))

    def _n_chunks(self) -> int:
        if not hasattr(self, "_nchunks"):
            self._nchunks = self._q("SELECT count(*) c FROM chunks")[0]["c"]
        return self._nchunks

    @staticmethod
    def _prepare(query: str, context_terms: list[str] | None) -> tuple[list[str], list[str]]:
        """Return (required terms, optional FTS phrases)."""
        q = query.lower()
        for a, b in _PHRASES.items():
            q = q.replace(a, b)
        raw = [_ALIASES.get(t, t) for t in content_terms(q)]
        raw = list(dict.fromkeys(raw))
        if len(raw) > 1 and any(t not in _QUALIFIERS for t in raw):
            raw = [t for t in raw if t not in _QUALIFIERS]
        if context_terms and len(raw) <= 3 and _FOLLOWUP.search(query):
            raw = list(dict.fromkeys(raw + context_terms))
        plain = [t for t in raw if t not in _ABBREV]
        abbrev = [t for t in raw if t in _ABBREV]
        core = plain if plain else abbrev          # abbreviations are qualifiers unless they ARE the topic
        phrases = [_ABBREV[t] for t in abbrev]
        return core, phrases

    @staticmethod
    def _forms(term: str) -> list[set[str]]:
        forms = [{_stem(term)}]
        if term in _ABBREV:
            forms.append({_stem(w) for w in content_terms(_ABBREV[term])})
        return forms

    def search(self, query: str, k: int = 8, context_terms: list[str] | None = None) -> tuple[list[Hit], list[str]]:
        if not self.available:
            return [], []
        core, phrases = self._prepare(query, context_terms)
        if not core:
            return [], []
        match_terms = [f'"{t}"' for t in core]
        if len(core) > 1:
            match_terms.append('"' + " ".join(core) + '"')
        match_terms += [f'"{p}"' for p in phrases]
        try:
            rows = self._q(
                "SELECT c.id, c.doc_id, c.title, c.text, d.domain, bm25(chunks_fts, 8.0, 1.0) AS score "
                "FROM chunks_fts JOIN chunks c ON c.id = chunks_fts.rowid JOIN docs d ON d.id = c.doc_id "
                "WHERE chunks_fts MATCH ? ORDER BY score LIMIT ?", (" OR ".join(match_terms), k * 4))
        except sqlite3.OperationalError:
            logger.exception("[KnowledgePack] bad FTS query for %r", query)
            return [], core
        hits = [Hit(r["id"], r["doc_id"], r["title"], r["text"], r["domain"] or "", r["score"]) for r in rows]
        self._rescore(hits, core)
        hits.sort(key=lambda h: (-h.raw, h.bm25))
        return hits[:k], core

    def _rescore(self, hits: list[Hit], core: list[str]) -> None:
        weights = {t: self._idf(_stem(t)) or 1e-6 for t in core}
        total = sum(weights.values()) or 1.0
        domains = [d for d, kws in _DOMAIN_HINTS.items() if any(t in kws for t in core)]
        for h in hits:
            title_toks = {_stem(t) for t in tokens(h.title)}
            body_toks = {_stem(t) for t in tokens(h.text)} | title_toks
            matched = [t for t in core if any(f <= body_toks for f in self._forms(t))]
            t_matched = [t for t in core if any(f <= title_toks for f in self._forms(t))]
            h.coverage = len(matched) / len(core)
            h.title_hit = bool(t_matched)
            h.n_terms = len(core)
            title_cov = sum(weights[t] for t in t_matched) / total
            title_list = [_stem(t) for t in tokens(h.title)]
            core_forms = {next(iter(f)) if len(f) == 1 else "|".join(sorted(f)) for t in core for f in self._forms(t)}
            exact = sorted(title_list) == sorted(_stem(t) for t in core) or \
                (len(core) == 1 and core[0] in _ABBREV and
                 sorted(title_list) == sorted(_stem(w) for w in content_terms(_ABBREV[core[0]])))
            extra = max(0, len(title_list) - len(t_matched)) if t_matched else 0
            raw = 0.6 * h.coverage + 0.4 * title_cov + (0.25 if exact else 0) - 0.04 * extra
            if h.domain in domains:
                raw += 0.05
            h.raw = raw
            h.confidence = max(0.0, min(1.0, raw))

    # ------------------------------------------------------------------ answer
    def answer(self, query: str, context_topic: str | None = None, level: str = "intermediate") -> Answer | None:
        ctx = content_terms(context_topic) if context_topic else None
        if _COMPARE.search(query):
            comp = self._compare(query)
            if comp:
                return comp
        hits, _core = self.search(query, context_terms=ctx)
        if not hits:
            return None
        best = hits[0]
        if best.confidence < MIN_CONFIDENCE or best.coverage < MIN_COVERAGE:
            return None
        if not best.title_hit and best.n_terms < 3 and any(t in _COMMON for t in _core_terms(query)):
            return None   # loose ordinary words matching only body text are not evidence of a topic
        wants_example = bool(re.search(r"\bexamples?\b", query, re.I))
        title_stems = {_stem(t) for t in tokens(best.title)}
        focus = [t for t in dict.fromkeys(content_terms(query + " " + (context_topic or "")) if False else
                 [_ALIASES.get(t, t) for t in content_terms(query)])
                 if _stem(t) not in title_stems and t not in _ABBREV and t not in (ctx or [])
                 and not _FOLLOWUP.fullmatch(t)]
        return self._compose(best, wants_example, focus, level)

    def _compare(self, query: str) -> Answer | None:
        """'difference between A and B': answer from two distinct documents, one per topic."""
        core, _ = self._prepare(query, None)
        if len(core) < 2:
            return None
        chosen: list[Hit] = []
        for term in core[:4]:
            hits, _ = self.search(term, k=3)
            for h in hits:
                if h.confidence >= MIN_CONFIDENCE and h.coverage >= MIN_COVERAGE and \
                        all(h.doc_id != c.doc_id for c in chosen):
                    chosen.append(h)
                    break
        if len(chosen) < 2:
            return None
        parts, sources = [], []
        for h in chosen[:2]:
            a = self._compose(h, False)
            first = a.text.split("\n\n")[0]
            parts.append(f"{a.topic}: {first}")
            sources += a.sources
        text = "\n\n".join(parts) + "\n\nSources: " + "; ".join(f"{t} ({lic})" for t, lic, _u in sources)
        return Answer(text=text[:MAX_ANSWER_CHARS], confidence=min(h.confidence for h in chosen[:2]),
                      topic=" vs ".join(h.title for h in chosen[:2]), sources=sources)

    def doc_parts(self, doc_id: int) -> dict:
        """Parsed article: title, definition, key points, example, domain, provenance."""
        doc = self._q("SELECT d.title, d.url, d.license, d.domain, s.name source FROM docs d JOIN sources s "
                      "ON s.id=d.source_id WHERE d.id=?", (doc_id,))[0]
        chunks = [r["text"] for r in self._q("SELECT text FROM chunks WHERE doc_id=? ORDER BY ord LIMIT 8", (doc_id,))]
        example = next((c.split(":", 1)[1].strip() for c in chunks if c.lower().startswith("example:")), "")
        body = [c for c in chunks if not c.lower().startswith("example:")]
        points = [ln[2:].strip() for c in body for ln in c.splitlines() if ln.startswith("- ")]
        sentences = [x.strip() for c in body if not c.startswith("- ") for x in re.split(r"(?<=[.!?])\s+", c) if x.strip()]
        return dict(title=doc["title"], url=doc["url"], license=doc["license"], source=doc["source"],
                    domain=doc["domain"] or "", definition=" ".join(sentences[:2]),
                    points=points or sentences[2:5], example=example)

    def structured(self, query: str, context_topic: str | None = None) -> dict | None:
        """Best matching article as structured parts (same confidence thresholds as answer())."""
        hits, _ = self.search(query, context_terms=content_terms(context_topic) if context_topic else None)
        if not hits or hits[0].confidence < MIN_CONFIDENCE or hits[0].coverage < MIN_COVERAGE:
            return None
        if not hits[0].title_hit and hits[0].n_terms < 3 and any(t in _COMMON for t in _core_terms(query)):
            return None
        return dict(self.doc_parts(hits[0].doc_id), confidence=hits[0].confidence)

    def _compose(self, best: Hit, wants_example: bool, focus: list[str] | None = None,
                 level: str = "intermediate") -> Answer:
        doc = self._q("SELECT d.title, d.url, d.license, d.domain, s.name source FROM docs d JOIN sources s ON s.id=d.source_id "
                      "WHERE d.id=?", (best.doc_id,))[0]
        chunks = [r["text"] for r in self._q("SELECT text FROM chunks WHERE doc_id=? ORDER BY ord LIMIT 8",
                                             (best.doc_id,))]
        example = next((c.split(":", 1)[1].strip() for c in chunks if c.lower().startswith("example:")), "")
        body = [c for c in chunks if not c.lower().startswith("example:")]
        points: list[str] = []
        for c in body:
            for line in c.splitlines():
                if line.startswith("- "):
                    points.append(line[2:].strip())
        prose = [c for c in body if not c.startswith("- ")]
        sentences = [s.strip() for c in prose for s in re.split(r"(?<=[.!?])\s+", c) if s.strip()]
        definition = " ".join(sentences[:2])[:360]
        if not points:
            points = sentences[2:5]
        parts = []
        focus_stems = {_stem(t) for t in (focus or [])}
        matching = [p for p in points if focus_stems and focus_stems & {_stem(t) for t in tokens(p)}]
        if matching and not (wants_example and example):
            others = [p for p in points if p not in matching]
            parts.append(f"{doc['title']}: " + " ".join(matching[:2]))
            parts.append("In short: " + sentences[0][:240] if sentences else "")
            if others:
                parts.append("Also:\n" + "\n".join(f"• {p}" for p in others[:2]))
        elif wants_example and example:
            parts.append(f"{doc['title']}: {definition}\n\nExample: {example}")
        else:
            if level == "beginner":          # short, plain: one idea and an example
                parts.append(sentences[0][:240] if sentences else definition)
                if example:
                    parts.append(f"Example: {example}")
                elif points:
                    parts.append(f"Key idea: {points[0]}")
                parts.append("(Send /level intermediate or /level advanced for more detail.)")
            else:
                parts.append(definition)
                if points:
                    shown = points[:8] if level == "advanced" else points[:4]
                    parts.append("Key points:\n" + "\n".join(f"• {p}" for p in shown))
                if example:
                    parts.append(f"Example: {example}")
        text = "\n\n".join(x for x in parts if x)[:MAX_ANSWER_CHARS]
        level = "high" if best.confidence >= 0.9 else "good" if best.confidence >= 0.7 else "moderate"
        text += f"\n\nConfidence: {level}"
        text += f"\nSource: {doc['title']} ({doc['source']}, {doc['license']})"
        if doc["url"]:
            text += f" {doc['url']}"
        return Answer(text=text, confidence=best.confidence, topic=doc["title"],
                      sources=[(doc["title"], doc["license"], doc["url"])], domain=doc["domain"] or "")


_CACHE: dict[str, KnowledgePack] = {}


def get_pack(path: str) -> KnowledgePack:
    """Process-wide cached pack handle (one connection, tiny page cache)."""
    pack = _CACHE.get(path)
    if pack is None or (not pack.available and Path(path).is_file()):
        pack = _CACHE[path] = KnowledgePack(path)
    return pack
