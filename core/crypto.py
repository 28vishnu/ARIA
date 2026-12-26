"""Encryption at rest for memory and tokens (Fernet from the `cryptography` package; no home-made crypto).

* JARVIS_MEMORY_KEY encrypts long-term memory; JARVIS_TOKEN_KEY encrypts OAuth tokens (R7).
* The passphrase is stretched with PBKDF2-HMAC-SHA256 (200k iterations) into a Fernet key. Losing the
  passphrase makes the data unreadable by design: there is no recovery.
* Fails CLOSED: if a key is configured but encryption cannot run, callers get an error and must not
  fall back to storing plaintext.
* Values are never logged.
"""
from __future__ import annotations

import base64
import functools
import hashlib
import os

PREFIX = "enc:v1:"
_SALT = b"jarvis-secretbox-v1"


class SecretBoxError(Exception):
    """Encryption/decryption failed (wrong key, corrupted data, or missing dependency)."""


class SecretBox:
    def __init__(self, passphrase: str | None) -> None:
        self.enabled = bool((passphrase or "").strip())
        self._fernet = None
        if self.enabled:
            try:
                from cryptography.fernet import Fernet
            except ImportError as exc:
                raise SecretBoxError("an encryption key is set but the 'cryptography' package is missing") from exc
            raw = hashlib.pbkdf2_hmac("sha256", passphrase.strip().encode(), _SALT, 200_000, 32)
            self._fernet = Fernet(base64.urlsafe_b64encode(raw))

    def encrypt(self, text: str) -> str:
        if not self.enabled:
            return text
        return PREFIX + self._fernet.encrypt(text.encode()).decode()  # type: ignore[union-attr]

    def decrypt(self, value: str) -> str:
        if not value.startswith(PREFIX):
            return value                      # plaintext written before a key was configured
        if not self.enabled:
            raise SecretBoxError("data is encrypted but no key is configured")
        try:
            return self._fernet.decrypt(value[len(PREFIX):].encode()).decode()  # type: ignore[union-attr]
        except Exception as exc:
            raise SecretBoxError("wrong key or corrupted data") from exc

    @staticmethod
    def is_encrypted(value: str) -> bool:
        return value.startswith(PREFIX)


@functools.lru_cache(maxsize=8)
def _cached(passphrase: str) -> SecretBox:
    return SecretBox(passphrase)


def box_from_env(var: str) -> SecretBox:
    return _cached(os.getenv(var, "").strip())


def memory_box() -> SecretBox:
    return box_from_env("JARVIS_MEMORY_KEY")


def token_box() -> SecretBox:
    return box_from_env("JARVIS_TOKEN_KEY")
