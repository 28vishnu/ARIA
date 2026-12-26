#!/usr/bin/env python
"""Evaluate retrieval quality of a knowledge pack and print the hit-rate per domain.

  python scripts/knowledge_eval.py [--pack data/knowledge.db] [--cases tests/knowledge_eval.json] [--verbose]
Exit code 1 if any out-of-scope question received an answer (a fabrication-risk regression).
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from brain.knowledge.pack import KnowledgePack  # noqa: E402


def evaluate(pack: KnowledgePack, cases: list[dict]) -> dict:
    per = defaultdict(lambda: [0, 0])
    wrong, false_pos, times = [], [], []
    for c in cases:
        t0 = time.perf_counter()
        ans = pack.answer(c["q"])
        times.append(time.perf_counter() - t0)
        per_d = per[c["domain"]]
        per_d[1] += 1
        if c.get("expect_fallback"):
            if ans is None:
                per_d[0] += 1
            else:
                false_pos.append((c["q"], ans.topic))
        elif ans is not None and ans.topic.lower().startswith(c["expect_title"].lower()):
            per_d[0] += 1
        else:
            wrong.append((c["q"], c["expect_title"], ans.topic if ans else None))
    times.sort()
    return dict(per_domain={k: tuple(v) for k, v in per.items()}, wrong=wrong, false_positives=false_pos,
                p50_ms=round(times[len(times) // 2] * 1000, 2), p95_ms=round(times[int(len(times) * .95)] * 1000, 2))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pack", default=str(ROOT / "data" / "knowledge.db"))
    ap.add_argument("--cases", default=str(ROOT / "tests" / "knowledge_eval.json"))
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--save-baseline", metavar="FILE", help="store per-domain results as the 'before' reference")
    ap.add_argument("--baseline", metavar="FILE", help="show before/after per-domain hit-rate against a saved baseline")
    a = ap.parse_args()
    pack = KnowledgePack(a.pack)
    if not pack.available:
        print(f"Pack not available: {pack.error} ({a.pack})")
        return 2
    cases = json.loads(Path(a.cases).read_text(encoding="utf-8"))["cases"]
    r = evaluate(pack, cases)
    base = json.loads(Path(a.baseline).read_text())["per_domain"] if a.baseline and Path(a.baseline).is_file() else {}
    total = hit = 0
    print(f"Pack: {pack.stats().get('docs')} docs | {len(cases)} cases | p50 {r['p50_ms']} ms, p95 {r['p95_ms']} ms")
    for d, (ok, n) in sorted(r["per_domain"].items()):
        before = f"   (before: {base[d][0]}/{base[d][1]} = {100 * base[d][0] / base[d][1]:.1f}%)" if d in base else (
            "   (before: no cases)" if base else "")
        print(f"  {d:24s} {ok:3d}/{n:<3d} {100 * ok / n:5.1f}%{before}")
        total += n
        hit += ok
    print(f"  {'OVERALL':24s} {hit:3d}/{total:<3d} {100 * hit / total:5.1f}%")
    if a.save_baseline:
        Path(a.save_baseline).write_text(json.dumps({"pack_docs": pack.stats().get("docs"), "cases": len(cases),
                                                      "per_domain": r["per_domain"]}, indent=1))
        print(f"  baseline saved to {a.save_baseline}")
    if a.verbose or r["wrong"] or r["false_positives"]:
        for q, exp, got in r["wrong"]:
            print(f"  MISS  {q!r}: expected {exp!r}, got {got!r}")
        for q, got in r["false_positives"]:
            print(f"  FALSE-ANSWER  {q!r} -> {got!r}")
    return 1 if r["false_positives"] else 0


if __name__ == "__main__":
    sys.exit(main())
