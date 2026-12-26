# JARVIS MASTER PLAN (checklist; DONE only where git history/tests prove it)
Branch `jarvis-rewrite`. Mode: small units, each ends with fast checks + commit + tick here + line in PROJECT_NOTES.md.
Fast checks: (1) compileall + import changed modules, (2) empty-env /health 200, (3) scripts/e2e_telegram_smoke.py.

| # | Phase | Unit | Status | Evidence |
|---|---|---|---|---|
| [x] | P0-P3 | Safety, understand, characterization, Telegram MVP (SQLite, config, router, math, delivery, dedup) | DONE | commits 24bfef3..79e3b7c |
| [x] | P4 | Knowledge engine (FTS5), seed pack, builder v1 | DONE | 79e3b7c |
| [x] | Render | Dockerfile, render.yaml, pinned lean reqs, doctor, set_webhook, auto-webhook, polling | DONE (docker build UNVERIFIED) | dd5cee8, c8f5a57 |
| [x] | LLM gate | strict flag + daily budget + persisted usage (router/vision/audio) | DONE | 0520934 |
| [x] | R2 | JARVIS_PROFILE, /status features, ByteBudgetCache + MemoryGuard | DONE | ee60443 |
| [x] | R3 | Licence policy, provenance v2, near-dup, HTTP/robots/update, 120-doc seed, 196-case eval, medical/crisis/dosing safety, docs | DONE | 4131d4b..9d2bd54 |
| [x] | R4 | UserMemory (SQLite/Mongo API), /memory, proposals, sensitive filter, JARVIS_MEMORY_KEY, legacy auto-memory gate | BUILT (tests in phase Q) | feat(memory) commit |
| [x] | R5 | Follow-up topic + math coreference, intent classifier, /level explanation adaptation, rule-based tone, crisis (R3), tutor quiz/teach | BUILT (tests in phase Q) | feat(dialogue) commit |
| [x] | R6 | Approval gate, tool registry/runner, persistent tasks (plan->run->verify->max 2 retries->step limit), /task /tasks /stop /estop /resume, approval resume after button press | BUILT (tests in Q); legacy TaskPlanner/AgentCoordinator reuse deferred to X2 | feat(tasks) commit, tag phase-R6-built |
| [x] | R7 | OAuth (CSRF/PKCE/encrypted/refresh/revoke), read-only Gmail/Calendar/Drive/GitHub clients+tools (GET-only, allowlist+write-path denylist), email intelligence (no LLM), drafts (text only), /email /calendar /drive /github /privacy /connect /disconnect /connections, docs/GOOGLE_GITHUB_SETUP.md | BUILT (tests in Q; real providers UNVERIFIED) | feat(connected) commit, tag phase-R7-built |
| [x] | R8 | Cron tick (secret, idempotent claims), reminders + timeparse, /briefing (time/days/sections/quiet), read-only triggers under autonomy policy, notify rate limit, GitHub Actions cron sample | BUILT (tests in Q) | feat(proactive) commits, tag phase-R8-built |
| [x] | R9 | core/code_review.py (ast + pattern rules), trace analyzer + data/error_knowledge.json, data/snippets (8 languages, 31 snippets), scaffold zips via sendDocument, core/repo_index.py (read-only GitHub, in-memory FTS), core/sandbox.py (local-full only, approval, unshare, rlimits, timeout) | BUILT (critical tests in Q) | tag phase-R9-built |
| [x] | R10 | core/osint.py (hard refusals incl. plain messages, Evidence+confidence, NVD/CISA KEV/OSV, GLEIF, own-handle footprint w/ confirm+robots+rate limit, DNS-TXT asset proof, optional VT/Shodan with owner keys+budgets), /osint, docs/OSINT_TOOL_EVALUATION.md | BUILT (critical tests in Q) | tag phase-R10-built |
| [x] | R11 | /app/command (Android/web parity through the same router), configurable Android BACKEND_URL (applicationId/signing unchanged; gradle build BLOCKED BY CONFIGURATION here), ci.yml, docker.yml (amd64+arm64, UNVERIFIED), cron-tick.yml, docs/DEPLOY_RENDER_FREE.md | BUILT | tag phase-R11-built |
| [x] | X0 | core/governance.py (L0-L3 default L1, risk tiers, policy decide(), quotas/rates/budgets, quiet hours, persistent kill switch, append-only audit), core/approvals.py, /autonomy /stop /estop /resume, docs/AUTONOMY_AND_GOVERNANCE.md | BUILT | feat(governance) commits |
| [x] | X1 | registry+runner, declarative HTTP tools, OpenAPI importer (high risk, writes disabled), MCP client over HTTP (untrusted output, allowlist), signed inbound webhooks (HMAC, replay), pinned local plugins, /tools enable/disable, /plugins, docs/TOOL_ECOSYSTEM.md | BUILT; PARTIAL: legacy actions not migrated, MCP stdio + outbound webhooks not implemented | tag phase-X1-built |
| [x] | X2 | core/agents.py (10 manifests, deterministic routing, scope enforcement + handoffs, plan approval at L1, Critic, budgets, loop/time guards), /agents /agent /trace, docs/AGENT_ECOSYSTEM.md | BUILT; PARTIAL: legacy AgentCoordinator/TaskPlanner not wired | tag phase-X2-built |
| [x] | X3 | core/simulation.py (8 models, plugin interface, budgets, determinism, validity/assumptions, device twin), /simulate, docs/SIMULATION.md | BUILT | tag phase-X3-built |
| [~] | X4 | core/devices.py (deny-by-default, pipeline, double confirmation, refused classes, e-stop, heartbeat, sim/http/HA adapters; mqtt+bridge UNVERIFIED), data/devices, /devices /device | BUILT, hand-verified; docs/DEVICE_HUB.md TODO | wip snapshot |
| [ ] | X5 | Durable job queue, workers | TODO | |
| [ ] | X6 | Bounded self-learning | TODO | |
| [x] | Oracle | JARVIS_PLATFORM render/oracle/local, JARVIS_DATA_DIR, deploy/oracle (compose+Caddy+systemd+setup), docs/DEPLOY_ORACLE_FREE.md; all 3 platforms boot (/health 200) | BUILT (Oracle host UNVERIFIED) | feat(oracle) |
| [ ] | Q | Final QA, fresh venv, benchmark, zips, FINAL_STATUS | TODO (partial interim results in PROJECT_NOTES) | |

Known gaps carried forward: conversation/dedup/kv still local SQLite even when MONGODB_URI is set (only UserMemory
has an external-DB path); ~19 legacy direct sendMessage calls in main.py; real knowledge corpus not built (no network
in dev sandbox); docker build unverified.
