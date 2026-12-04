"""READ-ONLY clients for Gmail, Google Calendar, Google Drive (metadata) and GitHub.

Hard guarantees (enforced in code, not by convention):
  * Only HTTP GET is ever issued, and only to an allowlisted host + path prefix per service.
  * No send, delete, modify, label, share, comment, push or write endpoint exists in this module.
  * Tokens come from OAuthManager (encrypted at rest); they are never logged or returned.
Emails are fetched on demand and returned to the caller; this module never persists message bodies.
"""
from __future__ import annotations

import base64
import logging
import os
import re
from typing import Any

from core.oauth import NeedsReauth, OAuthError, OAuthManager

logger = logging.getLogger("aria")
ALLOWED = {
    "gmail": ("https://gmail.googleapis.com/gmail/v1/users/me/",),
    "calendar": ("https://www.googleapis.com/calendar/v3/",),
    "drive": ("https://www.googleapis.com/drive/v3/files",),
    "github": ("https://api.github.com/",),
}
MAX_BYTES = 1_000_000


class ReadOnlyViolation(Exception):
    pass


async def _get(http: Any, service: str, url: str, token: str, params: dict | None = None) -> dict:
    if not any(url.startswith(p) for p in ALLOWED[service]):
        raise ReadOnlyViolation(f"URL is outside the read-only allowlist for {service}")
    if re.search(r"/(send|trash|untrash|modify|delete|batchDelete|batchModify|import|insert|watch|forward|labels|drafts)(/|\?|$)", url, re.I):
        raise ReadOnlyViolation("write-style endpoints are never called")
    resp = await http.get(url, params=params, headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                          timeout=20.0)
    if resp.status_code in (401, 403):
        raise NeedsReauth(f"{service.title()} refused the saved permission (expired, revoked, or the scope is missing).")
    if resp.status_code == 429:
        raise OAuthError(f"{service.title()} is rate limiting me. Try again in a minute.")
    if resp.status_code >= 400:
        raise OAuthError(f"{service.title()} returned an error ({resp.status_code}).")
    return resp.json()


class Connected:
    def __init__(self, oauth: OAuthManager) -> None:
        self.oauth, self.http = oauth, oauth.http

    async def _token(self, provider: str) -> str:
        if provider == "github" and not await self.oauth.get_record("github") and os.getenv("GITHUB_READONLY_TOKEN", "").strip():
            return os.environ["GITHUB_READONLY_TOKEN"].strip()
        return await self.oauth.access_token(provider)

    # ---------------------------------------------------------------- Gmail
    async def gmail_search(self, query: str = "", limit: int = 10) -> list[dict]:
        tok = await self._token("google")
        base = ALLOWED["gmail"][0]
        listing = await _get(self.http, "gmail", base + "messages", tok, {"q": query, "maxResults": min(limit, 25)})
        out = []
        for ref in listing.get("messages", [])[: min(limit, 25)]:
            m = await _get(self.http, "gmail", base + f"messages/{ref['id']}", tok,
                           {"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]})
            h = {x["name"].lower(): x["value"] for x in m.get("payload", {}).get("headers", [])}
            out.append({"id": m["id"], "from": h.get("from", ""), "subject": h.get("subject", "(no subject)"),
                        "date": h.get("date", ""), "snippet": m.get("snippet", "")})
        return out

    async def gmail_body(self, message_id: str) -> dict:
        """On-demand full message (processed in memory by the caller, never stored)."""
        if not re.fullmatch(r"[A-Za-z0-9_-]{6,64}", message_id or ""):
            raise OAuthError("That doesn't look like a message id.")
        tok = await self._token("google")
        m = await _get(self.http, "gmail", ALLOWED["gmail"][0] + f"messages/{message_id}", tok, {"format": "full"})
        h = {x["name"].lower(): x["value"] for x in m.get("payload", {}).get("headers", [])}

        def walk(part: dict) -> str:
            if part.get("mimeType", "").startswith("text/plain") and part.get("body", {}).get("data"):
                return base64.urlsafe_b64decode(part["body"]["data"] + "===").decode("utf-8", "ignore")
            return "\n".join(walk(p) for p in part.get("parts", []))
        body = walk(m.get("payload", {})) or m.get("snippet", "")
        return {"id": m["id"], "from": h.get("from", ""), "subject": h.get("subject", ""), "date": h.get("date", ""),
                "body": body[:20_000]}

    # ---------------------------------------------------------------- Calendar
    async def calendar_events(self, time_min: str, time_max: str, limit: int = 15) -> list[dict]:
        tok = await self._token("google")
        data = await _get(self.http, "calendar", ALLOWED["calendar"][0] + "calendars/primary/events", tok,
                          {"timeMin": time_min, "timeMax": time_max, "singleEvents": "true", "orderBy": "startTime",
                           "maxResults": min(limit, 50)})
        return [{"title": e.get("summary", "(no title)"), "start": (e.get("start") or {}).get("dateTime") or (e.get("start") or {}).get("date", ""),
                 "end": (e.get("end") or {}).get("dateTime") or (e.get("end") or {}).get("date", ""),
                 "location": e.get("location", "")} for e in data.get("items", [])]

    # ---------------------------------------------------------------- Drive (metadata only)
    async def drive_files(self, query: str = "", limit: int = 10) -> list[dict]:
        tok = await self._token("google")
        params = {"pageSize": min(limit, 25), "fields": "files(id,name,mimeType,modifiedTime,owners(displayName))",
                  "orderBy": "modifiedTime desc"}
        if query:
            params["q"] = "name contains '" + query.replace("\\", "").replace("'", "") + "' and trashed = false"
        data = await _get(self.http, "drive", ALLOWED["drive"][0], tok, params)
        return [{"name": f["name"], "type": f.get("mimeType", ""), "modified": f.get("modifiedTime", "")} for f in data.get("files", [])]

    # ---------------------------------------------------------------- GitHub
    async def github_repos(self, limit: int = 10) -> list[dict]:
        tok = await self._token("github")
        data = await _get(self.http, "github", "https://api.github.com/user/repos", tok,
                          {"per_page": min(limit, 30), "sort": "pushed"})
        return [{"name": r["full_name"], "private": r.get("private", False), "description": r.get("description") or "",
                 "pushed": r.get("pushed_at", ""), "open_issues": r.get("open_issues_count", 0)} for r in data] if isinstance(data, list) else []

    async def github_issues(self, repo: str, state: str = "open", limit: int = 10) -> list[dict]:
        if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}", repo or ""):
            raise OAuthError("Use the form owner/name, for example psf/requests.")
        tok = await self._token("github")
        data = await _get(self.http, "github", f"https://api.github.com/repos/{repo}/issues", tok,
                          {"state": state if state in ("open", "closed", "all") else "open", "per_page": min(limit, 30)})
        return [{"number": i["number"], "title": i["title"], "pull_request": "pull_request" in i,
                 "updated": i.get("updated_at", "")} for i in data] if isinstance(data, list) else []
