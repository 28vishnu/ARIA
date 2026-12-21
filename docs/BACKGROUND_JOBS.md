# Background Jobs & Schedulers Inventory

Date: 2026-12-19 (Phase 2)

| Component | File(s) | What Runs | Trigger / Schedule | State Storage | Idempotency / Restart Durability |
| --- | --- | --- | --- | --- | --- |
| `BackgroundScheduler` | `autonomy/scheduler.py` | Recurring & one-time async jobs with semaphore concurrency (default 5) and timeout (300 s) | Registered programmatically at startup / runtime | In-memory dicts (`self.jobs`, `self.history`) | **NOT restart-durable** (`/ready` explicitly warns about this) |
| `DurableJobQueue` | `autonomy/durable_job_queue.py` | Named restart-recoverable background jobs | Submitted via queue API | Persistent collection when MongoDB/SQLite configured | Durable when backing store is active (`/ready` reports `durable_job_queue_available: false` with empty config) |
| External cron wake-up | `.github/workflows/cron-tick.yml`, `POST /internal/cron/tick` | Wakes Render free-tier service and triggers due work | Every 15 min (`*/15 * * * *`) via GitHub Actions | Constant-time `X-Cron-Secret` check | Best-effort; disabled until `JARVIS_URL` secret is set |
| Briefing scheduler & workflow | `integrations/briefing_scheduler.py`, `integrations/briefing_service.py`, `integrations/briefing_workflow.py` | Morning/evening digests with approval gate | Periodic tick | SQLite (`alerts.sqlite3`) | Persistent dedupe keys; 25 tests currently fail on Windows due to `[WinError 32]` handle leak |
| Alert manager & runtime | `integrations/alert_manager.py`, `integrations/alert_runtime.py` | Urgent vs digest alert queueing & retries | Event/tick driven | SQLite (`alerts.sqlite3`) | Deduplicated; retry on failed delivery |
| News alert poller | `integrations/news_alert_poller.py` | Polls configured feeds/queries for alerts | Scheduled tick | Alert store | Deduped by alert manager |
| `AutomationWatchers` | `automation_watchers.py` | Read-only external state monitoring + optional Telegram notify | Manual / scheduled call | Stateless | Read-only; safe to retry |
| `BackgroundWorkers` (legacy) | `workers.py` | Legacy morning briefing worker | **Not wired** (0 non-test importers) | MongoDB `chat_history` / `user_profile` | Checks same-day chat activity; contains hardcoded personal defaults |
| `main.py` background task manager | `main.py` (`background_manager`) | Fire-and-forget Telegram update processing tasks | Per webhook request | In-memory asyncio tasks | **NOT restart-durable**; webhook itself dedupes via `_telegram_update_cache` |
| `APScheduler` | `requirements.txt` (`APScheduler==3.11.3`) | Library dependency available for cron/interval scheduling | — | — | Not used directly by `BackgroundScheduler` |

## Recommendations for Phase 3 / Phase 9
1. Consolidate in-process callbacks into `DurableJobQueue` so scheduled reminders survive Render restarts.
2. Fix unclosed SQLite connections in alert/briefing stores (eliminates 25 Windows test failures).
3. Remove/replace hardcoded profile defaults in legacy `workers.py`.

## Phase 6 additions (2026-12-21)

| Component | File | What runs | Trigger | State | Durability / idempotency |
| --- | --- | --- | --- | --- | --- |
| Event engine | `core/event_engine.py` | Prioritize, dedupe, match owner rules, notify / digest / gated tool actions, insights, prune | Cron tick (`core.proactive.jobs_for`), immediate on signed webhook, `POST /events/process` | Document store: `events`, `event_dedupe`, `trigger_rules` | Durable. Expired `processing` leases are requeued; retries use exponential backoff and dead-letter after `max_attempts`; dedupe claims make repeats no-ops |
| Monitors | `core/monitors.py` | Read-only file / app / email checks that emit events | Cron tick | Document store: `monitors` | Per-monitor lease, backoff, auto-disable after 5 failures with a `monitor.disabled` event |

Both reuse `core.governance` (kill switch, quiet hours, autonomy levels, quotas, audit) and `core.approvals`. See `docs/EVENTS_AND_MONITORS.md`.

