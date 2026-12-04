#!/usr/bin/env python
"""Generate LICENSES_AND_ATTRIBUTIONS.md and a status summary from a knowledge pack (never hand-written).

  python scripts/export_attributions.py --pack data/knowledge.db --out dist/LICENSES_AND_ATTRIBUTIONS.md
  python scripts/export_attributions.py --pack data/knowledge.db --status docs/JARVIS_KNOWLEDGE_STATUS_DATA.json
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path


def collect(pack: Path) -> dict:
    con = sqlite3.connect(f"file:{pack.resolve().as_posix()}?mode=ro", uri=True)
    con.row_factory = sqlite3.Row
    meta = dict(con.execute("SELECT key,value FROM meta").fetchall())
    sources = [dict(r) for r in con.execute(
        "SELECT s.id, s.name, s.license, s.attribution, s.url, s.trust_tier, count(d.id) docs "
        "FROM sources s LEFT JOIN docs d ON d.source_id=s.id GROUP BY s.id ORDER BY docs DESC")]
    domains = [dict(r) for r in con.execute("SELECT coalesce(domain,'') d, count(*) n FROM docs GROUP BY d ORDER BY n DESC")]
    totals = dict(docs=con.execute("SELECT count(*) FROM docs").fetchone()[0],
                  chunks=con.execute("SELECT count(*) FROM chunks").fetchone()[0],
                  text_bytes=int(meta.get("text_bytes", 0)))
    con.close()
    return dict(meta=meta, sources=sources, domains=domains, totals=totals, size_bytes=pack.stat().st_size)


def attributions_md(data: dict) -> str:
    lines = ["# Licences and attributions", "",
             "This file is generated from the knowledge pack by `scripts/export_attributions.py`. "
             "Every article in the pack carries its own source, URL, licence and retrieval date "
             "in the `docs` table; this summary lists each source once.", "",
             f"Pack tier: **{data['meta'].get('tier', '?')}**, built {data['meta'].get('built_at', '?')}, "
             f"{data['totals']['docs']} articles.", ""]
    for s in data["sources"]:
        lines += [f"## {s['name']}", f"- Articles: {s['docs']}", f"- Licence: {s['license']}",
                  f"- Trust tier: {s['trust_tier']} (1 = official, 2 = curated community, 3 = community Q&A)"]
        if s["url"]:
            lines.append(f"- Source: {s['url']}")
        if s["attribution"]:
            lines.append(f"- Attribution: {s['attribution']}")
        if "SA" in s["license"].upper().replace("-", " ").split() or "BY-SA" in s["license"].upper().replace(" ", "-"):
            lines.append("- Share-alike: adapted text from this source must be shared under the same licence.")
        lines.append("")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pack", required=True)
    ap.add_argument("--out")
    ap.add_argument("--status")
    a = ap.parse_args(argv)
    data = collect(Path(a.pack))
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(attributions_md(data), encoding="utf-8")
        print(f"wrote {a.out}")
    if a.status:
        Path(a.status).write_text(json.dumps(data, indent=1))
        print(f"wrote {a.status}")
    if not a.out and not a.status:
        print(json.dumps(data, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
