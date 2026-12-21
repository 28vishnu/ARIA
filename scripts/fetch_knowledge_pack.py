#!/usr/bin/env python
"""Docker build step: install the knowledge pack at data/knowledge.db.

  KNOWLEDGE_PACK_URL     https URL of a pack (.db, .db.gz or .db.zst), e.g. a GitHub Release asset
  KNOWLEDGE_PACK_SHA256  checksum of THAT downloaded file (optional but strongly recommended)

If the URL is unset, the download fails, the checksum is wrong, or the file is not a valid pack,
the bundled SEED pack is built instead so the bot still runs. The fallback is announced loudly.
The build never fails because of the network; it only fails if even the seed pack cannot be built.
"""
from __future__ import annotations

import gzip
import hashlib
import os
import shutil
import sqlite3
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
DEST = Path(os.getenv("JARVIS_KNOWLEDGE_DB") or ROOT / "data" / "knowledge.db")
UA = "JARVIS-build/1.0"


def valid_pack(path: Path) -> bool:
    try:
        con = sqlite3.connect(f"file:{path.resolve().as_posix()}?mode=ro", uri=True)
        n = con.execute("SELECT count(*) FROM docs").fetchone()[0]
        con.execute("SELECT count(*) FROM chunks_fts LIMIT 1").fetchone()
        con.close()
        return n > 0
    except Exception:
        return False


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def download(url: str, dest: Path, attempts: int = 3) -> None:
    last = None
    for i in range(1, attempts + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=60) as r, dest.open("wb") as out:
                shutil.copyfileobj(r, out, 1 << 20)
            return
        except Exception as exc:
            last = exc
            time.sleep(min(2 ** i, 10))
    raise RuntimeError(f"download failed: {last.__class__.__name__}")


def install_from_url(url: str, sha: str, dest: Path) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        raw = Path(tmp) / "asset"
        download(url, raw)
        if sha and sha256_of(raw).lower() != sha.lower():
            raise RuntimeError("SHA256 mismatch")
        db = Path(tmp) / "pack.db"
        if url.endswith(".gz"):
            with gzip.open(raw, "rb") as src, db.open("wb") as out:
                shutil.copyfileobj(src, out, 1 << 20)
        elif url.endswith(".zst"):
            import zstandard  # build-time only dependency: pip install zstandard
            with raw.open("rb") as src, db.open("wb") as out:
                zstandard.ZstdDecompressor().copy_stream(src, out)
        else:
            shutil.copyfile(raw, db)
        if not valid_pack(db):
            raise RuntimeError("downloaded file is not a valid knowledge pack")
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(db), str(dest))


def build_seed(dest: Path) -> None:
    import build_knowledge_pack
    if build_knowledge_pack.main(["--source", "seed", "--out", str(dest)]) != 0 or not valid_pack(dest):
        raise SystemExit("FATAL: could not build the bundled seed knowledge pack")


def _write_manifest_best_effort(dest: Path) -> None:
    try:
        sys.path.insert(0, str(ROOT))
        from brain.knowledge.pack_manifest import write_manifest
        write_manifest(dest)
    except Exception as exc:
        print(f"[knowledge] WARNING: manifest not written ({exc.__class__.__name__})")


def main() -> int:
    url = os.getenv("KNOWLEDGE_PACK_URL", "").strip()
    sha = os.getenv("KNOWLEDGE_PACK_SHA256", "").strip()
    if DEST.exists() and valid_pack(DEST):
        print(f"[knowledge] pack already present at {DEST}; nothing to do")
        return 0
    if url:
        try:
            install_from_url(url, sha, DEST)
            _write_manifest_best_effort(DEST)
            print(f"[knowledge] installed pack from URL ({DEST.stat().st_size / 1e6:.1f} MB)")
            return 0
        except Exception as exc:
            print(f"[knowledge] WARNING: could not install the pack from KNOWLEDGE_PACK_URL ({exc}).")
    else:
        print("[knowledge] KNOWLEDGE_PACK_URL is not set.")
    print("[knowledge] FALLING BACK to the small bundled SEED pack (62 articles). "
          "Set KNOWLEDGE_PACK_URL for the full pack.")
    build_seed(DEST)
    _write_manifest_best_effort(DEST)
    print(f"[knowledge] seed pack ready at {DEST}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
