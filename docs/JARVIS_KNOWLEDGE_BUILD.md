# Building the JARVIS knowledge pack (run on YOUR PC, never on Render)

The runtime only ever opens one **read-only SQLite FTS5 file** (`data/knowledge.db`). You build it offline,
upload it as a GitHub Release asset, and Render downloads it at Docker **build** time (`KNOWLEDGE_PACK_URL`).
If the URL is unset or the download/checksum fails, the build falls back to the bundled 120-article seed pack.

## 0. What is shipped today (honest status)
* Bundled seed pack: **120 original articles** (CC0), 18 domains. This is a fallback, not the large pack.
* The builder supports `seed`, `jsonl:`, `wikipedia-xml:` and `http:` sources. **The Wikipedia/OpenStax paths
  have not been run against real dumps** (the development sandbox had no network access to them): do a small
  trial first (`--titles` with ~50 titles) and read the result before a full build.

## 1. Check what is allowed
```powershell
python scripts/build_knowledge_pack.py --policy-report
```
Lists the decision for all 21 sources in `brain/knowledge/source_registry.json`:
INGEST_CANDIDATE, METADATA_ONLY, CATALOGUE_ONLY or DENIED (e.g. WHO publications are non-commercial, news
feeds are excerpt-only). **These decisions are my reading of each source's terms (verified=False). Re-check the
live terms of every source before building. This is not legal advice.**
Only licences on the allowlist (`scripts/knowledge_policy.py`) are accepted; NC / ND / unknown are rejected at
build time and counted in the build report.

## 2. Dry-run plan (no download, no write)
```powershell
python scripts/build_knowledge_pack.py --dry-run --source seed --source wikipedia-xml:C:\dumps\simplewiki-latest-pages-articles.xml.bz2
```
Prints each source with its size. **Any single download over 500 MB is refused unless you add `--yes-large`
after confirming it yourself.** The builder never downloads without `--download`.

## 3. Build
```powershell
# seed only (offline, instant)
python scripts/build_knowledge_pack.py --source seed --out data/knowledge.db

# Simple English Wikipedia, selected titles only (start small)
python scripts/build_knowledge_pack.py --source seed --source wikipedia-xml:C:\dumps\simplewiki-latest-pages-articles.xml.bz2 `
    --titles brain/knowledge/core_topics.txt --lang simple --tier core --out data/knowledge.db

# official documentation pages from a list (source_id<TAB>url), polite and incremental
$env:JARVIS_CONTACT = "you@example.com"
python scripts/build_knowledge_pack.py --source http:urls.tsv --rate-limit 1.0 --out data/knowledge.db
python scripts/build_knowledge_pack.py --source http:urls.tsv --update --out data/knowledge.db   # only changed pages
```
* **Tiers:** `core` stops at 150 MB of text, `extended` at 400 MB. Measure the file, not just the budget.
* **Resumable:** re-run with `--resume` after an interruption. **Atomic:** the old pack is kept as `knowledge.db.bak`.
* **Polite:** `http:` honours robots.txt (unreadable robots.txt means skip), rate-limits, and uses ETag /
  Last-Modified so `--update` re-downloads only changed pages.
* **Provenance:** every article stores source, URL, licence text and normalised licence id, attribution,
  retrieval date, content hash, simhash (near-duplicates are dropped), trust tier and ETag.
* Medicine/health content: use only reputable open sources, and keep the safety framing (the bot appends it
  automatically for `medicine_health` articles, refuses dosing questions, and tells the user to contact
  emergency services for urgent symptoms).

## 4. Verify
```powershell
python scripts/knowledge_eval.py --pack data/knowledge.db --baseline tests/knowledge_eval_baseline.json
python scripts/knowledge_eval.py --pack data/knowledge.db --cases tests/knowledge_eval_heldout.json
python scripts/export_attributions.py --pack data/knowledge.db --out dist/LICENSES_AND_ATTRIBUTIONS.md
```
The eval must show **0 false answers** on out-of-scope questions. Add questions for your new domains to
`tests/knowledge_eval.json` first, otherwise the hit-rate says nothing about them.

## 5. Publish
```powershell
Get-FileHash data/knowledge.db -Algorithm SHA256
gh release create knowledge-v1 data/knowledge.db dist/LICENSES_AND_ATTRIBUTIONS.md --title "Knowledge pack v1"
```
Then in Render set `KNOWLEDGE_PACK_URL` (the asset URL; `.db`, `.db.gz` and `.db.zst` are supported) and
`KNOWLEDGE_PACK_SHA256` (checksum of the downloaded file) and redeploy. `/sources` in Telegram shows attribution.
