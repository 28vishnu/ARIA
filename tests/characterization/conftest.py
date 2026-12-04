import pytest

OWNER = "424242"


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    """Empty configuration: no Mongo, no LLM keys, no Telegram token."""
    for name in ("MONGODB_URI", "TELEGRAM_WEBHOOK_SECRET", "TELEGRAM_BOT_TOKEN",
                 "GROQ_API_KEY", "GEMINI_API_KEY", "TAVILY_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ALLOWED_TELEGRAM_USER_ID", OWNER)
    monkeypatch.setenv("ARIA_STRICT_NO_LLM", "1")
    monkeypatch.setenv("JARVIS_DB_PATH", str(tmp_path / "jarvis.db"))
    return monkeypatch


def update(update_id, user_id=OWNER, text="hello"):
    uid = int(user_id)
    return {"update_id": update_id,
            "message": {"chat": {"id": uid}, "from": {"id": uid}, "text": text}}
