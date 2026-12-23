"""Phase 8 vaults: public / private / restricted, encrypted at rest, access-controlled and audited.

public      plaintext, shareable facts (readable by anyone who can talk to ARIA).
private     encrypted with the server key (JARVIS_VAULT_KEY); owner only.
restricted  encrypted with the OWNER'S PASSPHRASE (never stored); owner only; when a face is enrolled it additionally needs
            a fresh face step-up (core.identity). A spoofed face alone cannot decrypt anything.

Every put/get/list/delete (allowed or denied) is written to the audit log WITHOUT the secret or passphrase. Five wrong
passphrases lock that item for 15 minutes.
"""
from __future__ import annotations

import re
import time
from typing import Any

TIERS = ("public", "private", "restricted")
NAME_RE = re.compile(r"^[A-Za-z0-9_.\- ]{1,60}$")
MAX_VALUE, MIN_PASSPHRASE, MAX_FAILS, LOCK_SECONDS = 10_000, 8, 5, 900


class Vault:
    def __init__(self, store: Any, identity: Any = None, clock=time.time) -> None:
        from core.crypto import box_from_env

        self.store, self.identity, self._clock = store, identity, clock
        self._server_box = box_from_env("JARVIS_VAULT_KEY")

    @staticmethod
    def _owner() -> str:
        from core.approvals import owner_id

        return str(owner_id() or "")

    def _audit(self, actor: str, action: str, name: str, result: str) -> None:
        self.store.audit(str(actor), f"vault:{action}", f"name={name} result={result}"[:200])

    def _is_owner(self, actor: str) -> bool:
        return bool(self._owner()) and str(actor) == self._owner()

    @staticmethod
    def _key(tier: str, name: str) -> str:
        return f"vault:{tier}:{name}"

    def _check(self, tier: str, name: str | None = None) -> str | None:
        if tier not in TIERS:
            return f"tier must be one of {', '.join(TIERS)}"
        if name is not None and not NAME_RE.match(name):
            return "names may use letters, digits, space, . _ - (max 60)"
        return None

    def _face_gate(self, actor: str) -> str | None:
        if self.identity is not None and self.identity._rec(actor) is not None and not self.identity.session_active(actor):
            return "face_step_up_required"
        return None

    def _box(self, tier: str, passphrase: str | None):
        from core.crypto import SecretBox

        if tier == "private":
            return self._server_box
        return SecretBox(passphrase or "")

    def put(self, tier: str, name: str, text: str, actor: str, passphrase: str | None = None) -> dict:
        bad = self._check(tier, name)
        if bad:
            return {"ok": False, "reason": "invalid", "message": bad}
        if not self._is_owner(actor):
            self._audit(actor, f"put:{tier}", name, "denied:not_owner")
            return {"ok": False, "reason": "not_owner", "message": "Only the owner can write to the vault."}
        if not text or len(text) > MAX_VALUE:
            return {"ok": False, "reason": "invalid", "message": f"Value must be 1-{MAX_VALUE} characters."}
        if tier == "restricted":
            if not passphrase or len(passphrase) < MIN_PASSPHRASE:
                return {"ok": False, "reason": "passphrase_required", "message": f"Restricted items need a passphrase of at least {MIN_PASSPHRASE} characters."}
            gate = self._face_gate(actor)
            if gate:
                self._audit(actor, "put:restricted", name, f"denied:{gate}")
                return {"ok": False, "reason": gate, "message": "Verify your face first (/verify), then try again."}
        if tier == "private" and not self._server_box.enabled:
            return {"ok": False, "reason": "encryption_key_required", "message": "Set JARVIS_VAULT_KEY before using the private vault."}
        blob = text if tier == "public" else self._box(tier, passphrase).encrypt(text)
        prev = self.store.kv_get(self._key(tier, name))
        now = self._clock()
        self.store.kv_set(self._key(tier, name), {"tier": tier, "name": name, "blob": blob, "created": prev["created"] if prev else now, "updated": now, "fails": 0, "until": 0})
        self._audit(actor, f"put:{tier}", name, "ok")
        return {"ok": True, "message": f"Saved “{name}” in the {tier} vault."}

    def get(self, tier: str, name: str, actor: str, passphrase: str | None = None) -> dict:
        bad = self._check(tier, name)
        if bad:
            return {"ok": False, "reason": "invalid", "message": bad}
        rec = self.store.kv_get(self._key(tier, name))
        if tier != "public" and not self._is_owner(actor):
            self._audit(actor, f"get:{tier}", name, "denied:not_owner")
            return {"ok": False, "reason": "not_owner", "message": "That's owner-only."}
        if rec is None:
            self._audit(actor, f"get:{tier}", name, "not_found")
            return {"ok": False, "reason": "not_found", "message": "There's nothing with that name in that vault."}
        if tier == "public":
            self._audit(actor, "get:public", name, "ok")
            return {"ok": True, "text": rec["blob"]}
        if rec.get("until", 0) > self._clock():
            self._audit(actor, f"get:{tier}", name, "denied:locked")
            return {"ok": False, "reason": "locked", "message": "Too many wrong passphrases; this item is locked for a while."}
        if tier == "restricted":
            gate = self._face_gate(actor)
            if gate:
                self._audit(actor, "get:restricted", name, f"denied:{gate}")
                return {"ok": False, "reason": gate, "message": "Verify your face first (/verify), then try again."}
            if not passphrase:
                return {"ok": False, "reason": "passphrase_required", "message": "Restricted items need the passphrase."}
        from core.crypto import SecretBoxError

        try:
            text = self._box(tier, passphrase).decrypt(rec["blob"])
        except SecretBoxError:
            rec["fails"] = rec.get("fails", 0) + 1
            if rec["fails"] >= MAX_FAILS:
                rec["fails"], rec["until"] = 0, self._clock() + LOCK_SECONDS
            self.store.kv_set(self._key(tier, name), rec)
            self._audit(actor, f"get:{tier}", name, "denied:wrong_passphrase" if tier == "restricted" else "denied:decrypt_failed")
            return {"ok": False, "reason": "wrong_passphrase", "message": "That passphrase didn't work."}
        rec["fails"] = 0
        self.store.kv_set(self._key(tier, name), rec)
        self._audit(actor, f"get:{tier}", name, "ok")
        return {"ok": True, "text": text}

    def list(self, tier: str, actor: str) -> dict:
        bad = self._check(tier)
        if bad:
            return {"ok": False, "reason": "invalid", "message": bad}
        if tier != "public" and not self._is_owner(actor):
            self._audit(actor, f"list:{tier}", "*", "denied:not_owner")
            return {"ok": False, "reason": "not_owner", "message": "That's owner-only."}
        rows = self.store.query("SELECT key FROM kv_state WHERE key LIKE ? AND value != 'null'", (f"vault:{tier}:%",))
        names = sorted(r["key"].split(":", 2)[2] for r in rows)
        self._audit(actor, f"list:{tier}", "*", f"ok:{len(names)}")
        return {"ok": True, "names": names}

    def delete(self, tier: str, name: str, actor: str) -> dict:
        bad = self._check(tier, name)
        if bad:
            return {"ok": False, "reason": "invalid", "message": bad}
        if not self._is_owner(actor):
            self._audit(actor, f"delete:{tier}", name, "denied:not_owner")
            return {"ok": False, "reason": "not_owner", "message": "Only the owner can delete vault items."}
        existed = self.store.kv_get(self._key(tier, name)) is not None
        self.store.kv_set(self._key(tier, name), None)
        self._audit(actor, f"delete:{tier}", name, "ok" if existed else "not_found")
        return {"ok": existed, "message": "Deleted." if existed else "Nothing to delete."}
