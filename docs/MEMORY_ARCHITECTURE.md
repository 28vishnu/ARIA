# JARVIS Canonical Memory Architecture

Date: 2026-12-19 (Phase 5)  
Canonical Gateway: [`brain/memory/jarvis_memory_system.py`](../brain/memory/jarvis_memory_system.py) (`JarvisMemorySystem`)

---

## 1. Typed Memory Kinds (`MEMORY_KINDS`)

All durable personal/project memories use `JarvisMemorySystem.remember_typed(...)` with one of six canonical kinds:
- `preference` — owner preferences, formatting, communication style
- `fact` — verified personal or domain facts
- `project` — active repositories, goals, and workspace context
- `episodic_summary` — compressed conversation or document summaries
- `task` — action items and follow-ups
- `relationship_profile` — people, roles, and profile attributes

Every item recalled via `recall_with_provenance()` includes: `source`, `retrieved_at`, `freshness`, `confidence`, and `kind`.

## 2. Hybrid Retrieval & Low-RAM Host Evaluation

- **High-RAM / Local (`JARVIS_ENABLE_VECTOR=1`):** ChromaDB (`aria_memory` / `aria_knowledge_minilm_v1`) provides dense vector similarity alongside keyword matching.
- **Low-RAM Hosts (Render Free Tier, 512 MB RAM, `JARVIS_ENABLE_VECTOR=0`):**
  - Importing `chromadb` + `sentence-transformers` + `torch` exceeds the 512 MB Render free-tier memory ceiling (`requirements-optional.txt` notes ~50 MB for `chromadb` alone before embeddings).
  - **Decision:** On Render free tier, JARVIS uses **SQLite FTS5 (BM25) + keyword/token overlap scoring** in `KnowledgePack` and `JarvisMemorySystem` (`0` extra RAM overhead), while preserving `aria_memory` ChromaDB and Atlas Vector Search as optional upgrades when `JARVIS_ENABLE_VECTOR=1`.

## 3. Durable Typed Store, Owner Operations & Consolidation (Phase 5)

Typed memories persist in `brain/memory/typed_store.py` (`TypedMemoryStore`): an additive SQLite file at `$JARVIS_TYPED_MEMORY_DB` or `<data_dir>/typed_memory.sqlite3` (WAL). It never touches existing databases; a configured Mongo `memory_col` receives a best-effort mirror.

- **Store:** `remember_typed(kind, content, ...)` is content-addressed by normalized `(kind, content)`; repeats reinforce instead of duplicating. Secrets (passwords, IDs, card numbers) are refused via `brain/memory/sensitive.classify`.
- **Retrieve:** `recall_with_provenance(query, kind=, context_terms=)` ranks by IDF-weighted overlap + context + recency + confidence; every hit carries `source`, `kind`, `freshness`, `confidence`, `retrieved_at`. Legacy `MemoryEngine`/`MemoryRouter` hits are appended as a compatibility fallback; vector recall stays with the legacy owners.
- **Owner ops:** `list_memories`, `view_memory`, `edit_memory` (merges if the new text equals another memory), `forget_by_id`, `export_memories`. Surfaces: `/memory typed ...` (Telegram), `/memory/typed*` (REST, owner-auth). Legacy `/memory` (UserMemory) commands are unchanged.
- **Summarize / consolidate (idempotent):** `summarize_conversation(turns, session_id)` writes one `episodic_summary`, keyed by a digest of the turns (re-running is a no-op). `consolidate_memories()` merges duplicate rows and purges expired TTL memories; a second run changes nothing.
- **Knowledge graph:** `link_entity_relation(s, r, o)` calls `KnowledgeGraph.add_fact`.
