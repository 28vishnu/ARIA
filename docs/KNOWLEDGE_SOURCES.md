# JARVIS Knowledge Sources & Licensing

Last verified: **2026-12-19**  
Machine-readable registry: [`brain/knowledge/source_registry.json`](../brain/knowledge/source_registry.json)

> [!IMPORTANT]
> **Honesty Note:** The repository `data/` directory currently contains only small sample/seed articles (`data/seed_knowledge/seed_core.json`, `seed_extended.json`, and 5 sample topic JSONs in `data/knowledge/`). Full knowledge packs are built offline with `scripts/build_knowledge_pack.py`, published as a GitHub Release asset with SHA-256 checksum, and fetched via `KNOWLEDGE_PACK_URL` + `KNOWLEDGE_PACK_SHA256`. Live counts are reported truthfully by `GET /knowledge/status`.

---

## Verified Public Knowledge Sources

| Source | Domains Covered | License | Terms & Attribution Requirements | Checked Date | Status |
| --- | --- | --- | --- | --- | --- |
| **Bundled Seed (`seed_core`, `seed_extended`)** | CS, AI/ML, math/physics, history, finance, practical | CC0 / Project-authored | No external redistribution restrictions; bundled in repo | 2026-12-19 | Active (62 seed articles) |
| **Wikipedia / Simple Wikipedia (Dumps & REST)** | All general domains | CC BY-SA 4.0 | Requires attribution, title, and canonical URL (`wikimediafoundation.org`) | 2026-12-19 | Active via dump/API adapter |
| **Wikidata (Entity API)** | Structured facts, history, geography, science | CC0 1.0 | Public domain dedication; respect API User-Agent & rate limits | 2026-12-19 | Active / bounded |
| **arXiv (Metadata / Atom API)** | AI/ML, CS, math, physics | CC0 (metadata); paper-specific | Metadata only; label results as preprints with canonical `arxiv.org` URL | 2026-12-19 | Active (metadata only) |
| **OpenAlex (Works API)** | Science/research, CS, economics | CC0 (metadata) | Polite pool / optional `OPENALEX_API_KEY`; third-party abstract rights respected | 2026-12-19 | Active (metadata only) |
| **OpenStax Textbooks** | Math, physics, economics, CS | CC BY 4.0 | Attribution to OpenStax / Rice University + source URL | 2026-12-19 | Supported via `jsonl` importer |
| **MDN Web Docs** | Software engineering, web, networking | CC BY-SA 2.5 (docs) / MIT (code) | Attribution + URL required | 2026-12-19 | Configurable allowlist |
| **Stack Exchange Data Dumps** | Programming, cybersecurity, electronics | CC BY-SA 4.0 | User attribution + link required per post | 2026-12-19 | Supported via archive importer |

## Publishing a Versioned Knowledge Pack
1. Build on a local machine: `python scripts/build_knowledge_pack.py --source seed --out dist/knowledge.db` (or `--source wikipedia-xml:...`).
2. Compute SHA-256 (`sha256sum dist/knowledge.db`) and upload `knowledge.db.gz` + manifest to a GitHub Release.
3. Set `KNOWLEDGE_PACK_URL` and `KNOWLEDGE_PACK_SHA256` on Render; `scripts/fetch_knowledge_pack.py` verifies the checksum at image build time.
