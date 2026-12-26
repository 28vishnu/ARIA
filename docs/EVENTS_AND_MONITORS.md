# Events, rules and monitors (Phase 6)

**Flow:** source (monitor, signed webhook, owner API) -> `EventEngine.ingest` (validate, sanitise, priority, dedupe) -> stored as `new` -> tick/immediate `process` -> owner rules (else defaults) -> notify | digest | tool action -> settled (`notified`, `digest_pending`/`digested`, `handled`, `awaiting_approval`, `denied`, `suppressed`, `dead`).

## Priority and deduplication
`low < normal < high < critical`. Keywords such as outage/failed/security give `high`; `insight.*` is `low`. `critical` can only be requested by trusted callers (owner API, internal monitors), never by webhook text. Duplicates (same `dedupe_key`, default hash of type+source+title) are dropped inside a window (1 h; 5 min for critical) and counted, which feeds the "happened N times" insight.

## Owner control
- Rules are created only by the owner (REST or Telegram) and audited. Matching: event type (`*`, exact, `prefix.*`), minimum priority, field conditions (`equals`, `contains`, `gte`, `lte`, `payload.<key>`), optional cooldown.
- Default with no matching rule: priority >= `notify_min_priority` (default `high`) notifies; everything else goes to a digest (flushed at 10 items or 12 h, configurable).
- Notifications obey kill switch, quiet hours and the hourly budget. They are **deferred, never dropped**. `critical` may break quiet hours only if the owner enables `critical_breaks_quiet`.
- Tool actions run through `run_tool` as autonomous subject `rule:<id>`: at the default autonomy level L1 an approval request is sent; only the owner can approve; an approval is single-use and bound to the exact arguments. Raise autonomy with `/autonomy rule:<id> 2` (read-only/reversible only). Never-autonomous tags (send, destructive, deployment...) stay blocked.

## Monitors (read-only, owner-authorized)
- **file**: folder must be under `JARVIS_MONITOR_FILE_ROOTS` (or `<data_dir>/monitored`); metadata only; symlinks leaving the root are ignored; first run records a baseline.
- **app**: public http(s) URL only (SSRF-safe); `app.down` after 2 consecutive failures, `app.recovered` once.
- **email**: `gmail.search` under subject `monitor:<name>`; paused (no approval spam) until autonomy L2; respects `/privacy`.
- Lifecycle: lease, exponential backoff, auto-disable after 5 failures (event `monitor.disabled`), manual resume.

## Recovery
Each tick first requeues events whose lease expired (`processing` with a dead worker) and clears stale monitor leases. Failed deliveries retry with backoff (30 s * 2^n, max 1 h) and become `dead` after `max_attempts` (default 5), which raises an insight. Events older than 14 days in a final state are pruned.

## Interfaces
REST (owner auth): `/events/ingest`, `/events`, `/events/status`, `/events/process`, `/events/insights`, `/events/settings`, `/events/rules*`, `/events/monitors*`. Telegram: `/events`, `/rules`, `/monitor`.

## Limits
Polling only (cron tick cadence); not real-time. Live Telegram/Gmail/Mongo paths are unverified.
