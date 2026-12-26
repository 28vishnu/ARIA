"""Persistent task store + supervised runner (R6): plan -> run steps -> verify -> bounded self-correction.

* Deterministic rule planner (no LLM). Steps are tool calls; every call goes through core/tool_runner.
* Step limit (default 8), result verification against expectations (found / has_source / contains / nonempty),
  at most 2 self-correction retries per step (using the step's alternative args), then the task fails honestly.
* Sensitive steps wait for the owner's inline Approve/Deny; the task resumes after approval.
* The kill switch (/stop, /estop) halts running tasks at the next step boundary. Tasks persist in kv_state.
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import time
from typing import Any

from core.governance import Governance
from core.tool_registry import REGISTRY
from core.tool_runner import RunResult, ToolContext, run_tool

logger = logging.getLogger("aria")
STEP_LIMIT = 8
MAX_RETRIES = 2
MAX_TASKS = 50


def plan_for(goal: str) -> list[dict]:
    g = goal.strip()
    m = re.match(r"(?:research|find out about|look up|summari[sz]e|explain|learn about)\s+(.+)", g, re.I)
    if m:
        topic = m.group(1).strip(" ?.")
        alts = [{"query": " ".join(topic.split()[-2:])}] if len(topic.split()) > 2 else []
        return [{"label": f"Look up “{topic}” in the knowledge base", "tool": "knowledge.lookup",
                 "args": {"query": topic}, "alt_args": alts,
                 "expect": [{"kind": "key_true", "key": "found"}, {"kind": "has_source"}]}]
    m = re.match(r"compare\s+(.+?)\s+(?:and|with|vs\.?|versus)\s+(.+)", g, re.I)
    if m:
        return [{"label": f"Look up “{t.strip(' ?.')}”", "tool": "knowledge.lookup", "args": {"query": t.strip(" ?.")},
                 "alt_args": [], "expect": [{"kind": "key_true", "key": "found"}, {"kind": "has_source"}]}
                for t in m.groups()]
    m = re.match(r"(?:calculate|compute|solve|work out)\s+(.+)", g, re.I)
    if m:
        return [{"label": "Calculate", "tool": "math.solve", "args": {"expression": m.group(1).strip()},
                 "alt_args": [], "expect": [{"kind": "key_true", "key": "solved"}]}]
    if re.match(r"(?:what (?:have|did) you (?:saved|remembered)|list my memor)", g, re.I):
        return [{"label": "List saved memory", "tool": "memory.list", "args": {}, "alt_args": [],
                 "expect": [{"kind": "nonempty"}]}]
    return []


def verify(expect: list[dict], output: Any) -> str | None:
    """None if all expectations hold, else a short reason (the Critic/Verifier step)."""
    data = output if isinstance(output, dict) else {}
    for e in expect or []:
        k = e.get("kind")
        if k == "nonempty" and not output:
            return "the result was empty"
        if k == "key_true" and not data.get(e["key"]):
            return f"expected “{e['key']}” but the tool reported it was not satisfied: {data.get('reason', 'no detail')}"
        if k == "has_source" and not (data.get("source") or data.get("url")):
            return "the result has no source to check it against"
        if k == "contains" and e.get("value", "").lower() not in json.dumps(output, default=str).lower():
            return f"the result doesn't mention {e.get('value')!r}"
    return None


def render(step: dict, output: Any) -> str:
    if isinstance(output, dict) and output.get("title"):
        pts = "\n".join(f"• {p}" for p in output.get("points", [])[:3])
        return (f"{output['title']}: {output.get('definition', '')}\n{pts}\nSource: {output.get('source', '')} "
                f"({output.get('license', '')}), confidence {output.get('confidence', '?')}").strip()
    if isinstance(output, dict) and "device" in output and "predicted" in output:
        return (f"{output['device']} {output['command']}: {'verified' if output.get('verified') else 'NOT verified'}; "
                f"state now {output.get('actual')}" + (f" ({output['reason']})" if output.get("reason") else ""))
    if isinstance(output, dict) and "state" in output and "device" in output:
        return f"{output['device']}: {output['state']}"
    if isinstance(output, dict) and "ran" in output:
        return (f"{output.get('command', 'run')}: {'PASSED' if output.get('ok') else 'did not pass'}"
                + (f" ({output['reason']})" if output.get("reason") else "") + f"\n{str(output.get('output', ''))[-600:]}").strip()
    if isinstance(output, dict) and "answer" in output:
        return str(output["answer"])
    return (output if isinstance(output, str) else json.dumps(output, default=str, ensure_ascii=False))[:500]


class TaskRunner:
    def __init__(self, store: Any, registry=REGISTRY, clock=time.time) -> None:
        self.store, self.registry, self._clock = store, registry, clock

    # ---- persistence
    def _save(self, t: dict) -> None:
        t["updated"] = self._clock()
        self.store.kv_set(f"task:{t['id']}", t)

    def get(self, tid: str) -> dict | None:
        return self.store.kv_get(f"task:{tid}")

    def list(self, chat_id: str, limit: int = 8) -> list[dict]:
        ids = self.store.kv_get("task:index") or []
        out = [self.get(i) for i in ids]
        return [t for t in out if t and t["chat_id"] == str(chat_id)][-limit:]

    def create(self, chat_id: str, goal: str, steps: list[dict] | None = None, subject: str = "owner",
               initiator: str = "user") -> dict | None:
        steps = steps if steps is not None else plan_for(goal)
        if not steps:
            return None
        t = {"id": secrets.token_hex(3), "chat_id": str(chat_id), "goal": goal[:200], "steps": steps, "i": 0,
             "status": "pending", "results": [], "retries": 0, "approval_id": "", "error": "", "subject": subject,
             "initiator": initiator, "created": self._clock(), "step_limit": STEP_LIMIT}
        ids = (self.store.kv_get("task:index") or [])[-(MAX_TASKS - 1):] + [t["id"]]
        self.store.kv_set("task:index", ids)
        self._save(t)
        Governance(self.store).audit(subject, "task:created", f"id={t['id']} steps={len(steps)}")
        return t

    # ---- execution
    @staticmethod
    def _slim(output: Any) -> dict:
        """Keep only small scalar fields of a step output for later {{sN.key}} binding."""
        if not isinstance(output, dict):
            return {"value": str(output)[:300]} if isinstance(output, (str, int, float)) else {}
        return {k: (v[:300] if isinstance(v, str) else v) for k, v in output.items() if isinstance(v, (str, int, float, bool))}

    async def _say(self, progress: Any, text: str) -> None:
        if progress is not None:
            try:
                await progress(text)
            except Exception:
                logger.debug("[Tasks] progress callback failed", exc_info=True)

    async def run(self, tid: str, approval_id: str = "", progress: Any = None) -> dict:
        """Run (or resume) a task. Plans with ``dag`` set continue past a failed step: its dependents are skipped,
        independent steps still run, and the result is ``done`` / ``partial`` / ``failed`` honestly."""
        from core.planner import resolve_args

        t = self.get(tid)
        gov = Governance(self.store)
        if t is None or t["status"] in ("done", "failed", "partial", "stopped", "cancelled"):
            return t or {}
        t["status"] = "running"
        dag = bool(t.get("dag"))
        t.setdefault("outputs", {})
        t.setdefault("step_status", {})
        t.setdefault("step_log", [])
        t.setdefault("errors", [])
        total = len(t["steps"])
        steps_run = 0
        while t["i"] < len(t["steps"]):
            if gov.kill_state():
                t["status"], t["error"] = "stopped", "stopped by the kill switch"
                break
            if steps_run >= t["step_limit"]:
                t["status"], t["error"] = "failed", f"step limit of {t['step_limit']} reached"
                break
            if t.get("deadline") and self._clock() > t["deadline"]:
                t["status"], t["error"] = "failed", "time budget exceeded"
                break
            step = t["steps"][t["i"]]
            sid = step.get("id") or str(t["i"])
            bad = [d for d in step.get("depends_on", []) if t["step_status"].get(d) != "ok"]
            if bad:
                t["step_status"][sid] = "skipped"
                t["results"].append({"label": step["label"], "text": f"Skipped: it needs {', '.join(bad)}, which didn't succeed."})
                t["step_log"].append({"id": sid, "tool": step["tool"], "args": step["args"], "status": "skipped"})
                t["i"] += 1
                t["retries"] = 0
                await self._say(progress, f"Step {t['i']}/{total} skipped: {step['label']}")
                continue
            sig = step["tool"] + json.dumps(step["args"], sort_keys=True, default=str)
            t.setdefault("sigs", []).append(sig)
            if t["sigs"].count(sig) > 3 and t["retries"] == 0:        # runaway/loop detection
                t["status"], t["error"] = "failed", "loop detected: the same call kept repeating"
                break
            args = step["args"] if t["retries"] == 0 else (step["alt_args"][t["retries"] - 1]
                                                           if t["retries"] <= len(step["alt_args"]) else step["args"])
            try:
                call_args = resolve_args(args, t["outputs"])
            except KeyError as exc:
                t["step_status"][sid] = "failed"
                t["errors"].append(f"{step['label']}: the earlier result it needs ({exc.args[0]}) wasn't available")
                t["step_log"].append({"id": sid, "tool": step["tool"], "args": step["args"], "status": "failed",
                                      "reason": "missing input from an earlier step"})
                t["i"] += 1
                t["retries"] = 0
                continue
            # An owner-approved plan counts as the owner's yes for its read/low steps; medium/high risk and dangerous
            # tags (decide() still returns "approve" for the "user" initiator) get their own approval.
            subject = f"agent:{step['agent']}" if step.get("agent") else t["subject"]
            ctx = ToolContext(self.store, t["chat_id"], "user" if t.get("plan_approved") else t["initiator"], subject,
                              approval_id=approval_id)
            approval_id = ""
            res: RunResult = await run_tool(step["tool"], call_args, ctx, self.registry)
            steps_run += 1
            if res.status == "needs_approval":
                t["status"], t["approval_id"] = "awaiting_approval", res.approval_id
                t["error"] = ""
                break
            failure = None
            if res.status != "ok":
                failure = f"{res.status}: {res.reason}"
            elif isinstance(res.output, dict) and res.output.get("needs_second_confirmation"):
                step["args"] = {**step["args"], "second_confirm": True}      # the next pass asks for a SEPARATE approval
                t["results"].append({"label": step["label"] + " (first confirmation done)",
                                     "text": "A second, separate confirmation is required for this device class."})
                continue
            else:
                problem = verify(step.get("expect", []), res.output)
                if problem:
                    if t["retries"] < MAX_RETRIES and t["retries"] < len(step.get("alt_args", [])):
                        t["retries"] += 1                  # bounded self-correction with alternative arguments
                        gov.audit(t["subject"], "task:retry", f"id={t['id']} step={t['i']} {problem[:80]}")
                        continue
                    failure = problem
            if failure is not None:
                t["step_status"][sid] = "failed"
                t["step_log"].append({"id": sid, "tool": step["tool"], "args": step["args"], "status": "failed", "reason": failure})
                if dag:
                    t["errors"].append(f"{step['label']}: {failure}")
                    t["i"] += 1
                    t["retries"] = 0
                    await self._say(progress, f"Step {t['i']}/{total} didn't work: {step['label']} ({failure[:80]})")
                    continue
                t["status"], t["error"] = "failed", f"{step['label']}: {failure}"
                break
            t["results"].append({"label": step["label"], "text": render(step, res.output)})
            t["outputs"][sid] = self._slim(res.output)
            t["step_status"][sid] = "ok"
            t["step_log"].append({"id": sid, "tool": step["tool"], "args": step["args"], "final_args": args,
                                  "retries": t["retries"], "status": "ok"})
            t["i"] += 1
            t["retries"] = 0
            await self._say(progress, f"Step {t['i']}/{total} done: {step['label']}")
        else:
            if dag:
                ok = sum(1 for v in t["step_status"].values() if v == "ok")
                t["status"] = "done" if ok == total else ("partial" if ok else "failed")
                if t["status"] == "failed":
                    t["error"] = "none of the steps could be completed"
            else:
                t["status"] = "done"
        if t["status"] in ("done", "partial", "failed"):
            try:
                from core.workflow_learning import WorkflowLearning

                WorkflowLearning(self.store, self._clock).record_task(t)
            except Exception:
                logger.exception("[Tasks] learning from outcome failed")
        self._save(t)
        gov.audit(t["subject"], f"task:{t['status']}", f"id={t['id']}")
        return t

    async def on_approval(self, res) -> str | None:
        """Called by the callback handler after an owner decision. Returns text to send back to the owner."""
        rec = res.approval or {}
        tid = rec.get("task_id")
        t = self.get(tid) if tid else None
        if t is None or t["status"] != "awaiting_approval":
            return None
        if rec.get("tool") == "agent.plan":                 # the owner approved the PLAN: run it (each tool call is still policy-gated)
            if not res.approved:
                t["status"], t["error"] = "cancelled", "you declined the plan"
                self._save(t)
                return f"Plan {t['id']} cancelled."
            from core.agents import AgentOrchestrator
            t["plan_approved"] = True
            self._save(t)
            done = await self.run(t["id"])
            return AgentOrchestrator(self.store, self).final_text(done)
        if not res.approved:
            t["status"], t["error"] = "cancelled", "you denied the action"
            self._save(t)
            return f"Task {t['id']} cancelled: you denied “{rec.get('tool')}”."
        done = await self.run(t["id"], approval_id=rec["id"])
        return self.summary(done)

    def summary(self, t: dict) -> str:
        head = {"done": "Task finished", "failed": "Task failed", "stopped": "Task stopped",
                "cancelled": "Task cancelled", "awaiting_approval": "Task waiting for your approval",
                "pending": "Task queued", "running": "Task running",
                "partial": "Task partly finished"}.get(t["status"], t["status"])
        lines = [f"{head} ({t['id']}): {t['goal']}"]
        lines += [f"{i}. {r['label']}\n{r['text']}" for i, r in enumerate(t["results"], 1)]
        if t.get("error"):
            lines.append(f"Reason: {t['error']}")
        if t.get("errors"):
            lines.append("What didn't work:\n" + "\n".join(f"• {e}" for e in t["errors"][:5]))
        return "\n\n".join(lines)
