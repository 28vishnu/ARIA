"""Deterministic claim-level verification of answers against retrieved evidence (no LLM).

For each factual sentence in an answer it finds the best-matching evidence passage and labels the claim
``supported`` / ``partial`` / ``unsupported``. Numbers and proper names in a claim must appear in the evidence,
otherwise the claim cannot be ``supported``. This is lexical support, not proof of truth: it detects statements
that nothing retrieved backs up, which is exactly what must be flagged.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

_STOP = frozenset(
    "a an the and or but of to in on at by for with from as is are was were be been being it its this that these "
    "those which who whom whose what when where why how not no do does did has have had will would can could "
    "should may might also than then there their them they he she we you i our your his her about into over "
    "such more most other some any each very just so if".split()
)
_WORD = re.compile(r"[A-Za-z0-9]+(?:[.,][0-9]+)*")
_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(\[])|\n+")
_SOURCES_TAIL = re.compile(r"\n+\s*(?:\*\*)?(?:Sources?|References?)\b.*$", re.I | re.S)
_NOTE_TAIL = re.compile(r"\n+\s*Note:.*$", re.S)


def _stem(w: str) -> str:
    for suf in ("ing", "edly", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            return w[: -len(suf)]
    return w


def content_terms(text: str) -> set[str]:
    return {_stem(w.lower()) for w in _WORD.findall(text) if w.lower() not in _STOP and len(w) > 1}


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "") for n in _NUM.findall(text)}


def _names(text: str) -> set[str]:
    """Capitalised words that are not sentence-initial (cheap proper-noun detector)."""
    out = set()
    for sent in _SENT.split(text):
        words = _WORD.findall(sent)
        for w in words[1:]:
            if w[0].isupper() and len(w) > 2:
                out.add(_stem(w.lower()))
    return out


def split_claims(answer: str) -> list[str]:
    body = _NOTE_TAIL.sub("", _SOURCES_TAIL.sub("", str(answer or "")))
    claims = []
    for raw in _SENT.split(body):
        s = re.sub(r"^[\s>*\-•\d.)]+", "", raw).strip()
        if len(s.split()) < 4 or s.endswith("?"):
            continue
        if re.match(r"(?i)^(i (?:don't|do not|cannot|can't|could not)|sorry|note:|let me|here (?:is|are)|sure)", s):
            continue
        claims.append(s)
    return claims


def _normalize_evidence(evidence: Iterable[Any]) -> list[dict[str, Any]]:
    out = []
    for i, e in enumerate(evidence or [], 1):
        if isinstance(e, str):
            e = {"text": e}
        if not isinstance(e, dict):
            continue
        text = " ".join(str(e.get(k) or "") for k in ("text", "snippet", "content", "description", "title")).strip()
        if not text:
            continue
        out.append({
            "id": str(e.get("id") or i),
            "label": str(e.get("kind") or e.get("evidence_label") or "retrieved"),
            "title": str(e.get("title") or ""),
            "url": str(e.get("url") or e.get("link") or ""),
            "text": text,
            "terms": content_terms(text),
            "numbers": _numbers(text),
            "names": _names(text) | content_terms(e.get("title") or ""),
        })
    return out


def verify_claims(answer: str, evidence: Iterable[Any], *, supported_at: float = 0.6, partial_at: float = 0.35) -> dict[str, Any]:
    ev = _normalize_evidence(evidence)
    claims = split_claims(answer)
    results: list[dict[str, Any]] = []
    for claim in claims:
        c_terms, c_nums, c_names = content_terms(claim), _numbers(claim), _names(claim)
        best, best_score, missing_num, missing_names = None, 0.0, set(), set()
        for e in ev:
            if not c_terms:
                break
            cover = len(c_terms & e["terms"]) / len(c_terms)
            if cover > best_score:
                best, best_score = e, cover
                missing_num = c_nums - e["numbers"]
                missing_names = c_names - (e["terms"] | e["names"])
        status = "unsupported"
        if best is not None and best_score >= supported_at and not missing_num and not missing_names:
            status = "supported"
        elif best is not None and best_score >= partial_at and not missing_num:
            status = "partial"
        results.append({
            "claim": claim,
            "status": status,
            "score": round(best_score, 3),
            "evidence_id": best["id"] if best and status != "unsupported" else None,
            "url": best["url"] if best and status != "unsupported" else "",
            "missing_numbers": sorted(missing_num) if best else sorted(c_nums),
        })
    n = len(results)
    supported = sum(r["status"] == "supported" for r in results)
    partial = sum(r["status"] == "partial" for r in results)
    unsupported = [r["claim"] for r in results if r["status"] == "unsupported"]
    ratio = round((supported + 0.5 * partial) / n, 3) if n else 0.0
    if not ev:
        label = "no_evidence"
    elif n == 0:
        label = "no_checkable_claims"
    elif ratio >= 0.8 and not unsupported:
        label = "source_backed"
    elif ratio >= 0.4:
        label = "partly_supported"
    else:
        label = "unsupported"
    return {
        "evidence_label": label,
        "claim_count": n,
        "supported": supported,
        "partial": partial,
        "unsupported_count": len(unsupported),
        "supported_ratio": ratio,
        "unsupported_claims": unsupported,
        "claims": results,
        "evidence_count": len(ev),
    }


def render_unsupported_note(report: dict[str, Any], limit: int = 3) -> str:
    """User-facing, truthful note appended only when something could not be matched to evidence."""
    bad = report.get("unsupported_claims") or []
    if not bad or report.get("evidence_label") == "no_evidence":
        return ""
    shown = "; ".join(c[:120] for c in bad[:limit])
    more = f" (+{len(bad) - limit} more)" if len(bad) > limit else ""
    return f"\n\nNote: I could not match these statements to the retrieved sources, so treat them as unverified: {shown}{more}."
