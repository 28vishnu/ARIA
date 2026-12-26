# JARVIS Complete Project Map (measured 2026-11-28)
Evidence = commands run against the extracted repo; "not verified" is stated where I did not read code.

| Area | Files / lines | Role |
|---|---|---|
| main.py | 1 / 4149 | FastAPI app, lifespan, Telegram webhook, owner-app auth, /health, /ready |
| core/ | 12 / 3652 (bootstrap.py = 2759) | ServiceRegistry bootstrap, config, health, phase7 runtime |
| brain/ | 323 / ~163k | Real intelligence: core/cognitive_core.py (7682 lines), knowledge/, memory/, development/, telegram/ |
| actions/, autonomy/, integrations/ | 10 / 12 / 20 | Action manager, autonomy, Google/GitHub/NIM routers |
| multimodal, personality, plugins | 10 / 11 / 8 | Vision/voice, response styling, plugin manager |
| tests/ | 90 / 6360 | 475 tests, all passing at baseline |
| root *.py (23 files) | ~5959 | Mostly legacy stubs (see duplicates report) |
| android/ | not read | Android client (applicationId must stay com.aria.assistant) - NOT VERIFIED |
Data: data/aria_open_knowledge.sqlite3 (215 docs, FTS5), data/aria_proactive.sqlite3, aria_vectors/ (Chroma), aria_data/.
