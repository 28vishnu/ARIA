import gzip
import hashlib
import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_knowledge_pack as builder  # noqa: E402


def run_script(name, env_extra, tmp_path, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith(("KNOWLEDGE_PACK", "TELEGRAM", "JARVIS_", "ALLOWED"))}
    env.update(env_extra)
    return subprocess.run([sys.executable, str(ROOT / "scripts" / name), *args], capture_output=True, text=True,
                          env=env, cwd=tmp_path, timeout=300)


@pytest.fixture(scope="module")
def good_pack(tmp_path_factory):
    p = tmp_path_factory.mktemp("srcpack") / "pack.db"
    assert builder.main(["--source", "seed", "--out", str(p)]) == 0
    return p


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def fetch(tmp_path, **env):
    dest = tmp_path / "out" / "knowledge.db"
    r = run_script("fetch_knowledge_pack.py", {"JARVIS_KNOWLEDGE_DB": str(dest), **env}, tmp_path)
    return r, dest


def test_fetch_installs_pack_from_url_with_checksum(tmp_path, good_pack):
    r, dest = fetch(tmp_path, KNOWLEDGE_PACK_URL=good_pack.as_uri(), KNOWLEDGE_PACK_SHA256=sha(good_pack))
    assert r.returncode == 0 and "installed pack from URL" in r.stdout and dest.exists()


def test_fetch_handles_gzip(tmp_path, good_pack):
    gz = tmp_path / "pack.db.gz"
    gz.write_bytes(gzip.compress(good_pack.read_bytes()))
    r, dest = fetch(tmp_path, KNOWLEDGE_PACK_URL=gz.as_uri(), KNOWLEDGE_PACK_SHA256=sha(gz))
    assert r.returncode == 0 and "installed pack from URL" in r.stdout and dest.exists()


def test_fetch_checksum_mismatch_falls_back_to_seed_loudly(tmp_path, good_pack):
    r, dest = fetch(tmp_path, KNOWLEDGE_PACK_URL=good_pack.as_uri(), KNOWLEDGE_PACK_SHA256="0" * 64)
    assert r.returncode == 0 and "SHA256 mismatch" in r.stdout and "FALLING BACK" in r.stdout
    assert dest.exists()


def test_fetch_rejects_garbage_file(tmp_path):
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"not a pack" * 100)
    r, dest = fetch(tmp_path, KNOWLEDGE_PACK_URL=junk.as_uri())
    assert r.returncode == 0 and "not a valid knowledge pack" in r.stdout and "FALLING BACK" in r.stdout


def test_fetch_unreachable_url_and_no_url_fall_back(tmp_path):
    r, dest = fetch(tmp_path, KNOWLEDGE_PACK_URL=(tmp_path / "missing.db").as_uri())
    assert r.returncode == 0 and "FALLING BACK" in r.stdout and dest.exists()
    r2, dest2 = fetch(tmp_path / "b" if (tmp_path / "b").mkdir() is None else tmp_path)
    assert r2.returncode == 0 and "not set" in r2.stdout


def test_fetch_is_a_noop_when_pack_already_present(tmp_path, good_pack):
    dest = tmp_path / "k.db"
    dest.write_bytes(good_pack.read_bytes())
    r = run_script("fetch_knowledge_pack.py", {"JARVIS_KNOWLEDGE_DB": str(dest)}, tmp_path)
    assert "already present" in r.stdout


# ---------------------------------------------------------------- repository invariants
def test_runtime_requirements_are_lean_and_pinned():
    lines = [l.split("#")[0].strip() for l in (ROOT / "requirements.txt").read_text().splitlines()]
    reqs = [l for l in lines if l]
    assert reqs and all("==" in l for l in reqs), "every runtime requirement must be pinned"
    names = {re.split(r"[=<>\[]", l)[0].lower() for l in reqs}
    assert not names & {"torch", "chromadb", "sentence-transformers", "rapidocr-onnxruntime", "edge-tts",
                        "pytest", "pytest-asyncio"}
    assert len(names) == len(reqs), "duplicate requirement"
    assert "sympy" in names


def test_dockerfile_is_lean_single_worker_and_non_root():
    d = (ROOT / "Dockerfile").read_text()
    assert "FROM python:3.12-slim" in d and "--workers 1" in d
    assert "USER ${APP_UID}:${APP_GID}" in d and "useradd --uid" in d              # explicit non-root UID/GID
    assert d.index("chown -R jarvis:jarvis /app") < d.index("USER ${APP_UID}")     # ownership fixed BEFORE dropping privileges
    assert "JARVIS_DATA_DIR=/app/data" in d
    assert "ARIA_STRICT_NO_LLM=1" in d and "JARVIS_ENABLE_VECTOR=0" in d
    assert "fetch_knowledge_pack.py" in d and "requirements.txt" in d
    assert "requirements-optional" not in d and "COPY .env" not in d and "apt-get" not in d


def test_dockerignore_excludes_secrets_and_local_data():
    ig = (ROOT / ".dockerignore").read_text().split()
    for pat in (".env", "venv", "data/*.sqlite*", "data/*.db", "aria_vectors", "*.keystore", "token.json"):
        assert pat in ig


def test_render_blueprint_is_free_tier_and_has_no_secret_values():
    y = (ROOT / "render.yaml").read_text()
    assert "plan: free" in y and "healthCheckPath: /health" in y and "runtime: docker" in y
    for key in ("TELEGRAM_TOKEN", "ALLOWED_TELEGRAM_USER_ID", "MONGODB_URI"):
        block = re.search(rf"- key: {key}[^\n]*\n\s+(\w+): ", y)
        assert block and block.group(1) == "sync", f"{key} must be sync: false (secret)"
    assert not re.search(r"\d{6,}:[\w-]{20,}", y) and "mongodb+srv" not in y


def test_env_example_lists_new_names_without_values():
    names = {l.split("=")[0] for l in (ROOT / ".env.example").read_text().splitlines() if "=" in l and not l.startswith("#")}
    assert {"JARVIS_DB_PATH", "JARVIS_TELEGRAM_MODE", "ARIA_STRICT_NO_LLM", "JARVIS_ENABLE_WEB"} <= names


# ---------------------------------------------------------------- doctor / owner alias
def test_owner_alias(monkeypatch):
    from core.telegram_setup import apply_owner_alias
    monkeypatch.delenv("ALLOWED_TELEGRAM_USER_ID", raising=False)
    monkeypatch.setenv("JARVIS_OWNER_IDS", "111, 222")
    assert apply_owner_alias() == "111" and os.environ["ALLOWED_TELEGRAM_USER_ID"] == "111"
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_ID", "999")
    assert apply_owner_alias() == "999"                      # legacy name wins
    monkeypatch.delenv("ALLOWED_TELEGRAM_USER_ID")
    monkeypatch.setenv("JARVIS_OWNER_IDS", "abc; DROP")
    assert apply_owner_alias() == ""                         # junk is ignored: fail closed


def test_doctor_reports_names_never_values(tmp_path, good_pack):
    secret = "123456:VERY-SECRET-TOKEN-VALUE"
    r = run_script("doctor.py", {"TELEGRAM_TOKEN": secret, "JARVIS_OWNER_IDS": "42",
                                 "JARVIS_DB_PATH": str(tmp_path / "d.db"),
                                 "JARVIS_KNOWLEDGE_DB": str(good_pack)}, tmp_path)
    n = sqlite3.connect(good_pack).execute("SELECT count(*) FROM docs").fetchone()[0]
    assert r.returncode == 0 and "Ready to run" in r.stdout and f"{n} articles" in r.stdout
    assert secret not in r.stdout + r.stderr


def test_doctor_fails_listing_missing_names(tmp_path):
    r = run_script("doctor.py", {"JARVIS_DB_PATH": str(tmp_path / "d.db")}, tmp_path)
    assert r.returncode == 1 and "TELEGRAM_TOKEN" in r.stdout and "NOT READY" in r.stdout


def test_set_webhook_requires_token_and_https(tmp_path):
    r = run_script("set_webhook.py", {}, tmp_path, "--info")
    assert r.returncode != 0 and "TELEGRAM_TOKEN" in r.stderr
    r2 = run_script("set_webhook.py", {"TELEGRAM_TOKEN": "1:abc"}, tmp_path, "http://insecure.example")
    assert r2.returncode != 0 and "https" in r2.stderr


def test_dockerfile_precompiles_bytecode_and_keeps_it():
    d = (ROOT / "Dockerfile").read_text()
    assert "compileall" in d and "PYTHONDONTWRITEBYTECODE" not in d   # cold starts stay fast on 0.1 CPU
