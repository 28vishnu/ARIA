# Tool ecosystem

One registry (`core/tool_registry.py`), one execution path (`core/tool_runner.run_tool`). Each tool is a manifest: name,
description, input JSON schema, risk tier, tags, scopes, timeout, profiles and required env var names. `/tools` shows what
is on/off and why; `/tools enable|disable <name>` (owner, audited). Tools run only after: availability, schema validation,
policy (`core/governance.py`), approval when required, timeout, audit.

| Source | How | Default risk | Notes |
|---|---|---|---|
| Built-in | knowledge.lookup, math.solve, memory.list, osint.cve, sandbox.run_tests (local-full) | read / high | read-only except the sandbox |
| Google / GitHub | gmail.search, calendar.events, drive.files, github.repos/issues | read | GET-only clients, no write endpoint exists |
| Declarative HTTP | `data/tools/*.json` (`{"tools":[{"name","url":"https://x/{id}","method","header_env":{"Authorization":"ENV_NAME"}}]}`) | medium (GET) / high (others) | secrets only via env names; SSRF guard; needs JARVIS_ENABLE_WEB=1 |
| OpenAPI | `core/tool_adapters.import_openapi(spec, base_url, prefix)` | **high** | GET imported enabled (each call approved); POST/PUT/PATCH/DELETE imported **disabled** until `/tools enable <name>` |
| MCP client | allowlist `JARVIS_MCP_SERVERS=name=https://host/rpc,...` (HTTP/JSON-RPC; stdio is NOT implemented) | high | output is untrusted data, scanned for injection phrases |
| Webhooks in | `POST /webhooks/<name>`, secret `JARVIS_WEBHOOK_SECRET_<NAME>`, headers `X-Jarvis-Timestamp`, `X-Jarvis-Signature: sha256=HMAC(ts + "." + body)` | notify only | 5-minute window, single-use signature, payload is data |
| Plugins | `plugins_local/<name>/{manifest.json,plugin.py}`, local-full only, pinned SHA-256, `/plugins approve` then `/plugins load` | at least medium | never installed from the internet; plugin tools stay policy-gated |

## Prompt-injection defense
Tool output, MCP results, webhook bodies and repository text are DATA: they are wrapped as `untrusted`, size-capped, scanned for
instruction-like phrases (shown as a warning) and can never change policy, permissions, autonomy levels or approvals, because
those only change through owner commands in Telegram.

## Status
Legacy `actions/` (ActionManager) and the older plugin manager are untouched and keep working; they are **not yet migrated** into
the registry (PARTIAL). MCP stdio and outbound signed webhooks are not implemented.
