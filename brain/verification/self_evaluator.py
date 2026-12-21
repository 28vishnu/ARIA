"""Self-evaluation & evidence-grounded verification (Phase 4 + Phase 5)."""
from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

EVIDENCE_LABELS = (
    "knowledge_pack",
    "web_source",
    "memory",
    "model_only",
    "uncertain",
)


@dataclass
class VerificationResult:
    consistent: bool
    confidence: str  # high | medium | low
    uncertainty_flags: list[str] = field(default_factory=list)
    notes: str = ""
    evidence_label: str = "uncertain"
    citations: list[str] = field(default_factory=list)
    unsupported_claims: list[str] = field(default_factory=list)


async def verify_answer(
    question: str,
    answer: str,
    *,
    router_v2: Any = None,
    task_class: str = "reasoning",
) -> VerificationResult:
    """Check answer consistency and flag uncertainty using cheap-class LLM or deterministic heuristics."""
    text = str(answer or "").strip()
    if not text:
        return VerificationResult(
            consistent=False,
            confidence="low",
            uncertainty_flags=["empty_answer"],
            notes="Answer is empty.",
            evidence_label="uncertain",
        )

    flags: list[str] = []
    lower = text.lower()
    if any(p in lower for p in ("i'm not sure", "uncertain", "cannot verify", "might be", "unknown")):
        flags.append("hedged_or_uncertain_language")

    if router_v2 is not None and task_class in {"reasoning", "code", "research"}:
        res = await router_v2.complete(
            [
                {
                    "role": "system",
                    "content": "Check if the answer is internally consistent for the question. Reply PASS or FLAG:<reason>.",
                },
                {"role": "user", "content": f"Q: {question[:600]}\nA: {text[:1200]}"},
            ],
            task_class="cheap",
            max_tokens=80,
            temperature=0.0,
        )
        if getattr(res, "ok", False) and res.content:
            verdict = res.content.strip()
            if verdict.upper().startswith("FLAG"):
                flags.append("verifier_flagged_inconsistency")
                return VerificationResult(
                    consistent=False,
                    confidence="low",
                    uncertainty_flags=flags,
                    notes=verdict,
                    evidence_label="model_only",
                )

    confidence = "medium" if flags else "high"
    return VerificationResult(
        consistent=True,
        confidence=confidence,
        uncertainty_flags=flags,
        notes="ok",
        evidence_label="model_only",
    )


def _content_tokens(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]{4,}", str(text or "").lower())}


def verify_grounded_answer(
    question: str,
    answer: str,
    *,
    evidence_items: list[dict[str, Any]] | None = None,
    evidence_label: str = "knowledge_pack",
) -> VerificationResult:
    """Verify an answer against retrieved evidence items; flag unsupported claims or empty evidence."""
    items = [e for e in (evidence_items or []) if str(e.get("content") or e.get("snippet") or "").strip()]
    if not items:
        return VerificationResult(
            consistent=False,
            confidence="low",
            uncertainty_flags=["insufficient_evidence"],
            notes="I don't know — no retrieved evidence supports this answer.",
            evidence_label="uncertain",
            citations=[],
            unsupported_claims=[answer] if str(answer or "").strip() else [],
        )

    evidence_corpus = " ".join(
        str(e.get("content") or e.get("snippet") or "") + " " + str(e.get("title") or "")
        for e in items
    )
    ev_tokens = _content_tokens(evidence_corpus)
    citations = [str(e.get("url") or e.get("source") or e.get("title") or "evidence") for e in items]

    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", str(answer or "").strip()) if s.strip()]
    unsupported: list[str] = []
    for sent in sentences:
        s_toks = _content_tokens(sent)
        if not s_toks:
            continue
        overlap = len(s_toks & ev_tokens) / max(1, len(s_toks))
        if overlap < 0.25:
            unsupported.append(sent)

    if unsupported:
        return VerificationResult(
            consistent=False,
            confidence="low",
            uncertainty_flags=["unsupported_claim"],
            notes=f"{len(unsupported)} claim(s) not grounded in retrieved evidence.",
            evidence_label=evidence_label if evidence_label in EVIDENCE_LABELS else "uncertain",
            citations=citations,
            unsupported_claims=unsupported,
        )

    return VerificationResult(
        consistent=True,
        confidence="high",
        uncertainty_flags=[],
        notes="grounded",
        evidence_label=evidence_label if evidence_label in EVIDENCE_LABELS else "knowledge_pack",
        citations=citations,
        unsupported_claims=[],
    )
