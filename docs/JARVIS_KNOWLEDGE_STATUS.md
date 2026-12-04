# Knowledge status (measured, not aspirational)

| Item | Value |
|---|---|
| Bundled pack | `data/seed_knowledge/*.json` -> built into `data/knowledge.db` at image build |
| Articles / chunks | **120 / 276** (0.2 MB file, 36 KB of text) |
| Licence of bundled text | CC0 1.0 (original text written for this project) |
| Real-corpus pack (Wikipedia, OpenStax, ...) | **NOT BUILT** (no network access to dumps during development) |
| Retrieval latency | p50 0.2-0.5 ms, p95 about 1.5 ms (seed pack, development machine) |

## Content vs catalogue-only
Domains with content (articles): computer_science 40, mathematics_statistics 13, physics 8, cybersecurity 8,
biology 7, chemistry 6, history_civilization 5, economics_finance 5, astronomy_space 5, artificial_intelligence 5,
environment_general 4, law_government 3, geography_earth 3, philosophy_psychology 2, languages_literature 2,
engineering_technology 2, education_exam 1, business_management 1.
**Catalogue-only (no content yet):** medicine_health, culture_society. Catalogue sizes (verified from the files): the taxonomy has **20 domains, 43 subjects and 378 topics**, and
`brain/knowledge/core_topics.txt` has **787** candidate titles. These counts were accurate, but they describe the
*plan*, not ingested content: only the 120 bundled articles exist today.

Of the 21 registry sources, **0 have been ingested from the outside world**: 11 are ingest candidates, 3 metadata-only,
5 catalogue-only, 2 denied (see `--policy-report`). The previous 215-document store contained BBC news items with an
unknown licence; it is excluded from every release.

## Evaluation (`scripts/knowledge_eval.py`)
Main set: **196 cases** (155 answerable, 41 out-of-scope): **188/196 = 95.9%**, 0 fabricated answers.
Before (62-article core pack, same cases) vs after (120 articles):

| Domain group | Before | After |
|---|---|---|
| computer science / maths / programming | 98-100% | 100% |
| biology | 4/7 | 7/7 |
| physics | 4/8 | 8/8 |
| chemistry | 1/10 | 8/10 |
| astronomy_space | 0/9 | 6/9 |
| cybersecurity | 0/14 | 12/14 |
| history_civilization | 0/7 | 6/7 |
| artificial_intelligence, economics, law, geography, ... | 0% | 100% |
| out-of-scope (must refuse) | 100% | 100% |

**Caveat:** these cases were written next to the seed articles, so 95.9% is optimistic. The **held-out set**
(26 cases, `tests/knowledge_eval_heldout.json`, written after tuning and never tuned on) scores **69.2%** with 0
false answers. Misses are lexical-paraphrase gaps ("how do plants make food from sunlight" vs *Photosynthesis*) that
BM25 without embeddings cannot bridge. The engine deliberately prefers "not in my knowledge base" over a wrong answer.
Planned fix: alias titles from Wikipedia redirects when the real pack is built.
