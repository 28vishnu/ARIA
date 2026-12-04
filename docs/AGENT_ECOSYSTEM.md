# Agent ecosystem

Agents are **workflows over tools and knowledge**, not LLM personas. `core/agents.py` defines manifests (role, allowed tools,
domains, step/time budgets) for: researcher, tutor, coder, debugger, security_analyst (public vulnerability research only),
planner, productivity (read-only email/calendar), device_operator (X4), librarian and critic.

* **Routing:** deterministic keyword rules; unknown goals go to the librarian. `/agents` lists them with their autonomy level.
* **Scopes:** an agent may only plan tools on its allowlist (a typed handoff moves the task to an agent that owns the tool, or it is
  refused); then the policy engine still checks every call (subject `agent:<name>`, default L1).
* **Plans before execution:** at L1 you see the plan and approve it with buttons; an approved plan counts as your yes for its
  read/low steps, while medium/high-risk and dangerous steps ask again. At L2+ (`/autonomy agent:researcher 2`) read-only plans run directly.
* **Critic:** after a run, checks each result cites a source or states a computed value and flags anything unsupported.
* **Self-correction:** at most 2 retries per step (alternative arguments), a step limit, a time budget and loop detection
  (the same call more than 3 times stops the task).
* **Trace:** `/trace <task id>` shows handoffs, steps and the matching audit rows.
* **Status:** the older `brain/agents/coordinator.py` and `TaskPlanner` are NOT wired in (PARTIAL: the new orchestrator replaces
  their role; they remain untouched and unused).
