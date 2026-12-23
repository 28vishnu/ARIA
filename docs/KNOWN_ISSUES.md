# Known Issues Register

Date: 2026-12-19 (Phase 2 — flagged only, NOT fixed in this refactor phase)

| ID | Severity | Location | Description | Recommended Phase |
| --- | --- | --- | --- | --- |
| KI-001 | Medium | `tests/test_briefing_*.py`, `tests/test_jarvis_alert_*.py` (25 tests) | Windows `PermissionError: [WinError 32]` deleting `alerts.sqlite3` inside `TemporaryDirectory()` — SQLite connections remain open during cleanup. | Phase 3 |
| KI-002 | Low | `tests/test_deploy_artifacts.py:63`, `tests/test_knowledge_acquisition.py` | Windows `PermissionError: [WinError 32]` locking `pack.db` and `http.db` during test cleanup/rename. | Phase 3 |
| KI-003 | Low | `tests/test_configuration_settings.py:58` | Windows path separator mismatch: expected `'x/y.db'`, got `'x\\y.db'`. | Phase 3 |
| KI-004 | Medium | `workers.py:45-48`, `profile_engine.py:16-20`, `reasoner.py:17`, `knowledge_engine.py:22-23` | Hardcoded personal name/location/college strings (`"Saketh"`, `"Sujathanagar, Visakhapatnam"`, `"Gayatri Vidya Parishad..."`). Should come from config/DB only. | Phase 3 / 5 |
| KI-005 | Medium | `.github/workflows/aria-knowledge-audit.yml:11,17` | Workflow `paths:` filter references `.github/workflows/jarvis-backend-checks.yml` instead of its own filename `aria-knowledge-audit.yml`. | Phase 3 |
| KI-006 | Low | `multimodal/voice/stt.py`, `multimodal/voice/tts.py` | Both files are identical 20-line abstract stub files containing both `SpeechToTextProvider` and `TextToSpeechProvider`. | Phase 6 |
| KI-007 | Low | `voice_engine.py:2` vs `requirements.txt` | `edge_tts` is imported unconditionally at module import time in `voice_engine.py`, but is only listed in `requirements-optional.txt`. | Phase 6 |
| KI-008 | Medium | `personality.py` (root) vs `personality/` (package) | Root `personality.py` is shadowed by the `personality/` package directory and cannot be imported via `import personality`. | Phase 6 |
| KI-009 | Medium | `main.py` (`enforce_private_app_access`) | `public_paths` allowlist is duplicated inline inside middleware; `/ready` reports `durable_job_queue_available: false` even though `optional_services.durable_job_queue: true`. | Phase 3 |
| KI-010 | Low | `core/bootstrap.py` (2,817 lines), `brain/core/cognitive_core.py` (7,682 lines) | Very large monolithic files remain after Phase 2 `main.py` route extraction. | Phase 3 / 4 |
| KI-011 | Medium | `brain/llm/llm_router.py`, `integrations/nvidia_nim.py`, `brain/development/code_generation_router.py` | Three separate LLM routing paths (`NVIDIA` not in main router; `Ollama` only in codegen router). | Phase 4 |
| KI-012 | Low | `pytest` warnings | `fitz` deprecation warning (`import pymupdf`), `opentelemetry._logs` deprecation, and `datetime.datetime.utcnow()` deprecation warnings on Python 3.13. | Phase 3 / 10 |
| KI-013 | Resolved | `brain/knowledge/embedder.py` | **RESOLVED (2026-12-20, Phase 5):** chromadb is now imported lazily; `agents.py` imports without it. Verified by `tests/characterization/test_root_imports.py` (14 passed). | Resolved (Phase 5) |
| KI-014 | Resolved | `api/auth.py` & `main.py` | **RESOLVED (2026-12-19):** `OwnerLoginResponse` restored to `access_token: str`, `token_type: str = "Bearer"`, `expires_in: int = APP_TOKEN_TTL_SECONDS`; `APP_TOKEN_TTL_SECONDS` moved to `api/auth.py` and duplicate auth models removed from `main.py`. Verified by `test_auth_characterization.py` (5 passed). | Resolved (Phase 2) |
| KI-015 | Medium | test suite | Some existing tests write into the repo's real `data/` and `storage/` (`data/aria_alerts.sqlite3`, `data/aria_open_knowledge.sqlite3`, `data/aria_vectors/`, `storage/semantic_graph.json` changed during test runs). Phase 5 restored the originals before packaging; the tests themselves were not changed. | Phase 10 |
| KI-016 | Low | `brain/research/web_research.py` | The SSRF check resolves DNS before connecting; the HTTP client resolves again, so a DNS-rebinding race is not eliminated (documented residual risk). | Phase 10 |
| KI-017 | Medium | `core/event_engine.py`, `core/monitors.py` | Monitors poll on the cron tick (default every 15 min on the Render free tier), so they are not real-time and cannot run while the service is asleep and nothing pings it. | Phase 10 |
| KI-018 | Low | document-store claims | Dedupe/claim uses read-then-insert; safe on one instance, not proven under concurrent multi-instance writers. | Phase 10 |
| KI-009 | Open | `/ready` | `durable_job_queue_available` is unchanged by Phase 6; the engine has its own durable collections and does not use `DurableJobQueue`. | Phase 10 |
| KI-019 | Medium | `core/planner.py` | Planning is rule-based and recognises only research / compare / calculate / chained arithmetic / memory list / email / calendar / explicit `use tool`. Anything else is refused with an explanation, not guessed. LLM-assisted planning (when a provider is configured) is not implemented. | Phase 10 |
| KI-020 | Low | `core/tasks.py` | Independent steps run sequentially in listed order (no parallelism), by design for the free tier. | Phase 10 |
| KI-021 | Medium | Telegram | Conversational flows are verified only with a mocked Bot API. No live Telegram test has been run. | Phase 10 |
| KI-022 | Low | `core/workflow_learning.py` | Learning is per exact tool+arguments; it does not generalise across similar goals. Owner corrections are never verified automatically. | Phase 10 |
| KI-023 | High | `core/identity.py` | No liveness detection: a photo or screen of the owner can pass face verification. Mitigated by design (restricted vault also needs a passphrase; approvals never relax), not solved. | Phase 10 |
| KI-024 | High | iris | Iris recognition is NOT implemented (needs NIR hardware + vetted algorithm). Reported as unavailable. | Not planned without hardware |
| KI-025 | Medium | `multimodal/voice` | Offline STT (PocketSphinx) is weak (23% WER on clear human speech, 40-80% word loss on compressed/synthetic voice). Provider STT should be configured for real use. | Phase 10 (provider layer) |
| KI-026 | Medium | voice | Wake word tested only on synthetic voices; no real person or microphone. Live hands-free loop (`HandsFreeSession` over a real mic) is unverified. | Phase 10 |
| KI-027 | Medium | deployment | Engines measured only on x86_64 Linux. Oracle Ampere (aarch64) and Windows unverified; `dlib-bin` may need compiling. Peak 350-450 MB per heavy engine. | Phase 10 |
| KI-028 | Medium | identity tests | Face tests use public-domain portraits, not consenting private individuals; accuracy on the owner's own photos, varied lighting and glasses is unmeasured. | Owner to test after enrolling |
| KI-029 | Low | identity | A lockout can also be triggered by an attacker (temporary denial of face verification for the owner). | Phase 10 |
| KI-030 | Low | perception | No scene captioning; OCR is English/printed text only; video analysis samples 6 frames; optional Gemini vision untested. | Phase 10 |
| KI-031 | Low | Telegram | Telegram media flow verified with a mocked Bot API serving real bytes; not live. Passphrases typed in `/vault` messages stay in chat history (delete them). | Owner live test |

