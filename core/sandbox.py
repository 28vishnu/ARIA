"""Local-full ONLY code sandbox: per-project workspace, allowed commands, timeouts, resource limits, scrubbed env.

* render-free profile: every function refuses with the honest "needs a shell and disk" message. Nothing runs on Render.
* Every run goes through the approval gate (tool sandbox.run_tests: risk high, tag "execute") and is audited.
* No network: uses `unshare -rn` when available; otherwise the run is REFUSED unless the owner sets
  JARVIS_SANDBOX_ALLOW_NO_NETWORK_ISOLATION=1 (the approval prompt says isolation is missing).
* Allowed commands are fixed (python -m pytest / py_compile; node --test if node exists). Git push and deploy do not exist here.
* Success is only reported when the exit code is 0 AND the output confirms passing tests ("verify before reporting").
"""
from __future__ import annotations

import asyncio
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from core.platform_cfg import data_dir
from core.profile import require_local_full, resolve_profile
from core.tool_registry import REGISTRY, Tool

PROJECT_RX = re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,40}$")
TIMEOUT_S = float(os.getenv("JARVIS_SANDBOX_TIMEOUT", "30") or 30)
MEM_BYTES = 512 * 1024 * 1024
OUT_CAP = 4000


def workspace_root() -> Path:
    return Path(os.getenv("JARVIS_WORKSPACE_DIR", "").strip() or data_dir() / "workspaces").resolve()


def project_dir(name: str) -> Path | None:
    if not PROJECT_RX.match(name or ""):
        return None
    p = (workspace_root() / name).resolve()
    return p if workspace_root() in p.parents else None


def detect_toolchains() -> dict[str, bool]:
    return {"python": True, "node": shutil.which("node") is not None, "java": shutil.which("javac") is not None,
            "gcc": shutil.which("gcc") is not None, "unshare": shutil.which("unshare") is not None}


def build_command(project: Path) -> tuple[list[str] | None, str]:
    if any(project.rglob("test_*.py")) or any(project.rglob("*_test.py")):
        return [sys.executable, "-m", "pytest", "-q", "-x", "--no-header", "-p", "no:cacheprovider"], "python -m pytest"
    if (project / "package.json").exists() and shutil.which("node"):
        return ["node", "--test"], "node --test"
    if any(project.rglob("*.py")):
        files = [str(f.relative_to(project)) for f in project.rglob("*.py")][:50]
        return [sys.executable, "-m", "py_compile", *files], "python -m py_compile"
    return None, "no tests or supported toolchain found"


def _limits() -> None:                      # runs in the child on POSIX
    try:
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (int(TIMEOUT_S) + 2, int(TIMEOUT_S) + 2))
        resource.setrlimit(resource.RLIMIT_AS, (MEM_BYTES, MEM_BYTES))
        resource.setrlimit(resource.RLIMIT_FSIZE, (20 * 1024 * 1024,) * 2)
        resource.setrlimit(resource.RLIMIT_NPROC, (64, 64))
        os.setsid()
    except Exception:
        pass


def isolation_note() -> str:
    return "network isolation: on (unshare)" if shutil.which("unshare") else "network isolation: NOT available on this machine"


def run_in_sandbox(project: Path) -> dict:
    cmd, label = build_command(project)
    if cmd is None:
        return {"ran": False, "reason": label}
    isolated = shutil.which("unshare") is not None and os.name == "posix"
    if not isolated and os.getenv("JARVIS_SANDBOX_ALLOW_NO_NETWORK_ISOLATION", "") != "1":
        return {"ran": False, "reason": "network isolation is not available here, so I won't run code. Set "
                                        "JARVIS_SANDBOX_ALLOW_NO_NETWORK_ISOLATION=1 only if you accept that risk."}
    if isolated:
        cmd = ["unshare", "-rn", "--", *cmd]
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(project), "PYTHONDONTWRITEBYTECODE": "1", "LANG": "C.UTF-8",
           "SYSTEMROOT": os.environ.get("SYSTEMROOT", "")}                     # no secrets, no tokens, no proxies
    try:
        p = subprocess.run(cmd, cwd=project, env=env, capture_output=True, text=True, timeout=TIMEOUT_S,
                           preexec_fn=_limits if os.name == "posix" else None)
    except subprocess.TimeoutExpired:
        return {"ran": True, "ok": False, "command": label, "reason": f"stopped after {TIMEOUT_S:g}s (timeout)", "output": ""}
    out = (p.stdout + p.stderr)[-OUT_CAP:]
    passed = p.returncode == 0 and (("passed" in out) or label != "python -m pytest")
    return {"ran": True, "ok": passed, "command": label, "exit_code": p.returncode, "output": out,
            "reason": "" if passed else ("exit code " + str(p.returncode) if p.returncode else "no passing tests reported")}


async def _tool_run_tests(args: dict, ctx) -> dict:
    p = project_dir(args["project"])
    if p is None or not p.is_dir():
        return {"ran": False, "reason": "unknown project"}
    return await asyncio.to_thread(run_in_sandbox, p)


def register(registry=REGISTRY) -> None:
    if registry.get("sandbox.run_tests"):
        return
    registry.register(Tool("sandbox.run_tests", "Run a project's tests in the isolated local workspace (needs your approval)",
                           _tool_run_tests, {"type": "object", "required": ["project"], "additionalProperties": False,
                                             "properties": {"project": {"type": "string", "maxLength": 41}}},
                           risk="high", tags=frozenset({"execute"}), profiles=("local-full",), timeout_s=TIMEOUT_S + 10))


async def handle_command(arg: str, chat_id: str, store: Any, app_state: Any) -> str:
    refusal = require_local_full("Running code")
    if refusal:
        return refusal
    from core.tasks import TaskRunner
    from core.tool_registry import REGISTRY as R

    register(R)
    parts = arg.split()
    if not parts or parts[0] == "status":
        tc = detect_toolchains()
        return ("Sandbox (local-full): workspace " + str(workspace_root()) + f"\nToolchains: " + ", ".join(k for k, v in tc.items() if v)
                + f"\n{isolation_note()}\nCommands: /sandbox new <template> <project>, /sandbox list, /sandbox test <project> "
                  "(asks for your approval). Nothing runs without approval; nothing is ever pushed or deployed.")
    if parts[0] == "list":
        root = workspace_root()
        names = sorted(d.name for d in root.iterdir() if d.is_dir()) if root.exists() else []
        return "Projects: " + (", ".join(names) if names else "none yet")
    if parts[0] == "new" and len(parts) == 3:
        from core import snippets

        made = snippets.scaffold_zip(parts[1], parts[2])
        p = project_dir(parts[2])
        if made is None or p is None:
            return "Usage: /sandbox new <template> <project> (templates: " + ", ".join(snippets.TEMPLATES) + ")"
        if p.exists():
            return "That project already exists."
        import io
        import zipfile

        with zipfile.ZipFile(io.BytesIO(made[1])) as z:
            for info in z.infolist():
                target = (workspace_root() / info.filename).resolve()
                if p not in target.parents:
                    return "Unsafe path in template; refused."
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(z.read(info))
        return f"Created project {parts[2]} in the workspace. Run /sandbox test {parts[2]} (needs approval)."
    if parts[0] == "test" and len(parts) == 2:
        if (project_dir(parts[1]) or Path("/nonexistent")).is_dir() is False:
            return "I don't have that project. See /sandbox list."
        runner = TaskRunner(store)
        t = runner.create(chat_id, f"sandbox test {parts[1]}", steps=[{
            "label": f"Run tests for {parts[1]} ({isolation_note()})", "tool": "sandbox.run_tests", "args": {"project": parts[1]},
            "alt_args": [], "expect": [{"kind": "key_true", "key": "ok"}]}])
        t = await runner.run(t["id"])
        if t["status"] == "awaiting_approval":
            from brain.telegram.local_router import LocalRouter

            await LocalRouter._send_approval(t, app_state, store)
            return "Running code needs your approval. I've sent Approve/Deny buttons."
        return runner.summary(t)
    return "Usage: /sandbox status | list | new <template> <project> | test <project>"
