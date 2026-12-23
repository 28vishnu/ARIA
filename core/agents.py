"""Specialist agents = workflows over tools and knowledge (not LLM personas), run by the existing task store/runner.

Each agent has a manifest: role, allowed tools, knowledge domains, budgets (steps / seconds / tool calls) and its own autonomy
subject ``agent:<name>`` (default L1). Routing is deterministic (rules by intent keywords). Typed handoffs are recorded on the task.
At L1 the owner sees the plan and approves before anything runs; scopes are enforced twice (agent allowlist here, then policy in
run_tool); a Critic checks that results cite sources; bounded self-correction (max 2) and runaway/loop detection live in TaskRunner.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from core.approvals import ApprovalGate
from core.governance import Governance
from core.planner import plan_goal, suggest_tools, validate_plan
from core.tasks import TaskRunner, plan_for
from core.tool_registry import REGISTRY


@dataclass(frozen=True)
class Agent:
    name: str
    role: str
    tools: tuple
    domains: tuple = ()
    max_steps: int = 6
    max_seconds: int = 60
    escalation: str = "Ask the owner."
    keywords: tuple = ()


AGENTS: dict[str, Agent] = {a.name: a for a in (
    Agent("researcher", "Looks things up in the knowledge base and compares topics", ("knowledge.lookup", "math.solve"),
          ("*",), keywords=("research", "find out", "look up", "compare", "summarize", "summarise", "learn about")),
    Agent("tutor", "Explains step by step and quizzes from the knowledge base", ("knowledge.lookup",), ("*",),
          keywords=("teach", "quiz", "practice", "explain step")),
    Agent("coder", "Reviews and explains code, snippets, scaffolds (never executes on render-free)", ("knowledge.lookup",),
          ("computer_science",), keywords=("review code", "write code", "snippet", "scaffold", "refactor")),
    Agent("debugger", "Analyses stack traces and logs against the error knowledge base", ("knowledge.lookup",),
          ("computer_science",), keywords=("stack trace", "traceback", "exception", "error log", "debug")),
    Agent("security_analyst", "Public vulnerability research only (bound by the OSINT rules)", ("osint.cve", "knowledge.lookup"),
          ("cybersecurity",), keywords=("cve", "vulnerability", "vulnerabilities", "security advisory", "kev")),
    Agent("planner", "Breaks goals into reminders and tasks", ("memory.list",), (), keywords=("plan my", "schedule", "project plan")),
    Agent("productivity", "Read-only email, calendar and briefing helper", ("gmail.search", "calendar.events", "drive.files", "memory.list"),
          (), keywords=("my email", "my emails", "inbox", "my calendar", "my schedule", "what's on today", "briefing")),
    Agent("device_operator", "Operates approved devices through the device hub (simulated first)", ("device.read", "device.command"),
          (), keywords=("turn on", "turn off", "set the", "device", "robot")),
    Agent("librarian", "Answers from the knowledge base and cites sources", ("knowledge.lookup",), ("*",),
          keywords=("what is", "who is", "define", "tell me about")),
    Agent("critic", "Checks other agents' results against their sources", (), (), keywords=()),
)}


def route(goal: str) -> str:
    g = goal.lower()
    for a in AGENTS.values():
        if any(k in g for k in a.keywords):
            return a.name
    return "librarian"


def critic_review(task: dict) -> str:
    """Verify each result cites a source or states a computed answer; flag anything unsupported."""
    results = [r for r in task.get("results", []) if not r["text"].startswith("Skipped:")]
    if not results:
        return "Critic: nothing to verify."
    unsupported = [r["label"] for r in results if "Source:" not in r["text"] and not re.search(r"\d", r["text"])]
    cited = sum(1 for r in results if "Source:" in r["text"])
    if unsupported:
        return f"Critic: {len(unsupported)} result(s) have no source or computed value: {', '.join(unsupported)}. Treat them as unverified."
    return f"Critic: {cited} of {len(results)} result(s) cite a source; the rest are computed values. No unsupported claims found."


class AgentOrchestrator:
    def __init__(self, store, runner: TaskRunner | None = None) -> None:
        self.store, self.runner = store, runner or TaskRunner(store)
        self.gov, self.gate = Governance(store), ApprovalGate(store)

    def prepare(self, chat_id: str, goal: str, agent_name: str | None = None) -> tuple[dict | None, str]:
        name = agent_name or route(goal)
        agent = AGENTS.get(name)
        if agent is None or name == "critic":
            return None, "Unknown agent."
        steps = plan_for(goal)
        if not steps:
            return None, f"The {name} agent can't turn that into a plan yet. Try: research <topic>, compare <A> and <B>, calculate <expression>."
        bad = [s["tool"] for s in steps if s["tool"] not in agent.tools]
        if bad:
            # typed handoff: let a specialist that owns those tools take over, otherwise refuse
            owner = next((a.name for a in AGENTS.values() if all(t in a.tools for t in bad)), None)
            if owner is None:
                return None, f"The {name} agent isn't allowed to use {', '.join(bad)}."
            name, agent = owner, AGENTS[owner]
        if len(steps) > agent.max_steps:
            return None, f"That plan has {len(steps)} steps, above the {agent.name} agent's limit of {agent.max_steps}."
        sigs = [s["tool"] + str(sorted(s["args"].items())) for s in steps]
        if any(sigs.count(x) >= 3 for x in sigs):
            return None, "Plan rejected: it repeats the same call three times (runaway guard)."
        t = self.runner.create(chat_id, goal, steps=steps, subject=f"agent:{name}", initiator="autonomous")
        t["agent"], t["step_limit"] = name, agent.max_steps
        t["deadline"] = self.runner._clock() + agent.max_seconds
        t["handoffs"] = [{"from": "orchestrator", "to": name, "reason": f"routed by rules: {goal[:60]}"}]
        if name != (agent_name or route(goal)):
            t["handoffs"].insert(0, {"from": agent_name or route(goal), "to": name, "reason": "tool scope"})
        self.runner._save(t)
        return t, ""

    def pick_agent(self, step: dict) -> str | None:
        """The specialist allowed to run this step's tool (prefer the one the sub-goal routes to)."""
        owners = [a.name for a in AGENTS.values() if a.name != "critic" and step["tool"] in a.tools]
        pref = route(step.get("sub", ""))
        return pref if pref in owners else (owners[0] if owners else None)

    def prepare_goal(self, chat_id: str, goal: str) -> tuple[dict | None, str]:
        """Multi-step, multi-agent plan with dependencies. Refuses (never guesses) what it cannot plan."""
        res = plan_goal(goal, self.store)
        if not res.steps:
            hint = suggest_tools(goal)
            return None, ("I couldn't turn that into steps I can run safely. I can research or look up topics, compare, "
                          "calculate, check email/calendar, or run a named tool (\"use tool <name> with {json}\")."
                          + (f" Tools that look related: {', '.join(hint)}." if hint else ""))
        if res.unplanned:
            return None, ("I can plan part of that, but not: " + "; ".join(f"“{u}”" for u in res.unplanned)
                          + ". Rephrase those parts, or run them separately.")
        problem = validate_plan(res.steps, REGISTRY)
        if problem:
            return None, f"Plan rejected: {problem}."
        for st in res.steps:
            name = self.pick_agent(st)
            if name is None:
                return None, f"No specialist agent is allowed to use {st['tool']}, so I won't run it."
            st["agent"] = name
        per: dict[str, int] = {}
        for st in res.steps:
            per[st["agent"]] = per.get(st["agent"], 0) + 1
            if per[st["agent"]] > AGENTS[st["agent"]].max_steps:
                return None, f"That needs more than {AGENTS[st['agent']].max_steps} steps from the {st['agent']} agent."
        t = self.runner.create(chat_id, goal, steps=res.steps, subject="agent:orchestrator", initiator="autonomous")
        agents = sorted(per)
        t.update({"dag": True, "agent": "orchestrator", "agents": agents, "notes": res.notes,
                  "step_limit": min(24, len(res.steps) * 3),
                  "deadline": self.runner._clock() + min(180, sum(AGENTS[a].max_seconds for a in agents)),
                  "handoffs": [{"from": "orchestrator", "to": a, "reason": f"{per[a]} step(s)"} for a in agents]})
        self.runner._save(t)
        return t, ""

    def plan_text(self, t: dict) -> str:
        if t.get("dag"):
            lines = []
            for i, st in enumerate(t["steps"], 1):
                tool = REGISTRY.get(st["tool"])
                dep = f" (after {', '.join(st['depends_on'])})" if st.get("depends_on") else ""
                ask = " ⚠ asks you separately" if tool is not None and tool.risk != "read" else ""
                warn = f" ⚠ {st['warning']}" if st.get("warning") else ""
                lines.append(f"{i}. [{st['agent']}] {st['label']}{dep}{ask}{warn}")
            return (f"Plan {t['id']}: {len(t['steps'])} step(s) across {', '.join(t['agents'])}:\n" + "\n".join(lines)
                    + ("\n" + "\n".join(t["notes"]) if t.get("notes") else ""))
        return f"Agent {t['agent']} plans {len(t['steps'])} step(s):\n" + "\n".join(f"{i}. {s['label']} [{s['tool']}]" for i, s in enumerate(t["steps"], 1))

    async def start(self, t: dict, progress=None) -> tuple[str, str]:
        """Returns (state, text). At L1 the plan itself needs your approval; at L2+ read-only plans run directly."""
        level = self.gov.level(f"agent:{t['agent']}")
        if level >= 2:
            done = await self.runner.run(t["id"], progress=progress)
            return "done", self.final_text(done)
        aid = self.gate.create(t["chat_id"], "agent.plan", self.plan_text(t), {"task_id": t["id"]}, task_id=t["id"])
        t["status"], t["approval_id"] = "awaiting_approval", aid
        self.runner._save(t)
        return "approval", aid

    def _dag_text(self, t: dict) -> str:
        total = len(t["steps"])
        ok = sum(1 for v in t.get("step_status", {}).values() if v == "ok")
        lead = {"done": f"Done: all {total} step(s) finished.",
                "partial": f"I finished {ok} of {total} steps. The rest couldn't be completed, so treat the answer as partial.",
                "failed": "I couldn't complete any of the steps.",
                "stopped": "I stopped because the kill switch was engaged.",
                "cancelled": "Cancelled."}.get(t["status"], f"Status: {t['status']}.")
        lines = [lead]
        for i, r in enumerate(t["results"], 1):
            lines.append(f"{i}. {r['label']}\n{r['text']}")
        if t.get("errors"):
            lines.append("What didn't work:\n" + "\n".join(f"• {e}" for e in t["errors"][:5]))
        if t.get("error") and t["status"] in ("stopped", "failed"):
            lines.append(f"Reason: {t['error']}")
        lines.append(critic_review(t))
        lines.append(f"(task {t['id']}; /trace {t['id']} shows every step)")
        return "\n\n".join(lines)

    def final_text(self, t: dict) -> str:
        if t.get("dag"):
            return self._dag_text(t)
        return self.runner.summary(t) + "\n\n" + critic_review(t) + (
            "\nHandoffs: " + "; ".join(f"{h['from']}->{h['to']}" for h in t.get("handoffs", [])) if t.get("handoffs") else "")

    def trace(self, chat_id: str, tid: str) -> str:
        t = self.runner.get(tid)
        if not t or t["chat_id"] != str(chat_id):
            return "I couldn't find that task."
        rows = [r for r in self.store.query("SELECT action, detail FROM audit_log ORDER BY id DESC LIMIT 400") if tid in (r["detail"] or "")]
        lines = [f"Trace for task {tid} (agent {t.get('agent', '-')}, status {t['status']}):"]
        lines += [f"handoff: {h['from']} -> {h['to']} ({h['reason']})" for h in t.get("handoffs", [])]
        lines += [f"step {i}: {s['label']} [{s['tool']}]" for i, s in enumerate(t["steps"], 1)]
        lines += [f"audit: {r['action']} {r['detail'][:70]}" for r in reversed(rows)][:12]
        return "\n".join(lines)
