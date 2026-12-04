"""Repository understanding through the GitHub READ-ONLY API: bounded fetch, in-memory FTS5 index, nothing written to disk.

Limits: 40 text files, 40 KB each, 300 KB total; binary/vendor paths skipped. The index lives only for the request.
Repository content is untrusted DATA: it is quoted back, never executed and never treated as instructions.
"""
from __future__ import annotations

import base64
import re
import sqlite3
from typing import Any

from core.google_github import Connected, _get
from core.oauth import OAuthError

MAX_FILES, MAX_FILE, MAX_TOTAL = 40, 40_000, 300_000
_TEXT = re.compile(r"\.(py|js|ts|tsx|jsx|java|kt|c|h|cpp|hpp|cs|go|rs|rb|php|sql|md|txt|json|yml|yaml|toml|cfg|ini|sh|html|css)$", re.I)
_SKIP = re.compile(r"(^|/)(node_modules|vendor|dist|build|\.git|__pycache__|\.venv|venv)/|(\.min\.|package-lock|yarn\.lock|poetry\.lock)", re.I)


def build_index(files: dict[str, str]) -> sqlite3.Connection:
    con = sqlite3.connect(":memory:")
    con.execute("CREATE VIRTUAL TABLE docs USING fts5(path, body, tokenize='porter unicode61')")
    for path, text in files.items():
        for i in range(0, len(text), 1200):
            con.execute("INSERT INTO docs(path, body) VALUES (?, ?)", (path, text[i:i + 1200]))
    return con


def query(con: sqlite3.Connection, question: str, k: int = 4) -> list[tuple[str, str]]:
    words = [w for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", question.lower()) if w not in
             {"the", "and", "what", "does", "how", "where", "which", "this", "that", "with", "for", "repo", "code", "file"}]
    if not words:
        return []
    q = " OR ".join(f'"{w}"' for w in words[:8])
    try:
        rows = con.execute("SELECT path, snippet(docs, 1, '', '', ' … ', 28) FROM docs WHERE docs MATCH ? ORDER BY bm25(docs, 4.0, 1.0) LIMIT ?",
                           (q, k * 3)).fetchall()
    except sqlite3.OperationalError:
        return []
    seen, out = set(), []
    for p, s in rows:
        if p not in seen:
            seen.add(p)
            out.append((p, s))
    return out[:k]


async def fetch_files(conn: Connected, repo: str) -> dict[str, str]:
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}", repo or ""):
        raise OAuthError("Use the form owner/name, for example psf/requests.")
    tok = await conn._token("github")
    tree = await _get(conn.http, "github", f"https://api.github.com/repos/{repo}/git/trees/HEAD", tok, {"recursive": "1"})
    entries = [e for e in tree.get("tree", []) if e.get("type") == "blob" and _TEXT.search(e["path"]) and not _SKIP.search(e["path"])
               and e.get("size", 0) <= MAX_FILE]
    entries.sort(key=lambda e: (0 if re.search(r"readme", e["path"], re.I) else 1, e.get("size", 0)))
    files, total = {}, 0
    for e in entries[:MAX_FILES]:
        if total + e.get("size", 0) > MAX_TOTAL:
            break
        data = await _get(conn.http, "github", f"https://api.github.com/repos/{repo}/contents/{e['path']}", tok)
        if data.get("encoding") == "base64":
            text = base64.b64decode(data["content"]).decode("utf-8", "ignore")
            files[e["path"]] = text
            total += len(text)
    return files


async def ask(conn: Connected, repo: str, question: str) -> str:
    files = await fetch_files(conn, repo)
    if not files:
        return "I couldn't read any text files from that repository (empty, private without access, or too large)."
    hits = query(build_index(files), question)
    head = f"Looked at {len(files)} files of {repo} (read-only, in memory, size-limited)."
    if not hits:
        return head + "\nNothing in those files matched your question."
    return head + "\n" + "\n".join(f"• {p}: {s.strip()[:220]}" for p, s in hits) + \
        "\n(Repository text is quoted as data. I never run it.)"
