# Planning, specialist agents and learning (Phase 7)

## Talking to ARIA in Telegram
- Natural: "research binary search, then calculate 12*12 and multiply that by 2". If **every** part is something ARIA can plan (two or more steps), it replies with the plan and sends Approve/Deny buttons. Ordinary questions ("What is binary search?", "explain recursion and then give an example") are **not** intercepted and go to the normal assistant.
- Explicit: `/plan <goal>` (also explains what it can't plan), `/agents`, `/trace <task id>`, `/tasks`, `/lessons`.
- Corrections: "that was wrong: <fix>" (after a plan) or `/lessons correct <text>`. These are stored as *your statement, unverified*; they appear in `/lessons` and never become facts.
- Longer tasks (3+ steps, autonomy allowing) report each step as it finishes. Failures are explained in plain language with what did work; internals and stack traces are never shown.

## How a goal becomes work
1. `split_goal` separates sub-goals ("then", `;`, numbered lines, "and" before a known verb).
2. Each sub-goal is planned by rules: research/look up/explain, compare A and B, calculate, chained arithmetic ("multiply that by 3"), memory list, check email, calendar, or `use tool <name> with {json}`. Unplannable parts are reported, never guessed.
3. Steps get ids and `depends_on` only when a step consumes an earlier result (`{{s1.answer}}`); "then" fixes order, not dependency.
4. `validate_plan`: unique ids, dependencies earlier in the list (so no cycles), tools exist, no triple repeat, size limit.
5. `AgentOrchestrator.prepare_goal` assigns each step to the specialist whose allowlist contains the tool (handoffs recorded). A tool no agent owns is refused. Per-agent step limits apply.
6. Approval: at the default autonomy (L1) the whole plan needs your Approve; each step then still runs under its own agent's policy (`agent:<name>`), and medium/high-risk tools ask separately. A plan approval never raises any agent's autonomy.

## Execution and verification
`TaskRunner.run`: each step is verified against its expectation (found / has source / solved / non-empty). A failed check retries at most twice with alternative arguments. A step that still fails is marked failed; its dependents are skipped, independent steps continue; the task ends `done`, `partial` or `failed`. Kill switch, step limit, time budget and loop detection stop runaway work. A Critic line states whether results cite sources or are computed values.

## Learning (no model training)
Only **verified** step outcomes teach: arguments that passed after a retry are preferred next time; a tool+arguments that failed twice with no success gets a visible warning in later plans. Owner corrections are unverified notes. Everything is in the local store (`wf:*` keys); nothing is uploaded.

## Limits
Rule-based planning; sequential execution; learning is per exact tool+arguments; no LLM-assisted planning. See KI-019..KI-022.
