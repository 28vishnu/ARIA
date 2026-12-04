# Deploy JARVIS on Oracle Cloud Always Free

Why Oracle: a real VM with a **persistent disk**, so SQLite memory, reminders and OAuth tokens survive restarts, the
service never sleeps (no cron pinger needed), and local-full features (sandbox behind approval, polling mode) are available.
The same image runs on arm64 (Ampere A1) and amd64 (AMD micro). **Status: deployment files are UNVERIFIED here** (no Oracle
account or Docker was available while building); review them once on the VM. Check Oracle's current Always Free limits and
idle-instance reclamation policy before depending on it.

## Steps
1. Create an Always Free VM (Ubuntu). In the VCN security list allow ingress TCP 80 and 443 (22 for SSH).
2. SSH in, clone the repository to `/opt/jarvis`, run `deploy/oracle/setup.sh` (installs Docker, opens ports), log out and in.
3. A domain with an A record to the VM's public IP (a free dynamic-DNS name works). Telegram webhooks need valid HTTPS.
4. `cp deploy/oracle/.env.example deploy/oracle/.env`, fill: `JARVIS_DOMAIN`, `JARVIS_PUBLIC_URL=https://<domain>`,
   `TELEGRAM_TOKEN`, `ALLOWED_TELEGRAM_USER_ID`, optional `JARVIS_TIMEZONE` and keys.
5. `docker compose -f deploy/oracle/docker-compose.yml --env-file deploy/oracle/.env up -d --build`. JARVIS registers the Telegram
   webhook itself at `JARVIS_PUBLIC_URL`. Optional: `sudo cp deploy/oracle/jarvis.service /etc/systemd/system/` and enable it.
6. Send `/start` and `/status`: it should say platform oracle, profile local-full, persistent disk.

## No public domain? Use polling
Set `JARVIS_TELEGRAM_MODE=polling` and skip Caddy/ports: JARVIS long-polls Telegram over an outbound connection (local-full only).

## Differences from Render
`JARVIS_PLATFORM=oracle` selects the local-full profile (polling, sandbox with approval, workspaces under `JARVIS_DATA_DIR`),
persistent SQLite at `/data`, and no external scheduler needed for reminders (`/internal/cron/tick` still works). Memory limits
are the same defaults (soft 380 MB / hard 450 MB): raise `JARVIS_MEMORY_SOFT_MB` / `JARVIS_MEMORY_HARD_MB` on larger VMs.
Back up `persist/` (it holds your data). Encryption keys (`JARVIS_MEMORY_KEY`, `JARVIS_TOKEN_KEY`) are not stored in it.
