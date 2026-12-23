"""Phase 7: goal decomposition, dependency planning, multi-agent execution, verification, learning, Telegram flows.

Telegram tests drive the REAL LocalRouter/orchestrator/runner/store with no network (mocked transport = none needed);
they are NOT live Telegram tests.
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from brain.telegram.local_router import LOCAL_ROUTER
from core.agents import AGENTS, AgentOrchestrator, critic_review
from core.approvals import ApprovalGate
from core.builtin_tools import register_builtin
from core.governance import Governance
from core.planner import plan_goal, resolve_args, split_goal, suggest_tools, validate_plan
from core.tasks import TaskRunner
from core.tool_registry import REGISTRY, Tool
from core.workflow_learning import WorkflowLearning
from storage.sqlite_store import SqliteStore


def run(c):
    return asyncio.run(c)


@pytest.fixture(autouse=True)
def _tools():
    register_builtin()


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_ID", "42")
    register_builtin()
    store = SqliteStore(tmp_path / "p7.db")
    orig = REGISTRY.get("knowledge.lookup")
    calls = []

    async def lookup(args, ctx):
        calls.append(args["query"])
        if "missing" in args["query"]:
            return {"found": False, "reason": "no entry"}
        return {"found": True, "title": args["query"].title(), "definition": f"About {args['query']}", "points": ["a", "b"],
                "source": "Unit KB", "license": "CC0", "confidence": 0.9}

    REGISTRY.register(Tool("knowledge.lookup", "fake kb", lookup, {"type": "object"}, risk="read"), replace=True)
    yield store, calls
    REGISTRY.register(orig, replace=True)


# ------------------------------------------------------------------ decomposition and planning
def test_split_goal_variants():
    assert split_goal("research binary search, then calculate 2+2") == [("research binary search", False), ("calculate 2+2", True)]
    assert [g for g, _ in split_goal("Please research stacks; compare stack and queue")] == ["research stacks", "compare stack and queue"]
    assert [g for g, _ in split_goal("1) research heaps\n2) calculate 3*3")] == ["research heaps", "calculate 3*3"]
    assert [g for g, _ in split_goal("research graphs and calculate 5*5")] == ["research graphs", "calculate 5*5"]
    assert [g for g, _ in split_goal("compare stack and queue")] == ["compare stack and queue"]      # internal "and" kept
    assert len(split_goal("; ".join(f"research t{i}" for i in range(20)))) == 8


def test_plan_goal_dependencies_and_chain_binding():
    r = plan_goal("calculate 2+2, then multiply that by 3, and research recursion")
    assert [s["id"] for s in r.steps] == ["s1", "s2", "s3"] and not r.unplanned
    assert r.steps[1]["depends_on"] == ["s1"] and "{{s1.answer}}" in r.steps[1]["args"]["expression"]
    assert r.steps[2]["depends_on"] == [] and r.steps[0]["label"] == "Calculate 2+2"
    # "then" alone is ordering only: the second step does not depend on the first
    assert plan_goal("research recursion, then calculate 2+2").steps[1]["depends_on"] == []
    assert validate_plan(r.steps) is None


def test_plan_goal_reports_unplanned_and_explicit_tool_and_email_calendar():
    r = plan_goal("research heaps and then write me a poem")
    assert r.unplanned == ["write me a poem"] and len(r.steps) == 1
    t = plan_goal('use tool math.solve with {"expression": "6*7"}')
    assert t.steps[0]["tool"] == "math.solve" and t.steps[0]["args"] == {"expression": "6*7"}
    assert plan_goal("use tool no.such.tool").unplanned
    assert plan_goal('use tool math.solve with {bad json').unplanned
    e = plan_goal("check my email, then show my calendar")
    assert [s["tool"] for s in e.steps] == ["gmail.search", "calendar.events"] and "time_min" in e.steps[1]["args"]


def test_validate_plan_rules():
    ok = {"id": "s1", "tool": "math.solve", "args": {"expression": "1"}, "depends_on": []}
    assert validate_plan([]) == "the plan is empty"
    assert "unique" in validate_plan([ok, dict(ok)])
    assert "does not come before" in validate_plan([dict(ok, depends_on=["s2"]), dict(ok, id="s2")])
    assert "unknown tool" in validate_plan([dict(ok, tool="nope.x")])
    assert "runaway" in validate_plan([dict(ok, id=f"s{i}") for i in range(3)])
    assert "above the limit" in validate_plan([dict(ok, id=f"s{i}", args={"expression": str(i)}) for i in range(20)])


def test_resolve_args_binding_is_bounded_and_safe():
    outs = {"s1": {"answer": "4", "n": 7, "ok": True}}
    assert resolve_args({"e": "({{s1.answer}})*3", "l": ["{{s1.n}}"]}, outs) == {"e": "(4)*3", "l": ["7"]}
    for bad in ("{{s2.answer}}", "{{s1.nothing}}", "{{s1.ok}}"):
        with pytest.raises(KeyError):
            resolve_args(bad, outs)
    assert len(resolve_args("{{s1.answer}}", {"s1": {"answer": "x" * 999}})) == 200


def test_suggest_tools_ranks_registered_tools():
    assert "math.solve" in suggest_tools("solve a maths problem")
    assert suggest_tools("zzzz qqqq") == []


# ------------------------------------------------------------------ DAG execution, verification, bounded retries
def _task(store, steps, **kw):
    t = TaskRunner(store).create("c", "goal", steps=steps)
    t.update({"dag": True, "step_limit": 20, **kw})
    TaskRunner(store)._save(t)
    return t


def _step(i, tool="knowledge.lookup", args=None, deps=(), **kw):
    return {"id": f"s{i}", "label": f"step {i}", "tool": tool, "args": args or {"query": f"topic{i}"}, "alt_args": [],
            "expect": [{"kind": "key_true", "key": "found"}, {"kind": "has_source"}], "depends_on": list(deps), **kw}


def test_failed_step_skips_dependents_but_independent_steps_run(env):
    store, _ = env
    t = _task(store, [_step(1, args={"query": "missing thing"}), _step(2, deps=["s1"]), _step(3)])
    done = run(TaskRunner(store).run(t["id"]))
    assert done["status"] == "partial"
    assert done["step_status"] == {"s1": "failed", "s2": "skipped", "s3": "ok"}
    text = TaskRunner(store).summary(done)
    assert "partly finished" in text and "Skipped" in text and "didn't work" in text and "no entry" in text


def test_all_ok_done_and_all_failed_failed(env):
    store, _ = env
    assert run(TaskRunner(store).run(_task(store, [_step(1), _step(2)])["id"]))["status"] == "done"
    bad = run(TaskRunner(store).run(_task(store, [_step(1, args={"query": "missing a"}), _step(2, args={"query": "missing b"})])["id"]))
    assert bad["status"] == "failed" and "none of the steps" in bad["error"]


def test_chain_binding_end_to_end_and_progress_messages(env):
    store, _ = env
    r = plan_goal("calculate 2+2, then multiply that by 3, then research recursion")
    t = TaskRunner(store).create("c", "g", steps=r.steps)
    t.update({"dag": True, "step_limit": 20})
    TaskRunner(store)._save(t)
    msgs = []

    async def progress(text):
        msgs.append(text)

    done = run(TaskRunner(store).run(t["id"], progress=progress))
    assert done["status"] == "done" and "12" in done["results"][1]["text"]
    assert [m.split(":")[0] for m in msgs] == ["Step 1/3 done", "Step 2/3 done", "Step 3/3 done"]


def test_failing_progress_callback_never_breaks_the_task(env):
    store, _ = env

    async def boom(text):
        raise RuntimeError("telegram down")

    assert run(TaskRunner(store).run(_task(store, [_step(1)])["id"], progress=boom))["status"] == "done"


def test_legacy_linear_task_still_stops_at_first_failure(env):
    store, calls = env
    steps = [{k: v for k, v in _step(i).items() if k not in ("id", "depends_on")} for i in (1, 2)]
    steps[0]["args"] = {"query": "missing x"}
    t = TaskRunner(store).create("c", "legacy", steps=steps)
    done = run(TaskRunner(store).run(t["id"]))
    assert done["status"] == "failed" and calls == ["missing x"]


def test_kill_switch_halts_dag(env):
    store, calls = env
    Governance(store).engage_kill("42", reason="t")
    assert run(TaskRunner(store).run(_task(store, [_step(1)])["id"]))["status"] == "stopped" and calls == []


def test_bounded_self_correction_then_learned_arguments(env):
    store, calls = env
    step = _step(1, args={"query": "missing a b c"}, alt_args=[{"query": "b c"}])
    done = run(TaskRunner(store).run(_task(store, [step])["id"]))
    assert done["status"] == "done" and calls == ["missing a b c", "b c"]
    wl = WorkflowLearning(store)
    assert wl.stats()["preferred_args"] == 1
    again = plan_goal("research missing a b c", store)
    assert again.steps[0]["args"] == {"query": "b c"} and any("worked last time" in n for n in again.notes)


def test_repeated_failures_become_a_visible_warning_and_learning_is_idempotent(env):
    store, _ = env
    for _ in range(2):
        run(TaskRunner(store).run(_task(store, [_step(1, args={"query": "missing zzz"})])["id"]))
    r = plan_goal("research missing zzz", store)
    assert "failed 2 times before" in r.steps[0]["warning"]
    t = _task(store, [_step(1)])
    done = run(TaskRunner(store).run(t["id"]))
    wl = WorkflowLearning(store)
    assert wl.record_task(done) == 0                                   # already learned from this task
    assert wl.stats()["warnings"]


def test_corrections_are_unverified_and_scoped_to_chat(env):
    store, _ = env
    wl = WorkflowLearning(store)
    rec = wl.add_correction("c", "the capital is X", "t1")
    assert rec["verified"] is False and rec["status"] == "owner_stated"
    assert wl.corrections("c") and wl.corrections("other") == []


# ------------------------------------------------------------------ specialist agents
def test_prepare_goal_assigns_agents_and_handoffs(env):
    store, _ = env
    t, err = AgentOrchestrator(store).prepare_goal("c", "research recursion, then calculate 2+2")
    assert err == "" and t["dag"] and set(t["agents"]) <= set(AGENTS) and len(t["handoffs"]) == len(t["agents"])
    assert {s["agent"] for s in t["steps"]} == set(t["agents"])
    text = AgentOrchestrator(store).plan_text(t)
    assert "Plan" in text and "[" in text and "(after" not in text      # "then" is ordering, not a data dependency
    t2, _ = AgentOrchestrator(store).prepare_goal("c", "calculate 2+2, then multiply that by 3")
    assert "(after s1)" in AgentOrchestrator(store).plan_text(t2) and "Multiply the previous result by 3" in AgentOrchestrator(store).plan_text(t2)


def test_prepare_goal_refuses_instead_of_guessing(env):
    store, _ = env
    orch = AgentOrchestrator(store)
    t, err = orch.prepare_goal("c", "research heaps and then write me a poem")
    assert t is None and "write me a poem" in err
    t, err = orch.prepare_goal("c", "paint my house")
    assert t is None and "couldn't turn that into steps" in err
    REGISTRY.register(Tool("x.custom", "custom http tool", lambda a, c: None, {"type": "object"}, risk="read"), replace=True)
    try:
        t, err = orch.prepare_goal("c", 'use tool x.custom with {"a": 1}')
        assert t is None and "No specialist agent is allowed to use x.custom" in err
    finally:
        REGISTRY.unregister("x.custom")


def test_plan_text_flags_tools_that_ask_separately(env):
    store, _ = env
    t, _err = AgentOrchestrator(store).prepare_goal("c", 'use tool device.command with {"device": "lamp", "command": "on"}, then research recursion')
    assert t is not None and "asks you separately" in AgentOrchestrator(store).plan_text(t)


def test_start_needs_plan_approval_at_L1_then_runs_and_critic_ignores_skipped(env):
    store, _ = env
    orch = AgentOrchestrator(store)
    t, _ = orch.prepare_goal("c", "research recursion, then calculate 2+2")
    state, aid = run(orch.start(t))
    assert state == "approval" and ApprovalGate(store).get(aid)["tool"] == "agent.plan"
    res = ApprovalGate(store).resolve(aid, True, "42")
    out = run(TaskRunner(store).on_approval(res))
    assert "Done: all 2 step(s) finished." in out and "Critic:" in out and "/trace" in out
    assert critic_review({"results": [{"label": "x", "text": "Skipped: it needs s1, which didn't succeed."}]}) == "Critic: nothing to verify."


def test_denying_the_plan_cancels_it(env):
    store, _ = env
    orch = AgentOrchestrator(store)
    t, _ = orch.prepare_goal("c", "research recursion, then calculate 2+2")
    _s, aid = run(orch.start(t))
    out = run(TaskRunner(store).on_approval(ApprovalGate(store).resolve(aid, False, "42")))
    assert "cancelled" in out and TaskRunner(store).get(t["id"])["status"] == "cancelled"


def test_per_step_subject_enforces_each_agents_own_autonomy(env):
    store, _ = env
    orch = AgentOrchestrator(store)
    t, _ = orch.prepare_goal("c", "research recursion, then calculate 2+2")
    done = run(TaskRunner(store).run(t["id"]))                         # plan NOT approved, agents at L1
    assert done["status"] == "awaiting_approval"                       # each step still needs the owner


# ------------------------------------------------------------------ Telegram conversations (real router, no network)
def chat(store, text, cid="c"):
    return run(LOCAL_ROUTER.route(text, cid, store, None))


def test_telegram_natural_compound_request_plans_then_waits_for_approval(env):
    store, calls = env
    reply = chat(store, "research recursion, then compare stack and queue and calculate 2+2")
    assert "Plan" in reply and "needs your approval" in reply and calls == []        # nothing ran yet
    pending = ApprovalGate(store).pending()
    assert len(pending) == 1 and pending[0]["tool"] == "agent.plan"


def test_telegram_runs_directly_once_owner_raised_autonomy(env):
    store, calls = env
    Governance(store).set_level("agent:orchestrator", 2, "42")
    for a in ("researcher", "librarian"):
        Governance(store).set_level(f"agent:{a}", 2, "42")
    Governance(store).set_level("agent:orchestrator", 2, "42")
    reply = chat(store, "research recursion, then calculate 2+2")
    assert "Done: all 2 step(s) finished." in reply and calls


def test_telegram_ordinary_questions_are_not_hijacked(env):
    store, calls = env
    for q in ("What is binary search?", "explain recursion and then give an example", "compare stack and queue"):
        assert "Plan " not in (chat(store, q) or "")
    assert ApprovalGate(store).pending() == []


def test_telegram_plan_command_explains_refusals_and_respects_kill_switch(env):
    store, _ = env
    assert "Tell me the goal" in chat(store, "/plan")
    assert "couldn't turn that into steps" in chat(store, "/plan paint my house")
    Governance(store).engage_kill("42", reason="t")
    assert "kill switch" in chat(store, "/plan research recursion, then calculate 2+2")


def test_telegram_planner_crash_is_reported_gracefully(env, monkeypatch):
    store, _ = env

    def boom(self, chat_id, goal):
        raise RuntimeError("secret internal detail /etc/passwd")

    monkeypatch.setattr(AgentOrchestrator, "prepare_goal", boom)
    reply = chat(store, "/plan research recursion, then calculate 2+2")
    assert "nothing was run" in reply and "passwd" not in reply and "Traceback" not in reply


def test_telegram_correction_is_stored_unverified_and_lessons_shows_it(env):
    store, _ = env
    chat(store, "/plan research recursion, then calculate 2+2")
    ack = chat(store, "that was wrong: recursion needs a base case")
    assert "not as a verified fact" in ack
    out = chat(store, "/lessons")
    assert "unverified" in out and "recursion needs a base case" in out and "never train a model" in out
    assert "Noted" in chat(store, "/lessons correct my name is spelled Aria")
    assert chat(store, "that was wrong: x", cid="nobody") != ack                       # no prior task in that chat


def test_telegram_goal_planning_survives_missing_store():
    assert "local database" in run(LOCAL_ROUTER._plan_goal("research x, then calculate 1+1", "c", None, None, explicit=True))


def test_conversational_result_text_is_clear_for_partial_and_failed(env):
    store, _ = env
    orch = AgentOrchestrator(store)
    done = run(TaskRunner(store).run(_task(store, [_step(1, args={"query": "missing q"}), _step(2)], agent="orchestrator")["id"]))
    text = orch.final_text(done)
    assert text.startswith("I finished 1 of 2 steps") and "What didn't work" in text and "treat the answer as partial" in text
    assert "Traceback" not in text and "{" not in text.split("\n")[0]


# ------------------------------------------------------------------ Telegram PROTOCOL-level flow (mocked Bot API; not live)
def _telegram_harness(store, monkeypatch):
    """Real main.py message + approval-button pipeline; only api.telegram.org is replaced by an in-memory transport."""
    import json
    from types import SimpleNamespace

    import httpx

    sent: list[tuple[str, dict]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append((request.url.path.rsplit("/", 1)[-1], json.loads(request.content or b"{}")))
        return httpx.Response(200, json={"ok": True, "result": {"message_id": len(sent)}})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))

    class Reg:
        def has(self, n):
            return n in ("sqlite_store", "http_client")

        def get(self, n):
            return {"sqlite_store": store, "http_client": client}[n]

    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "123:TESTTOKEN")
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_ID", "42")
    state = SimpleNamespace(registry=Reg())
    return state, sent


def test_telegram_protocol_plan_buttons_approve_and_result(env, monkeypatch):
    import main

    store, calls = env
    state, sent = _telegram_harness(store, monkeypatch)
    reply = run(main._process_task_impl("research recursion, then calculate 2+2", "42", "req1", state))
    text = reply if isinstance(reply, str) else main._result_text(reply)
    assert "needs your approval" in text and calls == []
    prompts = [b for m, b in sent if m == "sendMessage" and "reply_markup" in b]
    assert len(prompts) == 1 and prompts[0]["chat_id"] == "42"
    approve = prompts[0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    assert approve.startswith("appr:") and approve.endswith(":y")

    tap = {"callback_query": {"id": "cb1", "from": {"id": 42}, "data": approve,
                              "message": {"chat": {"id": 42}, "message_id": 7}}}
    run(main._process_callback(SimpleNamespace(state=state), tap))
    methods = [m for m, _ in sent]
    assert "answerCallbackQuery" in methods and "editMessageReplyMarkup" in methods
    final = [b["text"] for m, b in sent if m == "sendMessage" and "Done: all 2 step(s) finished." in b.get("text", "")]
    assert final and calls == ["recursion"]
    # the same button cannot be used twice
    run(main._process_callback(SimpleNamespace(state=state), tap))
    assert calls == ["recursion"]


def test_telegram_protocol_non_owner_cannot_approve(env, monkeypatch):
    import main
    from types import SimpleNamespace

    store, calls = env
    state, sent = _telegram_harness(store, monkeypatch)
    run(main._process_task_impl("research recursion, then calculate 2+2", "42", "req2", state))
    approve = [b for m, b in sent if "reply_markup" in b][0]["reply_markup"]["inline_keyboard"][0][0]["callback_data"]
    tap = {"callback_query": {"id": "cb2", "from": {"id": 999}, "data": approve, "message": {"chat": {"id": 42}, "message_id": 7}}}
    run(main._process_callback(SimpleNamespace(state=state), tap))
    answers = [b["text"] for m, b in sent if m == "answerCallbackQuery"]
    assert answers == ["Only the owner can decide."] and calls == []
