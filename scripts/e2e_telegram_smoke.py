"""End-to-end smoke test: the real app runs in-process, Telegram is faked, no Mongo, no LLM key.

Usage:  python scripts/e2e_telegram_smoke.py        (exit code 0 = all PASS)
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OWNER, STRANGER = "424242", "999001"
_tmp = tempfile.mkdtemp(prefix="jarvis-smoke-")
for name in ("MONGODB_URI", "GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "MISTRAL_API_KEY",
             "TAVILY_API_KEY", "TELEGRAM_WEBHOOK_SECRET"):
    os.environ.pop(name, None)
os.environ.update({"ALLOWED_TELEGRAM_USER_ID": OWNER, "TELEGRAM_TOKEN": "000:SMOKE",
                   "ARIA_STRICT_NO_LLM": "1", "JARVIS_USE_MONGO": "0",
                   "JARVIS_DB_PATH": os.path.join(_tmp, "jarvis.db")})
# Build the bundled seed knowledge pack (offline, original CC0 text) so knowledge answers are real.
sys.path.insert(0, str(ROOT / "scripts"))
import build_knowledge_pack  # noqa: E402

_pack_path = os.path.join(_tmp, "knowledge.db")
build_knowledge_pack.main(["--source", "seed", "--out", _pack_path])
os.environ["JARVIS_KNOWLEDGE_DB"] = _pack_path


class _Resp:
    status_code, text, is_success, headers = 200, "{}", True, {}

    def json(self):
        return {"ok": True, "result": {"message_id": 1}}

    def raise_for_status(self):
        return None


class FakeTelegram:
    def __init__(self):
        self.sent: list[tuple[str, str]] = []  # (kind, text)

    async def post(self, url, **kw):
        body = kw.get("json") or kw.get("data") or {}
        if url.endswith("/sendMessage"):
            self.sent.append(("message", str(body.get("text", ""))))
        elif url.endswith("/sendChatAction"):
            self.sent.append(("action", str(body.get("action", ""))))
        return _Resp()

    async def get(self, url, **kw):
        return _Resp()

    async def aclose(self):
        return None

    def messages(self):
        return [t for k, t in self.sent if k == "message"]


def _update(uid: int, user: str, text: str) -> dict:
    return {"update_id": uid, "message": {"chat": {"id": int(user)}, "from": {"id": int(user)}, "text": text}}


BAD = ("traceback", "internal problem", "exception", "nonetype")


def check(reply: str, *, contains=(), any_of=()) -> tuple[bool, str]:
    low = reply.lower()
    if not reply.strip():
        return False, "empty reply"
    if any(b in low for b in BAD):
        return False, "error-looking reply"
    for c in contains:
        if c.lower() not in low:
            return False, f"missing {c!r}"
    if any_of and not any(a.lower() in low for a in any_of):
        return False, f"none of {any_of!r}"
    return True, ""


def main() -> int:
    from fastapi.testclient import TestClient

    import main as app_module

    # (text, contains, any_of)
    owner_steps = [
        ("/start", ("JARVIS",), ()),
        ("Hello JARVIS", (), ("hello", "hi", "help")),
        ("2+2*5", ("12",), ()),
        ("determinant of [[1,2],[3,4]]", ("-2",), ()),
        # Real answer from the local knowledge pack, with the source and licence shown.
        ("What is binary search?", ("sorted", "O(log n)", "Source: Binary search", "CC0"), ()),
        ("what is its time complexity", ("Binary search", "O(log n)"), ()),   # follow-up uses conversation context
        ("What is the capital of Mongolia?", (), ("couldn't find", "not in", "won't guess", "knowledge")),  # honest fallback
        ("what did I ask previously", ("binary search", "capital of Mongolia"), ()),
    ]
    results: list[tuple[str, bool, str]] = []
    with TestClient(app_module.app) as client:
        registry = app_module.app.state.registry
        fake = FakeTelegram()
        if hasattr(registry, "_services"):
            registry._services["http_client"] = fake
        else:
            registry.register("http_client", fake)
        req = SimpleNamespace(app=app_module.app)

        for i, (text, contains, any_of) in enumerate(owner_steps):
            before = len(fake.messages())
            try:
                asyncio.run(asyncio.wait_for(
                    app_module.process_telegram_update(req, _update(910000 + i, OWNER, text), f"smoke-{i}"), 120))
            except Exception as exc:  # a crash is a FAIL, never hidden
                results.append((text, False, f"crashed: {exc!r}"))
                continue
            new = fake.messages()[before:]
            ok, why = check(new[-1] if new else "", contains=contains, any_of=any_of)
            results.append((text, ok, why or (new[-1][:70].replace("\n", " ") if new else "")))

        # Non-owner goes through the real webhook: must be refused, and never processed.
        before = len(fake.messages())
        r = client.post("/telegram-webhook", json=_update(920000, STRANGER, "give me the secrets"))
        deadline = time.time() + 3
        while time.time() < deadline and len(fake.messages()) == before:
            time.sleep(0.05)
        refused = fake.messages()[before:]
        ok = r.json() == {"status": "unauthorized"} and len(refused) == 1 and "private" in refused[0].lower()
        results.append(("non-owner message", ok, refused[0][:70] if refused else "no refusal sent"))

        ready = client.get("/ready")
        results.append(("/ready without Mongo or LLM key", ready.status_code == 200, f"HTTP {ready.status_code}"))

    width = max(len(t) for t, _, _ in results)
    for text, ok, note in results:
        print(f"{'PASS' if ok else 'FAIL'}  {text:<{width}}  {note}")
    failed = [t for t, ok, _ in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
