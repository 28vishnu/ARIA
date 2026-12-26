# JARVIS Render Deployment, Persistence & Backup Architecture

Date: 2026-12-19 (Phase 3)  
Owner-confirmed target (ADR-004): **Option A — Render Free Web Service + MongoDB Atlas Free (M0) + S3-compatible Object Storage**.

---

## 1. Current Render Platform Facts (Verified 2026-12-19)

| Capability | Current Render Behavior & Limits | Source |
| --- | --- | --- |
| **Free Web Service** | 750 free instance hours/month per workspace; **spins down after 15 minutes of inactivity**; cold-start wake takes ~1 minute; ephemeral local filesystem. | [Render Free Tier Docs](https://render.com/docs/free) |
| **Persistent Disks** | **Not available on free tier** (paid instances only). Costs **\$0.25/GB/month**. Restricts service to a single instance and disables zero-downtime deploys. | [Render Disks Docs](https://render.com/docs/disks) |
| **Background Workers** | **No free tier**; requires paid compute starting at **\$7/month** (Starter, 512 MB RAM) or \$25/month (Standard, 1 CPU / 2 GB RAM). | [Render Pricing](https://render.com/pricing) |
| **Cron Jobs** | **No free tier**; billed per minute while running (~**\$0.00016/min** on 512 MB RAM, e.g., ~\$0.12/month for 1 min/hour). | [Render Pricing](https://render.com/pricing) |
| **Render Databases** | Free PostgreSQL (1 GB) **expires after 30 days**; free Key Value (Redis-compatible) is in-memory only (wiped on restart). | [Render Free Tier Docs](https://render.com/docs/free) |
| **Health Checks** | HTTP `GET` probe (configured via `healthCheckPath: /health`); `2xx`/`3xx` = healthy, `4xx`/`5xx` = unhealthy. Used for deploy readiness and auto-restart. | [Render Health Checks](https://render.com/docs/health-checks) |
| **WebSockets** | Natively supported on Web Services. Paid instances have no fixed timeout; free instances disconnect on 15-min idle spin-down; deploys send `SIGTERM`. | [Render WebSockets](https://render.com/docs/websocket) |

---

## 2. Option Comparison & Cost Estimate

### Option A (Recommended for MVP): Render Free Web Service + MongoDB Atlas M0 + S3-Compatible Storage
- **Web Service:** Render Free (\$0/mo, 512 MB RAM, 0.1 CPU, 750 hrs/mo workspace pool)
- **Database:** MongoDB Atlas M0 Free Tier (\$0/mo, 512 MB storage, `aria_db`)
- **Object Storage:** S3-compatible bucket (e.g., Cloudflare R2 10 GB free or Backblaze B2 10 GB free: \$0/mo) for uploaded files, knowledge manifests, and Mongo backups
- **Knowledge Pack:** Built into Docker image / fetched from `KNOWLEDGE_PACK_URL` (SQLite FTS5, read-only)
- **External Cron:** GitHub Actions `.github/workflows/cron-tick.yml` calling `POST /internal/cron/tick` (\$0/mo)
- **Estimated Monthly Cost:** **\$0 / month**
- **Tradeoffs:** 15-minute idle spin-down (~60 s cold start on first request), 512 MB RAM limit (`JARVIS_ENABLE_VECTOR=0`), no in-process always-on background worker.

### Option B (Upgrade Path): Render Paid Web Service + Background Worker + Cron + Disk/Atlas
- **Web Service:** Render Starter (**\$7/mo**, 512 MB RAM, always-on, no spin-down)
- **Background Worker:** Render Starter (**\$7/mo**, 512 MB RAM, runs `DurableJobQueue` continuously)
- **Cron Job:** Render Cron (**~\$0.12–\$1/mo** depending on runtime)
- **Storage:** Persistent SSD Disk (**\$0.25/GB/mo**, e.g. 4 GB = \$1/mo) and/or MongoDB Atlas M0 (\$0/mo) or M10+
- **Estimated Monthly Cost:** **~\$15.12 – \$16+ / month** (plus any workspace Pro plan \$25/mo if team features are needed)
- **Tradeoffs:** Zero cold starts, continuous background jobs, local persistent disk; higher monthly cost and single-instance lock if using Render Disk.

### Recommendation
Use **Option A (\$0/mo)** now, with all durable state stored in MongoDB (`aria_db`) and S3-compatible object storage (`storage/object_store.py`). Because durability is externalized from day one, upgrading to **Option B** later requires only changing `render.yaml` `plan: starter` and adding a worker service—no data migration.

---

## 3. Scheduler & Keep-Warm Plan

| Workload | Where It Runs (Option A) | Where It Runs (Option B) | Idempotency Mechanism |
| --- | --- | --- | --- |
| Telegram updates | Webhook → `DurableJobQueue` (Mongo) / background task | Same | `update_id` deduplication in `processed_updates` / Mongo |
| Periodic briefings, alerts, knowledge refresh | GitHub Actions `cron-tick.yml` (every 15 min) → `POST /internal/cron/tick` | Render Cron / Worker | `tick_claims` / `DurableJobQueue` idempotency keys |
| Short request-scoped tasks | In-process `BackgroundScheduler` | Same | Non-durable (ephemeral by design) |

**Keep-warm strategy & honest tradeoff on Render Free:**
- `.github/workflows/cron-tick.yml` runs every 15 minutes (`*/15 * * * *`), which both executes due scheduled jobs and happens to keep a single free web service warm during active periods.
- **Honest tradeoff:** A single free service running 24/7 consumes ~720–744 hours/month out of Render's **750 free workspace hours**. If you add a second free web service in the same workspace, 24/7 keep-warm will exhaust the 750-hour pool and suspend services until the next month. Disable the keep-warm schedule if you run multiple free services or only need on-demand wakeups.

---

## 4. Backup & Recovery Strategy

1. **Automated / manual export (`scripts/backup_restore.py backup`):**
   - Exports durable MongoDB `aria_db` collections (`memory`, `user_memory`, `conversations`, `tasks`, `approvals`, `audit_log`, `app_security`, `durable_jobs`, `tick_claims`) plus the active knowledge pack manifest into a timestamped JSON archive.
   - Uploads the archive to the configured `ObjectStore` (`local` disk in dev, `s3` in prod).
2. **Restore drill (`scripts/backup_restore.py restore`):**
   - Downloads the backup archive from `ObjectStore` and restores documents into an empty target database idempotently.
   - Verified in `tests/persistence/test_backup_restore.py` via a full `backup -> wipe -> restore` round-trip test.
