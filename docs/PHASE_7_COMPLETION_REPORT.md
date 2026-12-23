# ARIA Phase 7 — Autonomous Intelligence and Agents

**Status: IMPLEMENTED and locally verified. Awaiting owner review. Phase 8 NOT started.**
Local/mocked verification only (Linux, Python 3.12.3). **No live Telegram test was run.** Reports for earlier phases: `docs/PHASE_5_COMPLETION_REPORT.md`, `docs/PHASE_6_COMPLETION_REPORT.md`.

## 1. Inspection summary
| Capability | Already existed | Missing | Action |
|---|---|---|---|
| Task store/runner, verification, retries, approvals, kill switch | `core/tasks.py` (linear), `core/approvals.py`, `core/governance.py` | Dependencies, partial results, progress, per-step agent | Extended `TaskRunner` (legacy linear behavior preserved) |
| Specialist agents | `core/agents.py` manifests, routing, critic, single-agent plans | Multi-agent plans, handoffs per step | `prepare_goal` + per-step subject |
| Planner | 4 regex patterns, one sub-goal | Decomposition, dependency graph, binding, validation | New `core/planner.py` |
| Learning | none | Learning from outcomes, corrections | New `core/workflow_learning.py` |
| Telegram access | `/agent`, `/task` | Natural compound requests, progress, corrections, graceful failures | `/plan`, `/lessons`, natural-language hook |

## 2. Requirements implemented
Goal understanding and decomposition; planning and dependency management; specialist agents (allowlist-enforced, per-step autonomy); universal tool orchestration (`use tool <name> with {json}` over any registered tool, still gated); multi-step execution with progress; outcome validation with bounded retries; learning from verified outcomes; approval for sensitive operations. Telegram conversational access for all of it. Details: `docs/PLANNING_AND_AGENTS.md`.

## 3. Existing files modified
core/tasks.py; core/agents.py; brain/telegram/local_router.py (HELP text, `/plan`, `/lessons`, goal hook); docs/PHASE_STATUS.md; docs/VERIFICATION_MATRIX.md; docs/KNOWN_ISSUES.md; JARVIS_CONTEXT.md; PHASE_COMPLETION_REPORT.md (now Phase 7).

## 4. New files
core/planner.py; core/workflow_learning.py; tests/test_phase7_planning_agents.py; docs/PLANNING_AND_AGENTS.md; docs/PHASE_6_COMPLETION_REPORT.md.

## 5. Files deleted
None.

## 6. Preserved
All Phase 1-6 behavior, `/agent` and `/task` unchanged (existing tests pass untouched), governance/approvals/tool runner semantics, databases, configuration, applicationId, routes (no route added or changed). Your three data files are byte-identical to your upload.

## 7. Tests (real output)
- Phase 6 baseline: `852 passed, 1 skipped`.
- Focused: `tests/test_phase7_planning_agents.py` -> `31 passed`.
- Full suite, `python -m pytest -q -rs`: `883 passed, 1 skipped, 0 failed`. Skipped: `tests/test_phase4_llm_and_brain.py:197` (live provider keys). No failing tests.
- **Telegram test levels:** *router* (real `LocalRouter` + store), *protocol* (real `main._process_task_impl` and `main._process_callback` with an in-memory replacement for `api.telegram.org`: plan -> inline Approve/Deny -> tap -> result; non-owner tap refused; button single-use). *Live Telegram: NOT RUN* (no bot token/webhook in this environment).

## 8. Behavior changes to note
- A compound request in which every part is plannable (>=2 steps) is now handled by the planner instead of the general assistant. Single questions and partly-plannable sentences are untouched.
- `TaskRunner.run` has a new optional `progress` argument; tasks created with `dag` continue past failed steps. Legacy tasks stop at the first failure exactly as before.
- Task status `partial` is new (shown as "Task partly finished" / conversational text).

## 9. Unverified
Live Telegram (delivery, buttons, progress messages in a real chat); a real knowledge pack (the sandbox has none installed, so tests use a stand-in `knowledge.lookup`; `math.solve` is real); Gmail/Calendar steps (planned and validated, not executed); LLM-assisted planning (not built); parallel execution (not built); Windows.

## 10. Setup / environment
No new environment variables. To let a plan run without a button tap, raise autonomy deliberately, e.g. `/autonomy agent:orchestrator 2` and `/autonomy agent:researcher 2` (each step still runs under its own agent's level).

## 11. Migration / rollback
Additive: new local-store keys (`wf:*`, `last_task:*`) and new task fields (`dag`, `outputs`, `step_status`, `step_log`, `errors`) on new tasks only. Rollback: deploy the Phase 6 ZIP; old tasks and keys are ignored.
