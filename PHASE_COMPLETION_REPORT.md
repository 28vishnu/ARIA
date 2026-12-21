# ARIA Phase 6 — Proactive Intelligence and Event Systems

**Status: IMPLEMENTED and locally verified. Awaiting owner review. Phase 7 NOT started.**
Local/mocked verification only (Linux, Python 3.12.3). This is not a deployment verification.
(The Phase 5 report is preserved at `docs/PHASE_5_COMPLETION_REPORT.md`.)

## 1. Inspection summary (before changing anything)
| Capability | Already existed | Partial / missing | Action |
|---|---|---|---|
| Scheduling / reminders / tick | `core/scheduler.py` (idempotent claims, quiet hours, hourly budget), `core/proactive.py` (briefing + 2 hard-coded triggers), `/internal/cron/tick` | No generic event model | Reused; engine and monitors run inside `jobs_for` |
| Permissions / approvals / kill switch | `core/governance.py`, `core/approvals.py`, `core/tool_runner.py` | Not used by an event system | Reused unchanged |
| Alerts / briefings | `integrations/alert_manager.py`, briefing modules | Separate, not event-rule driven | Left intact |
| Event/trigger engine, rules, prioritization, dedup | `brain/events/*` is an in-process pub/sub only | **Missing** durable engine | New `core/event_engine.py` |
| File / application / email monitoring | Email + calendar triggers only; `automation_watchers.py` (GitHub/news) | **Missing** authorized monitors | New `core/monitors.py` |
| Background lifecycle / recovery | `DurableJobQueue` (Mongo, reports unavailable), in-memory scheduler | **Missing** lease recovery, backoff, dead-letter for events | In the engine and monitors |
| Owner control surface | `/briefing`, `/triggers` | **Missing** rules/monitors/events UX and API | `/events` `/rules` `/monitor`, `api/events.py` |

## 2. Requirements implemented
Event and trigger engine; scheduled monitoring (tick-driven); authorized email, file and application monitoring; notifications and proactive insights (repeat events, dead events, digest); event prioritization and deduplication; owner-controlled permissions and approval; reliable background lifecycle and recovery. Details: `docs/EVENTS_AND_MONITORS.md`.

## 3. Existing files modified
api/webhooks.py (signed webhooks -> events; direct-notify fallback preserved); brain/telegram/local_router.py; core/proactive.py (`jobs_for` appends engine jobs); main.py (router registration; approval callback resumes event actions); tests/characterization/route_snapshot_baseline.json (additive: 14 new owner_protected ops, none removed); tests/characterization/test_auth_characterization.py (+1 test); .env.example; JARVIS_CONTEXT.md; docs/PHASE_STATUS.md; docs/VERIFICATION_MATRIX.md; docs/BACKGROUND_JOBS.md; docs/KNOWN_ISSUES.md; PHASE_COMPLETION_REPORT.md (now Phase 6).

## 4. New files
core/event_engine.py; core/monitors.py; api/events.py; brain/telegram/event_commands.py; tests/test_phase6_events.py; docs/EVENTS_AND_MONITORS.md; docs/PHASE_5_COMPLETION_REPORT.md.

## 5. Files deleted
None.

## 6. Preserved
All Phase 1-5 behavior, `core/scheduler.py`, governance, approvals, tool runner, alert/briefing modules, `brain/events/*`, `DurableJobQueue`, MongoDB `aria_db`, Chroma `aria_memory`, existing SQLite files, `KNOWLEDGE_PACK_URL`, applicationId, existing routes (additions only). Your data files are byte-identical to your upload.

## 7. Tests (real output)
- Phase 5 baseline: `819 passed, 1 skipped`.
- Focused: `tests/test_phase6_events.py` -> `32 passed`.
- Full suite, `python -m pytest -q -rs`: `852 passed, 1 skipped, 0 failed`. Skipped: `tests/test_phase4_llm_and_brain.py:197` (live provider keys). No failing tests.
- Changed Python files compiled with `py_compile`: OK. Route snapshot: additive only.
- Covered: ingest/sanitise/priority/rate limit, dedupe, rules, quiet hours, hourly budget, kill switch, retries/backoff/dead-letter, lease recovery, prune, tool actions with approval (L1) and autonomy (L2), non-owner approval refusal, single-use approvals, file/app/email monitors (authorization, symlink escape, SSRF, privacy, failure/backoff/disable, lease recovery), tick integration, REST, Telegram commands, signed webhook path.

## 8. Behavior change to note
Signed webhooks (`/webhooks/{name}`) were forwarded straight to the owner. They are now ingested as `webhook.<name>` events with priority `high`, so they still notify immediately, but are de-duplicated, respect quiet hours/budget (deferred, then delivered on the next tick) and show a "treated as data" note for injection-like text. If the engine fails, the old direct notification is used.

## 9. Unverified
Live Telegram delivery and approval buttons; Gmail; MongoDB under concurrency (KI-018); Render sleep/wake and external cron cadence; real-time file watching (polling only, KI-017); app monitor against real HTTP; real process-kill recovery (simulated via expired leases); Windows.

## 10. New environment variables
`JARVIS_MONITOR_FILE_ROOTS` (authorized folders for file monitors). Reused: `JARVIS_NOTIFY_PER_HOUR`, `JARVIS_QUIET_HOURS`, `JARVIS_TIMEZONE`, `JARVIS_CRON_SECRET`, `ALLOWED_TELEGRAM_USER_ID`.

## 11. Setup
1. Set `JARVIS_CRON_SECRET` and the external cron ping (existing). 2. `/events chat` to choose the notification chat. 3. Optionally `JARVIS_MONITOR_FILE_ROOTS`, then `/monitor add file|app|email ...`. 4. Add rules with `/rules add ...`. 5. For autonomous tool rules or email monitors, raise autonomy deliberately: `/autonomy rule:<id> 2`, `/autonomy monitor:<name> 2`.

## 12. Migration / rollback
Additive: new document-store collections `events`, `event_dedupe`, `trigger_rules`, `monitors` are created on first use; no existing collection or schema changes. Rollback: deploy the Phase 5 ZIP; the new collections can stay or be dropped.
