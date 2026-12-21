import pytest
from pathlib import Path
from core.configuration import load_config

SECRETS = {"MONGODB_URI": "mongodb://u:pw@h/x", "GROQ_API_KEY": "gsk_SECRETVALUE",
           "TELEGRAM_TOKEN": "123:SECRETTOKEN", "TAVILY_API_KEY": "tvly-SECRET"}


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    for n in ["MONGODB_URI", "JARVIS_USE_MONGO", "ARIA_STRICT_NO_LLM", "JARVIS_ENABLE_WEB",
              "JARVIS_DB_PATH", "JARVIS_TELEGRAM_MODE", "JARVIS_TIMEOUT", "AR_TIMEOUT"] + list(SECRETS):
        monkeypatch.delenv(n, raising=False)


def test_defaults_are_local_first():
    c = load_config()
    assert (c.use_mongo, c.strict_no_llm, c.enable_web) == (False, True, False)
    assert Path(c.db_path).is_absolute() and Path(c.db_path).name == "jarvis.db" and c.telegram_mode == "webhook"   # cwd-independent (core/paths.py)
    assert c.mongodb_uri == "" and c.validate() == []


def test_legacy_behaviour_mongo_uri_alone_still_enables_mongo(monkeypatch):
    monkeypatch.setenv("MONGODB_URI", "mongodb://h/x")
    assert load_config().use_mongo is True


def test_mongo_flag_zero_overrides_uri(monkeypatch):
    monkeypatch.setenv("MONGODB_URI", "mongodb://h/x")
    monkeypatch.setenv("JARVIS_USE_MONGO", "0")
    c = load_config()
    assert c.use_mongo is False and c.mongodb_uri == ""


def test_secrets_never_appear_in_repr_or_str(monkeypatch):
    for k, v in SECRETS.items():
        monkeypatch.setenv(k, v)
    c = load_config()
    text = repr(c) + str(c)
    for v in SECRETS.values():
        assert v not in text
    assert "SECRET" not in text and "pw@" not in text


def test_bad_values_fall_back_without_crashing(monkeypatch):
    monkeypatch.setenv("JARVIS_TELEGRAM_MODE", "carrier-pigeon")
    monkeypatch.setenv("JARVIS_TIMEOUT", "abc")
    monkeypatch.setenv("ARIA_STRICT_NO_LLM", "maybe")
    c = load_config()
    assert c.telegram_mode == "webhook" and c.timeout_seconds == 15.0 and c.strict_no_llm is True


def test_polling_and_overrides(monkeypatch):
    monkeypatch.setenv("JARVIS_TELEGRAM_MODE", "POLLING")
    monkeypatch.setenv("JARVIS_DB_PATH", "x/y.db")
    monkeypatch.setenv("ARIA_STRICT_NO_LLM", "0")
    c = load_config()
    assert (c.telegram_mode, c.db_path, c.strict_no_llm) == ("polling", "x/y.db", False)
