"""OAuth for READ-ONLY connections (Google, GitHub): CSRF state, PKCE, encrypted tokens, refresh, revoke.

* No passwords are ever requested or stored: only official OAuth flows (or an owner-supplied read-only token).
* Tokens are encrypted with JARVIS_TOKEN_KEY and kept in the (external) document store, never in local files.
  If the key is missing the connection is refused (fail closed).
* The state is single-use, expires in 10 minutes and is bound to the owner's chat; the code and tokens are never logged.
* Google scopes are read-only. GitHub uses a GitHub App user token (permissions are configured read-only in the app;
  classic OAuth scopes such as `repo` can write, so they are NOT used). A read-only fine-grained token supplied by the
  owner (GITHUB_READONLY_TOKEN) is also supported.
* Google apps in "Testing" status can have short-lived refresh tokens (about 7 days, verify in current Google docs):
  when a refresh fails the connection is marked "needs re-authorization" and /connect <provider> repeats the flow.
"""
from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlencode

from core.crypto import SecretBoxError, token_box

logger = logging.getLogger("aria")
STATES, TOKENS = "oauth_states", "oauth_tokens"
STATE_TTL = 600.0
GOOGLE_READONLY = {
    "gmail": "https://www.googleapis.com/auth/gmail.readonly",
    "calendar": "https://www.googleapis.com/auth/calendar.readonly",
    "drive": "https://www.googleapis.com/auth/drive.metadata.readonly",     # metadata only
}
GOOGLE_OPTIONAL = {"contacts": "https://www.googleapis.com/auth/contacts.readonly"}  # off unless requested

PROVIDERS: dict[str, dict] = {
    "google": dict(auth_url="https://accounts.google.com/o/oauth2/v2/auth", token_url="https://oauth2.googleapis.com/token",
                   revoke_url="https://oauth2.googleapis.com/revoke", pkce=True,
                   client_id_env="GOOGLE_OAUTH_CLIENT_ID", secret_env="GOOGLE_OAUTH_CLIENT_SECRET",
                   extra={"access_type": "offline", "prompt": "consent", "include_granted_scopes": "false"}),
    "github": dict(auth_url="https://github.com/login/oauth/authorize", token_url="https://github.com/login/oauth/access_token",
                   revoke_url="", pkce=False, client_id_env="GITHUB_OAUTH_CLIENT_ID", secret_env="GITHUB_OAUTH_CLIENT_SECRET",
                   extra={}),
}


class OAuthError(Exception):
    """User-safe explanation."""


class NeedsReauth(OAuthError):
    pass


def public_url() -> str:
    return (os.getenv("JARVIS_PUBLIC_URL") or os.getenv("RENDER_EXTERNAL_URL") or "").strip().rstrip("/")


def redirect_uri(provider: str) -> str:
    return f"{public_url()}/oauth/callback/{provider}"


def missing_config(provider: str) -> list[str]:
    cfg = PROVIDERS[provider]
    names = [cfg["client_id_env"], cfg["secret_env"], "JARVIS_TOKEN_KEY"]
    out = [n for n in names if not os.getenv(n, "").strip()]
    if not public_url():
        out.append("JARVIS_PUBLIC_URL (or RENDER_EXTERNAL_URL)")
    return out


def scopes_for(provider: str, options: list[str]) -> list[str]:
    if provider == "google":
        sc = list(GOOGLE_READONLY.values())
        sc += [GOOGLE_OPTIONAL[o] for o in options if o in GOOGLE_OPTIONAL]
        return sc
    return []                      # GitHub App: permissions come from the app's read-only configuration


def _now() -> float:
    return time.time()


class OAuthManager:
    def __init__(self, db: Any, http: Any, clock=_now) -> None:
        self.db, self.http, self._clock = db, http, clock

    # ---------------------------------------------------------------- start
    async def start(self, provider: str, chat_id: str, options: list[str] | None = None) -> str:
        if provider not in PROVIDERS:
            raise OAuthError("I can connect google or github.")
        miss = missing_config(provider)
        if miss:
            raise OAuthError("Not configured yet. Missing: " + ", ".join(miss))
        try:
            token_box().encrypt("probe")          # fail closed before sending the owner anywhere
        except SecretBoxError:
            raise OAuthError("Token encryption is unavailable, so I won't connect anything.")
        cfg = PROVIDERS[provider]
        state = secrets.token_urlsafe(32)
        verifier = secrets.token_urlsafe(64) if cfg["pkce"] else ""
        scopes = scopes_for(provider, options or [])
        await self.db[STATES].delete_many({"chat_id": str(chat_id), "provider": provider})
        await self.db[STATES].insert_one({"state": state, "provider": provider, "chat_id": str(chat_id),
                                          "verifier": verifier, "scopes": scopes, "expires": self._clock() + STATE_TTL,
                                          "used": False})
        params = {"client_id": os.environ[cfg["client_id_env"]], "redirect_uri": redirect_uri(provider),
                  "response_type": "code", "state": state, **cfg["extra"]}
        if scopes:
            params["scope"] = " ".join(scopes)
        if cfg["pkce"]:
            params["code_challenge"] = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
            params["code_challenge_method"] = "S256"
        return f"{cfg['auth_url']}?{urlencode(params)}"

    # ---------------------------------------------------------------- callback
    async def complete(self, provider: str, code: str, state: str) -> str:
        """Exchange the code. Returns the owner's chat_id. Raises OAuthError with a generic message on any problem."""
        rec = await self.db[STATES].find_one({"state": state, "provider": provider}) if state else None
        if rec is None or rec.get("used") or rec["expires"] < self._clock():
            raise OAuthError("This sign-in link is invalid or expired. Send /connect again.")
        await self.db[STATES].update_one({"_id": rec["_id"]}, {"$set": {"used": True}})     # single use
        cfg = PROVIDERS[provider]
        data = {"client_id": os.environ[cfg["client_id_env"]], "client_secret": os.environ[cfg["secret_env"]],
                "code": code, "redirect_uri": redirect_uri(provider), "grant_type": "authorization_code"}
        if cfg["pkce"]:
            data["code_verifier"] = rec["verifier"]
        tok = await self._token_request(cfg["token_url"], data)
        if not tok.get("access_token"):
            raise OAuthError("The provider did not return access. Please try /connect again.")
        await self._save(provider, rec["chat_id"], tok, rec.get("scopes", []))
        await self.db[STATES].delete_one({"_id": rec["_id"]})
        return rec["chat_id"]

    async def _token_request(self, url: str, data: dict) -> dict:
        try:
            resp = await self.http.post(url, data=data, headers={"Accept": "application/json"}, timeout=20.0)
            body = resp.json()
        except Exception as exc:
            logger.warning("[OAuth] token request failed: %s", exc.__class__.__name__)    # never the payload
            raise OAuthError("I couldn't reach the provider. Please try again.")
        if resp.status_code >= 400 or body.get("error"):
            err = str(body.get("error", resp.status_code))
            logger.warning("[OAuth] provider returned error=%s", err[:40])
            if err in ("invalid_grant", "bad_refresh_token", "expired_token"):
                raise NeedsReauth("The authorization is no longer valid.")
            raise OAuthError("The provider refused the request.")
        return body

    # ---------------------------------------------------------------- tokens
    async def _save(self, provider: str, chat_id: str, tok: dict, scopes: list[str]) -> None:
        box = token_box()
        old = await self.get_record(provider)
        payload = {"access_token": tok["access_token"],
                   "refresh_token": tok.get("refresh_token") or (self._plain(old).get("refresh_token") if old else ""),
                   "expires_at": self._clock() + float(tok.get("expires_in", 3600)) if tok.get("expires_in") else 0,
                   "scope": tok.get("scope") or " ".join(scopes)}
        doc = {"provider": provider, "chat_id": str(chat_id), "enc": box.encrypt(json.dumps(payload)),
               "status": "connected", "connected_at": datetime.now(timezone.utc).isoformat(),
               "scopes": (tok.get("scope") or " ".join(scopes)).split()}
        await self.db[TOKENS].update_one({"provider": provider}, {"$set": doc}, upsert=True)

    async def get_record(self, provider: str) -> dict | None:
        return await self.db[TOKENS].find_one({"provider": provider})

    @staticmethod
    def _plain(rec: dict) -> dict:
        try:
            return json.loads(token_box().decrypt(rec["enc"]))
        except (SecretBoxError, KeyError, ValueError):
            return {}

    async def access_token(self, provider: str) -> str:
        """A valid access token, refreshing if needed. Raises OAuthError / NeedsReauth with user-safe messages."""
        rec = await self.get_record(provider)
        if rec is None:
            raise OAuthError(f"{provider.title()} isn't connected. Send /connect {provider}.")
        if rec.get("status") == "needs_reauth":
            raise NeedsReauth(f"{provider.title()} needs re-authorization. Send /connect {provider}.")
        tok = self._plain(rec)
        if not tok.get("access_token"):
            raise OAuthError("I can't read the stored connection (wrong or missing JARVIS_TOKEN_KEY). Send /disconnect then /connect.")
        if tok.get("expires_at") and tok["expires_at"] - self._clock() < 60:
            if not tok.get("refresh_token"):
                await self._mark(provider, "needs_reauth")
                raise NeedsReauth(f"{provider.title()} needs re-authorization. Send /connect {provider}.")
            cfg = PROVIDERS[provider]
            try:
                new = await self._token_request(cfg["token_url"], {
                    "client_id": os.environ[cfg["client_id_env"]], "client_secret": os.environ[cfg["secret_env"]],
                    "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"})
            except NeedsReauth:
                await self._mark(provider, "needs_reauth")
                raise NeedsReauth(f"{provider.title()} needs re-authorization (the saved permission expired or was revoked). "
                                  f"Send /connect {provider}.")
            await self._save(provider, rec["chat_id"], new, rec.get("scopes", []))
            tok = self._plain(await self.get_record(provider))
        return tok["access_token"]

    async def _mark(self, provider: str, status: str) -> None:
        await self.db[TOKENS].update_one({"provider": provider}, {"$set": {"status": status}})

    # ---------------------------------------------------------------- disconnect / status
    async def disconnect(self, provider: str) -> str:
        rec = await self.get_record(provider)
        if rec is None:
            return f"{provider.title()} wasn't connected."
        tok = self._plain(rec)
        revoked = False
        cfg = PROVIDERS[provider]
        try:
            if provider == "google" and tok.get("access_token"):
                r = await self.http.post(cfg["revoke_url"], data={"token": tok.get("refresh_token") or tok["access_token"]},
                                         timeout=15.0)
                revoked = r.status_code == 200
            elif provider == "github" and tok.get("access_token") and os.getenv(cfg["client_id_env"]):
                r = await self.http.request("DELETE", f"https://api.github.com/applications/{os.environ[cfg['client_id_env']]}/token",
                                            json={"access_token": tok["access_token"]},
                                            auth=(os.environ[cfg["client_id_env"]], os.getenv(cfg["secret_env"], "")), timeout=15.0)
                revoked = r.status_code in (200, 204)
        except Exception as exc:
            logger.warning("[OAuth] revoke call failed: %s", exc.__class__.__name__)
        await self.db[TOKENS].delete_many({"provider": provider})        # always delete locally
        return (f"{provider.title()} disconnected: the permission was revoked at the provider and my copy is deleted."
                if revoked else f"{provider.title()} disconnected and my copy of the token is deleted. I couldn't confirm "
                                f"revocation at the provider, so also remove JARVIS under your {provider.title()} account's "
                                "connected apps to be sure.")

    async def status_lines(self) -> list[str]:
        lines = []
        for p in PROVIDERS:
            miss = missing_config(p)
            rec = await self.get_record(p)
            if rec:
                state = "needs re-authorization (send /connect " + p + ")" if rec.get("status") == "needs_reauth" else "connected"
                lines.append(f"{p}: {state}, read-only, since {rec.get('connected_at', '?')[:10]}; permissions: "
                             + ", ".join(s.rsplit("/", 1)[-1] for s in rec.get("scopes", [])) if rec.get("scopes") else f"{p}: {state}")
            elif miss:
                lines.append(f"{p}: not configured (missing {', '.join(miss)})")
            else:
                lines.append(f"{p}: not connected (send /connect {p})")
        if os.getenv("GITHUB_READONLY_TOKEN", "").strip():
            lines.append("github (read-only token from your environment): available")
        return lines
