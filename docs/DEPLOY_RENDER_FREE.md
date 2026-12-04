# Deploy JARVIS on Render's free tier

Limits you are designing around (verify current Render terms): 512 MB RAM, 0.1 CPU, ephemeral disk, no shell, sleeps after
about 15 minutes idle (about a minute to wake), 750 instance hours per month, free Render Postgres expires after 30 days
(do not depend on it). JARVIS is built for this: one worker, lazy imports, a read-only knowledge pack baked into the image,
byte-budgeted caches and a memory guard (soft 380 MB, hard 450 MB).

## 1. Create the service
1. Push this repository to GitHub (never commit `.env`).
2. Render dashboard, New, Blueprint, pick the repo: `render.yaml` creates a free Docker web service with `/health` checks.
3. Enter the secret variables Render asks for (names only here):
   `TELEGRAM_TOKEN`, `ALLOWED_TELEGRAM_USER_ID` (your numeric Telegram id), optional `TELEGRAM_WEBHOOK_SECRET`.
4. Optional: `MONGODB_URI` for an external database so memory, reminders and tokens survive restarts. Free options include
   MongoDB Atlas's free cluster (check its current limits and that it allows the connection from Render). Without it JARVIS
   still works but `/status` warns that state is erased on restart.
5. Optional: `KNOWLEDGE_PACK_URL` + `KNOWLEDGE_PACK_SHA256` (a GitHub Release asset, see JARVIS_KNOWLEDGE_BUILD.md). Without
   them the build falls back to the bundled 120-article seed pack.
6. Deploy. On startup JARVIS registers the Telegram webhook itself (`RENDER_EXTERNAL_URL` + a derived secret). If that ever
   fails, run `python scripts/set_webhook.py https://<service>.onrender.com`.
7. Message the bot `/start`, then `/status`.

## 2. Keep it responsive and run scheduled work
The service sleeps, so reminders and briefings need an external pinger calling
`POST https://<service>/internal/cron/tick` with header `X-Cron-Secret: <JARVIS_CRON_SECRET>` (set that variable in Render).
Options: cron-job.org, UptimeRobot (HTTP monitor), or the sample GitHub Actions workflow `.github/workflows/cron-tick.yml`
(repo secrets `JARVIS_URL`, `JARVIS_CRON_SECRET`). A tick is idempotent and fast, so run it every 5 to 15 minutes. `/health` is
tiny and safe for monitors. **Check Render's current terms about keep-alive pings before relying on one.** Cold start: the first
message after idle may take about a minute; Telegram retries, and JARVIS de-duplicates updates.

## 3. Optional features
`JARVIS_TOKEN_KEY` + Google/GitHub OAuth variables (see GOOGLE_GITHUB_SETUP.md), `JARVIS_MEMORY_KEY` (encrypt memory),
`JARVIS_TIMEZONE` (for example Asia/Kolkata), `JARVIS_ENABLE_WEB=1` (live OSINT/vulnerability lookups),
`ARIA_STRICT_NO_LLM=0` plus a provider key (rare, budgeted LLM use).

## 4. Roll back
Render, the service, Events/Deploys, pick an earlier deploy, Rollback. Or redeploy an earlier git commit. Data in an external
database is unaffected; ephemeral data is already gone after any restart.

## What does not run on Render free
Code execution/sandbox, polling mode, ChromaDB/vector search, local speech models and device bridges. They degrade with an honest
message. Use the Oracle guide (DEPLOY_ORACLE_FREE.md) or your own machine for those.
