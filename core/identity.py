"""Phase 8 owner identity: consented face enrolment and verification with encrypted templates.

What this is
* A 128-number face embedding per enrolment photo (dlib ResNet via ``face_recognition``), NEVER the photos themselves.
  Templates are encrypted at rest (``core.crypto.SecretBox``, key ``JARVIS_IDENTITY_KEY``); without a key enrolment is
  refused rather than storing biometrics in clear text.
* Enrolment needs explicit consent, >= 3 photos each with exactly one face, and mutually consistent faces.
* Verification compares one photo to the enrolled templates (distance <= 0.50; dlib's default is 0.60).
  Unknown faces are rejected, audited and counted; 5 failures lock verification for 15 minutes.
* A successful verification opens a short step-up session (default 5 min) that gates the restricted vault.
* The owner can erase everything at any time (``delete``).

What this is NOT (read this)
* NO LIVENESS DETECTION. A printed photo or a screen showing the owner's face can pass. Therefore a face match is only
  ever ONE factor: the restricted vault additionally needs the owner's passphrase, and approvals are never relaxed by it.
* IRIS recognition is NOT implemented: it needs near-infrared iris cameras and a vetted algorithm; ``iris`` reports
  ``unavailable`` honestly.
* Accuracy depends on photo quality; the thresholds here are a documented choice, not a security certification.
"""
from __future__ import annotations

import io
import json
import time
from typing import Any

THRESHOLD = 0.50
MIN_ENROLL, MAX_TEMPLATES = 3, 10
CONSISTENCY_MAX = 0.55
MAX_FAILS, LOCK_SECONDS, STEPUP_SECONDS = 5, 900, 300
CONSENT_WORDS = "i consent"


def face_stack_available() -> bool:
    try:
        import face_recognition  # noqa: F401
        import numpy  # noqa: F401
        from PIL import Image  # noqa: F401
        return True
    except Exception:
        return False


def encode_faces(image: bytes) -> tuple[list[list[float]], int]:
    """Return (embeddings, number_of_faces_found). Raises ValueError for unreadable images."""
    import face_recognition
    import numpy as np
    from PIL import Image, ImageOps

    Image.MAX_IMAGE_PIXELS = 50_000_000
    try:
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(image))).convert("RGB")
    except Exception as exc:
        raise ValueError("unreadable image") from exc
    if max(img.size) > 1600:
        s = 1600 / max(img.size)
        img = img.resize((int(img.width * s), int(img.height * s)))
    arr = np.array(img)
    locs = face_recognition.face_locations(arr)
    encs = face_recognition.face_encodings(arr, known_face_locations=locs) if len(locs) == 1 else []
    return [e.tolist() for e in encs], len(locs)


def _dist(a: list[float], b: list[float]) -> float:
    return float(sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5)


class IdentityService:
    def __init__(self, store: Any, box: Any = None, clock=time.time) -> None:
        from core.crypto import box_from_env

        self.store, self._clock = store, clock
        self.box = box if box is not None else box_from_env("JARVIS_IDENTITY_KEY")

    # ------------------------------------------------------------------ helpers
    def _audit(self, owner: str, action: str, detail: str) -> None:
        self.store.audit(str(owner), action, detail[:200])

    def _rec(self, owner: str) -> dict | None:
        return self.store.kv_get(f"identity:{owner}")

    def _templates(self, owner: str) -> list[list[float]]:
        rec = self._rec(owner)
        return json.loads(self.box.decrypt(rec["templates"])) if rec else []

    def _fails(self, owner: str) -> dict:
        return self.store.kv_get(f"identity:fail:{owner}") or {"count": 0, "until": 0}

    def locked(self, owner: str) -> bool:
        return self._fails(owner).get("until", 0) > self._clock()

    # ------------------------------------------------------------------ public API
    def status(self, owner: str) -> dict:
        rec = self._rec(owner)
        return {"face_stack": face_stack_available(), "encryption_key": self.box.enabled, "enrolled": rec is not None,
                "templates": rec["n"] if rec else 0, "enrolled_at": rec["enrolled_at"] if rec else None,
                "consent_recorded": bool(rec and rec.get("consent")), "locked": self.locked(owner),
                "step_up_active": self.session_active(owner), "liveness": "not_implemented", "iris": "unavailable"}

    def enroll_face(self, owner: str, images: list[bytes], consent_text: str) -> dict:
        if not face_stack_available():
            return {"ok": False, "reason": "unavailable", "message": "Face recognition isn't installed here (needs dlib + face_recognition)."}
        if CONSENT_WORDS not in (consent_text or "").lower():
            return {"ok": False, "reason": "consent_required",
                    "message": "I need your explicit consent first. Say: \"I consent to storing my face template\"."}
        if not self.box.enabled:
            return {"ok": False, "reason": "encryption_key_required",
                    "message": "I won't store biometric data unencrypted. Set JARVIS_IDENTITY_KEY first."}
        if len(images) < MIN_ENROLL:
            return {"ok": False, "reason": "too_few_images", "message": f"I need at least {MIN_ENROLL} clear photos of you (different angles/lighting)."}
        templates: list[list[float]] = []
        for i, img in enumerate(images[:MAX_TEMPLATES], 1):
            try:
                encs, n = encode_faces(img)
            except ValueError:
                return {"ok": False, "reason": "unreadable_image", "message": f"Photo {i} couldn't be read."}
            if n != 1:
                return {"ok": False, "reason": "need_exactly_one_face",
                        "message": f"Photo {i} has {n} faces; each enrolment photo must contain only you."}
            templates.append(encs[0])
        worst = max(_dist(a, b) for a in templates for b in templates)
        if worst > CONSISTENCY_MAX:
            self._audit(owner, "identity:enroll_rejected", f"inconsistent faces worst={worst:.2f}")
            return {"ok": False, "reason": "inconsistent_images", "message": "The photos don't all look like the same person, so I rejected the enrolment."}
        now = self._clock()
        self.store.kv_set(f"identity:{owner}", {"templates": self.box.encrypt(json.dumps(templates)), "n": len(templates), "enrolled_at": now,
                                                "consent": {"text": consent_text[:200], "at": now}})
        self.store.kv_set(f"identity:fail:{owner}", {"count": 0, "until": 0})
        self._audit(owner, "identity:enrolled", f"templates={len(templates)} consent=yes")
        return {"ok": True, "templates": len(templates), "message": f"Enrolled with {len(templates)} photos. I stored encrypted face templates, not your photos."}

    def verify_face(self, owner: str, image: bytes) -> dict:
        base = {"liveness": "not_checked", "threshold": THRESHOLD}
        if not face_stack_available():
            return {**base, "status": "unavailable", "message": "Face recognition isn't installed here."}
        if self._rec(owner) is None:
            return {**base, "status": "not_enrolled", "message": "No face is enrolled yet. Use /enroll first."}
        if self.locked(owner):
            self._audit(owner, "identity:verify_locked", "attempt while locked")
            return {**base, "status": "locked", "message": "Too many failed attempts. Face verification is locked for a while."}
        try:
            encs, n = encode_faces(image)
        except ValueError:
            return {**base, "status": "no_face", "message": "I couldn't read that image."}
        if n == 0:
            return {**base, "status": "no_face", "message": "I couldn't find a face in that photo. Try a clearer, front-facing one."}
        if n > 1:
            return {**base, "status": "multiple_faces", "message": f"I see {n} faces. Send a photo of only you."}
        d = min(_dist(encs[0], t) for t in self._templates(owner))
        if d <= THRESHOLD:
            self.store.kv_set(f"identity:fail:{owner}", {"count": 0, "until": 0})
            self.store.kv_set(f"identity:session:{owner}", {"until": self._clock() + STEPUP_SECONDS})
            self._audit(owner, "identity:verified", f"distance={d:.3f}")
            return {**base, "status": "match", "distance": round(d, 3),
                    "message": f"Verified: this matches the enrolled owner (distance {d:.2f}). Step-up is open for {STEPUP_SECONDS // 60} min. "
                               "Note: I can't detect a photo of a photo."}
        f = self._fails(owner)
        count = f["count"] + 1
        until = self._clock() + LOCK_SECONDS if count >= MAX_FAILS else 0
        self.store.kv_set(f"identity:fail:{owner}", {"count": count if not until else 0, "until": until})
        self._audit(owner, "identity:unknown_face", f"distance={d:.3f} failures={count}" + (" LOCKED" if until else ""))
        return {**base, "status": "no_match", "distance": round(d, 3),
                "message": "This face does not match the enrolled owner, so I'm not granting access." + (" Verification is now locked for 15 minutes." if until else "")}

    def session_active(self, owner: str) -> bool:
        s = self.store.kv_get(f"identity:session:{owner}")
        return bool(s and s["until"] > self._clock())

    def end_session(self, owner: str) -> None:
        self.store.kv_set(f"identity:session:{owner}", {"until": 0})

    def delete(self, owner: str) -> dict:
        existed = self._rec(owner) is not None
        for k in (f"identity:{owner}", f"identity:fail:{owner}", f"identity:session:{owner}"):
            self.store.kv_set(k, None)
        self._audit(owner, "identity:deleted", f"existed={existed}")
        return {"ok": True, "deleted": existed}

    @staticmethod
    def iris_status() -> dict:
        return {"status": "unavailable", "reason": "Iris recognition needs near-infrared iris cameras and a vetted algorithm; it is not implemented."}
