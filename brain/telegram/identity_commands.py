"""Owner Telegram commands: /enroll, /verify, /identity, /vault, /doc, /perception."""
from __future__ import annotations

import time

NAMES = ("enroll", "verify", "identity", "vault", "doc", "perception")
HELP_VAULT = ("/vault put public|private <name> <text>\n/vault put restricted <name> <passphrase> <text>\n"
              "/vault get public|private <name>\n/vault get restricted <name> <passphrase>\n/vault list <tier>\n/vault rm <tier> <name>\n"
              "Tip: delete the chat message containing a passphrase afterwards. Restricted items also need /verify first if you've enrolled a face.")


async def handle(name: str, arg: str, chat_id: str, user_id: str, store) -> str:
    if store is None:
        return "This needs the local database, which isn't available."
    from core.approvals import owner_id

    if str(user_id) != str(owner_id() or ""):
        return "These commands are owner-only."
    if name == "perception":
        from multimodal.local_perception import capabilities
        from core.identity import IdentityService

        caps = capabilities()
        ok = [k for k, v in caps.items() if v]
        bad = [k for k, v in caps.items() if not v]
        return ("Perception on this server:\n✅ " + ", ".join(ok or ["nothing"]) + ("\n❌ not installed: " + ", ".join(bad) if bad else "")
                + "\nIris recognition: not implemented. Face recognition has no liveness check.\nLive microphone/camera/screen: not verified.")
    from core.identity import IdentityService

    ident = IdentityService(store)
    if name == "enroll":
        if not arg.lower().startswith("i consent"):
            return ("Face enrolment stores encrypted face templates (not photos) so I can verify it's you. It has no liveness check, so a photo of you "
                    "could fool it; I never rely on it alone.\nTo agree, send: /enroll I consent to storing my face template\nThen send 3 clear selfies, one face each.")
        st = ident.status(user_id)
        if not st["face_stack"] or not st["encryption_key"]:
            return "I can't enrol you here: " + ("face recognition isn't installed. " if not st["face_stack"] else "") + ("JARVIS_IDENTITY_KEY isn't set." if not st["encryption_key"] else "")
        store.kv_set(f"enroll:{chat_id}", {"consent": arg[:200], "until": time.time() + 600})
        return "Thanks. Now send 3 clear photos of just you (different angles/lighting) within 10 minutes."
    if name == "verify":
        if ident._rec(user_id) is None:
            return "No face is enrolled yet. Use /enroll first."
        store.kv_set(f"verify:{chat_id}", {"until": time.time() + 120})
        return "Send a clear photo of your face now (within 2 minutes)."
    if name == "identity":
        sub = arg.strip().lower()
        if sub == "delete":
            r = ident.delete(user_id)
            return "I erased your face templates, session and counters." if r["deleted"] else "There was nothing enrolled."
        if sub == "lock":
            ident.end_session(user_id)
            return "Face step-up closed. Restricted vault items need /verify again."
        if sub == "iris":
            return ident.iris_status()["reason"]
        st = ident.status(user_id)
        return (f"Identity: {'enrolled (' + str(st['templates']) + ' templates, encrypted)' if st['enrolled'] else 'not enrolled'}; "
                f"locked={st['locked']}; step-up open={st['step_up_active']}.\nLiveness check: none. Iris: unavailable.\n/identity lock closes step-up; /identity delete erases everything.")
    if name == "doc":
        doc = store.kv_get(f"lastdoc:{chat_id}")
        if not doc:
            return "Send me a PDF, Word or text file first, then ask with /doc <question>."
        if not arg.strip():
            return f"Last document: {doc['name']}. Ask with /doc <question>."
        from multimodal.local_perception import answer_from_text

        hits = answer_from_text(doc["text"], arg)
        return ("From " + doc["name"] + ":\n" + "\n".join(f"• {h[:350]}" for h in hits)) if hits else f"I couldn't find a passage in {doc['name']} that answers that."
    from core.vault import TIERS, Vault

    v = Vault(store, ident)
    parts = arg.split(None, 4)
    sub = parts[0].lower() if parts else ""
    if sub == "list" and len(parts) == 2:
        r = v.list(parts[1].lower(), user_id)
        return (", ".join(r["names"]) or "(empty)") if r["ok"] else r["message"]
    if sub in ("put", "get", "rm") and len(parts) >= 3 and parts[1].lower() in TIERS:
        tier, nm = parts[1].lower(), parts[2]
        if sub == "rm":
            return v.delete(tier, nm, user_id)["message"]
        if sub == "get":
            r = v.get(tier, nm, user_id, parts[3] if len(parts) > 3 else None)
            return r["text"] if r["ok"] else r["message"]
        if tier == "restricted":
            if len(parts) < 5:
                return "Usage: /vault put restricted <name> <passphrase> <text>"
            return v.put(tier, nm, parts[4], user_id, passphrase=parts[3])["message"]
        text = " ".join(parts[3:]) + ((" " + parts[4]) if False else "")
        text = arg.split(None, 3)[3] if len(arg.split(None, 3)) > 3 else ""
        return v.put(tier, nm, text, user_id)["message"]
    return HELP_VAULT
