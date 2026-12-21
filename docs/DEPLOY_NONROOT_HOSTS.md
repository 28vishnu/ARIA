# Non-root and read-only hosts (Render, Oracle, Hugging Face Spaces and similar)

The container runs as a **non-root user (UID/GID 10001)** and never assumes it may write to `/var/data` or anywhere else.
All locations come from `core/paths.py`: `JARVIS_DATA_DIR` (alias `ARIA_DATA_DIR`) if writable, else legacy `/var/data` if it exists and is
writable, else `<app>/data`, else `/tmp/jarvis_data`. Writability is tested by creating a real file. A file path you configure
(for example `ARIA_OPEN_KNOWLEDGE_DB=/var/data/x.sqlite3`) is used only if its folder is writable; otherwise the same file
name is created in the chosen data folder and a single warning is logged. `/status` and `scripts/doctor.py` show the data folder,
whether it is writable, whether it is known to be persistent, free space, and the "state may not survive restarts" notice.

* **Read-only root filesystem:** run with `--read-only --tmpfs /tmp` and set `JARVIS_DATA_DIR` to a writable volume (or leave it
  unset to use `/tmp/jarvis_data`, which is ephemeral).
* **Mounted volume:** make it writable by UID 10001 (`chown 10001:10001 <dir>` on the host) and set `JARVIS_DATA_DIR` to the mount
  path. Set `JARVIS_DATA_PERSISTENT=1` only if you know the mount really persists (removes the notice).
* **Hugging Face Spaces (Docker):** the platform runs a non-root user and offers storage only if you enabled persistent storage
  (mounted at `/data`). Set `JARVIS_DATA_DIR=/data` in that case; otherwise leave it unset (ephemeral `/tmp`) and use `MONGODB_URI`
  for state that must survive restarts. Telegram needs a public HTTPS URL (`JARVIS_PUBLIC_URL`) or polling mode.
* **Render:** no persistent disk on the free plan: expect the notice, or add `MONGODB_URI`. A paid persistent disk mounted at
  `/var/data` is still found automatically.
