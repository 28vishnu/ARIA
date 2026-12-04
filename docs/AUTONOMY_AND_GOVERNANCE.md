# Autonomy and governance

Everything JARVIS can do on its own is bounded by one policy engine (`core/governance.py`), one approval gate
(`core/approvals.py`) and one execution path (`core/tool_runner.py`). No agent, tool, plugin, learned rule or tool output can
skip them: tools only execute inside `run_tool`, which checks availability, validates input, asks the policy, waits for approval
when required, enforces a timeout and writes the audit log.

## Autonomy levels (per agent, tool or workflow; default L1)
| Level | Meaning |
|---|---|
| L0 | Observe and notify only. Autonomous actions are denied except notifications (which respect quiet hours). |
| L1 | Suggest: every autonomous action needs your explicit yes/no (inline Approve/Deny). Default for everything. |
| L2 | Act within a pre-approved policy: read-only actions and reversible low-risk actions only. |
| L3 | Bounded writes within policy: never destructive, never deployment, never sending communications. |
Raise a level only with `/autonomy <name> <0-3>` (owner only, audited). Check with `/autonomy`.

## Risk tiers
read, low, medium, high, forbidden. `forbidden` never runs. Tags `destructive`, `deployment`, `send`, `actuator`, `write_external`
never run autonomously and always need your approval even when you ask for them. Google and GitHub tools are read-only by
construction (GET only, allowlisted hosts, no write endpoints exist in the code).

## Limits
Per-risk daily quotas (`JARVIS_DAILY_QUOTA_<RISK>`) and per-minute rate limits (`JARVIS_RATE_PER_MIN_<RISK>`), daily budgets for
LLM calls (`JARVIS_LLM_DAILY_BUDGET`), named budgets such as learning (`JARVIS_<NAME>_DAILY_BUDGET`), quiet hours
(`JARVIS_QUIET_HOURS` or `/briefing quiet 22:00-07:00`, timezone `JARVIS_TIMEZONE`) and a notification limit
(`JARVIS_NOTIFY_PER_HOUR`).

## Approval gate
Created only by the policy ("approve" outcome). Telegram message with inline Approve/Deny buttons; only the owner can decide;
requests expire after 10 minutes; a decision is single-use and bound to the exact tool and arguments (a changed argument is
refused). Every create/approve/deny/expire/non-owner attempt is audited.

## Kill switch
`/stop` halts running tasks, agents and queues; `/estop` additionally blocks all device commands and simulations. It is stored
persistently (survives restarts) and only `/resume` from the owner clears it. Task runners check it before every step.

## Audit log
Append-only `audit_log` table (no update or delete API). Autonomous decisions, refusals, approvals, tool runs (arguments with
secrets redacted), kill-switch changes, autonomy changes and OSINT queries are recorded.

## Status
Implemented and exercised by hand; automated tests for this document's claims are in the critical test pack
(`tests/test_critical.py`). See FINAL_STATUS.md for the honest per-capability status.
