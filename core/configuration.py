from core import paths as _paths
import logging
import os
from dataclasses import dataclass, field, fields

_log = logging.getLogger("aria")

_SECRET_FIELDS = frozenset({
    "mongodb_uri", "groq_api_key", "gemini_api_key", "openrouter_api_key",
    "mistral_api_key", "tavily_api_key", "telegram_token",
})
_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"0", "false", "no", "off", ""}

APP_NAME = "JARVIS"
APP_FULL_NAME = "JUST A RATHER VERY INTELLIGENT SYSTEM"


def _setting(name: str, legacy_name: str | None = None, default: str = "") -> str:
    """Read the JARVIS setting first, retaining the previous name as fallback."""
    value = os.getenv(name)
    if value is None and legacy_name:
        value = os.getenv(legacy_name)
    return default if value is None else value


def _flag(name: str, default: bool) -> bool:
    """Parse a boolean env var; unknown text falls back to the default (never crashes)."""
    raw = os.getenv(name)
    if raw is None:
        return default
    v = raw.strip().lower()
    if v in _TRUE:
        return True
    if v in _FALSE:
        return False
    _log.warning("[Config] %s has an unrecognised value; using default %s", name, default)
    return default


@dataclass
class AppConfig:
    environment: str
    mongodb_uri: str

    # LLM providers
    groq_api_key: str
    gemini_api_key: str
    openrouter_api_key: str
    mistral_api_key: str

    # LLM models
    groq_model: str
    gemini_model: str
    openrouter_model: str
    mistral_model: str

    # External services
    tavily_api_key: str
    telegram_token: str

    # Runtime
    vector_persist_path: str
    log_level: str
    timeout_seconds: float
    permission_mode: str

    # Local-first flags (all have safe defaults)
    use_mongo: bool = False          # JARVIS_USE_MONGO; unset = auto (on only if MONGODB_URI is set)
    strict_no_llm: bool = True       # ARIA_STRICT_NO_LLM, default on
    enable_web: bool = False         # JARVIS_ENABLE_WEB
    db_path: str = ""  # JARVIS_DB_PATH
    telegram_mode: str = "webhook"   # JARVIS_TELEGRAM_MODE: webhook | polling
    knowledge_db: str = ""  # JARVIS_KNOWLEDGE_DB: read-only FTS5 knowledge pack
    platform: str = "local"          # JARVIS_PLATFORM: render | oracle | local (auto-detected)
    profile: str = "local-full"      # JARVIS_PROFILE: render-free | local-full (auto on Render)
    enable_vector: bool = False      # JARVIS_ENABLE_VECTOR: ChromaDB (heavy; off on Render free tier)
    jarvis_env: str = "development"  # JARVIS_ENV: development | staging | production
    security_strict: bool = True     # JARVIS_SECURITY_STRICT: default on
    require_persistence: bool = False  # JARVIS_REQUIRE_PERSISTENCE: fail /ready if persistence unavailable
    storage_driver: str = "local"    # JARVIS_STORAGE_DRIVER: local | s3
    allowed_origins: tuple[str, ...] = (
        "http://localhost:3000",
        "https://ariaintel.vercel.app",
        "https://ariaassisant.vercel.app",
        "https://aria-frontend.vercel.app",
    )

    def __repr__(self) -> str:
        parts = []
        for f in fields(self):
            v = getattr(self, f.name)
            if f.name in _SECRET_FIELDS:
                v = "***set***" if v else "(empty)"
            parts.append(f"{f.name}={v!r}")
        return "AppConfig(" + ", ".join(parts) + ")"

    __str__ = __repr__

    def validate(self) -> list[str]:
        """Return human-readable problems; callers log them (startup never crashes on config)."""
        problems = []
        if self.telegram_mode not in ("webhook", "polling"):
            problems.append(f"JARVIS_TELEGRAM_MODE={self.telegram_mode!r} invalid; use webhook or polling")
        if self.timeout_seconds <= 0:
            problems.append("JARVIS_TIMEOUT must be > 0")
        if self.use_mongo and not self.mongodb_uri:
            problems.append("Mongo enabled but MONGODB_URI is empty; running on SQLite")
        return problems


def _timeout() -> float:
    try:
        return float(_setting("JARVIS_TIMEOUT", "AR_TIMEOUT", "15.0"))
    except ValueError:
        _log.warning("[Config] JARVIS_TIMEOUT is not a number; using 15.0")
        return 15.0


def load_config() -> AppConfig:
    mongodb_uri = os.getenv("MONGODB_URI", "")
    use_mongo = _flag("JARVIS_USE_MONGO", bool(mongodb_uri.strip()))
    mode = os.getenv("JARVIS_TELEGRAM_MODE", "webhook").strip().lower() or "webhook"
    cfg = _build(mongodb_uri if use_mongo else "")
    cfg.use_mongo = bool(use_mongo and mongodb_uri.strip())
    cfg.strict_no_llm = _flag("ARIA_STRICT_NO_LLM", True)
    cfg.enable_web = _flag("JARVIS_ENABLE_WEB", False)
    from core.platform_cfg import data_dir, platform

    cfg.db_path = str(_paths.state_db())
    cfg.platform = platform()
    cfg.knowledge_db = str(_paths.knowledge_db())
    cfg.enable_vector = _flag("JARVIS_ENABLE_VECTOR", False)
    cfg.telegram_mode = mode if mode in ("webhook", "polling") else "webhook"
    from core.profile import resolve_profile

    cfg.profile = resolve_profile()
    if cfg.profile == "render-free":
        # Capability profile enforcement: these cannot work on the free tier, so they are forced off.
        if cfg.telegram_mode == "polling":
            _log.warning("[Config] polling mode is not available in the render-free profile; using webhook")
            cfg.telegram_mode = "webhook"
        if cfg.enable_vector:
            _log.warning("[Config] JARVIS_ENABLE_VECTOR ignored in the render-free profile (RAM limit)")
            cfg.enable_vector = False
    if mode != cfg.telegram_mode:
        _log.warning("[Config] JARVIS_TELEGRAM_MODE=%r invalid; using webhook", mode)
    cfg.jarvis_env = (
        os.getenv("JARVIS_ENV", "").strip().lower()
        or ("production" if os.getenv("RENDER") else "development")
    )
    cfg.security_strict = _flag("JARVIS_SECURITY_STRICT", True)
    cfg.require_persistence = _flag("JARVIS_REQUIRE_PERSISTENCE", False)
    drv = os.getenv("JARVIS_STORAGE_DRIVER", "local").strip().lower()
    cfg.storage_driver = drv if drv in ("local", "s3") else "local"
    cfg.allowed_origins = parse_allowed_origins()
    return cfg


_DEFAULT_ORIGINS = (
    "http://localhost:3000",
    "https://ariaintel.vercel.app",
    "https://ariaassisant.vercel.app",
    "https://aria-frontend.vercel.app",
)


def parse_allowed_origins(raw: str | None = None) -> tuple[str, ...]:
    """Parse explicit CORS origins from ALLOWED_ORIGINS; never allow '*' with credentials."""
    text = os.getenv("ALLOWED_ORIGINS", "") if raw is None else raw
    items = [o.strip() for o in text.split(",") if o.strip() and o.strip() != "*"]
    return tuple(items) if items else _DEFAULT_ORIGINS


def validate_production_secrets() -> None:
    """Refuse startup in production when ARIA_APP_TOKEN_SECRET is missing or < 32 chars."""
    cfg = load_config()
    if cfg.jarvis_env == "production" and cfg.security_strict:
        token_secret = os.getenv("ARIA_APP_TOKEN_SECRET", "")
        if len(token_secret) < 32:
            raise RuntimeError(
                "Refusing startup in JARVIS_ENV=production: ARIA_APP_TOKEN_SECRET must be at least 32 characters."
            )


def _build(mongodb_uri: str) -> AppConfig:
    return AppConfig(
        environment=_setting("JARVIS_ENVIRONMENT", "AR_ENVIRONMENT", "production"),

        mongodb_uri=mongodb_uri,

        # LLM API keys
        groq_api_key=os.getenv(
            "GROQ_API_KEY",
            ""
        ),

        gemini_api_key=os.getenv(
            "GEMINI_API_KEY",
            ""
        ),

        openrouter_api_key=os.getenv(
            "OPENROUTER_API_KEY",
            ""
        ),

        mistral_api_key=os.getenv(
            "MISTRAL_API_KEY",
            ""
        ),

        # LLM models
        groq_model=os.getenv(
            "GROQ_MODEL",
            "openai/gpt-oss-120b"
        ),

        gemini_model=os.getenv(
            "GEMINI_MODEL",
            "gemini-2.0-flash"
        ),

        openrouter_model=os.getenv(
            "OPENROUTER_MODEL",
            "openai/gpt-oss-20b:free"
        ),

        mistral_model=os.getenv(
            "MISTRAL_MODEL",
            "mistral-small-latest"
        ),

        # Other services
        tavily_api_key=os.getenv(
            "TAVILY_API_KEY",
            ""
        ),

        telegram_token=(
            os.getenv("TELEGRAM_TOKEN") or os.getenv("TELEGRAM_BOT_TOKEN") or ""
        ),

        # Runtime configuration
        vector_persist_path=_setting(
            "JARVIS_VECTOR_PERSIST_PATH", "RENDER_PERSISTENT_DIR", ""
        ),

        log_level=os.getenv(
            "LOG_LEVEL",
            "INFO"
        ),

        timeout_seconds=_timeout(),

        permission_mode=_setting("JARVIS_PERMISSION_MODE", "AR_PERMISSION_MODE", "autonomous")
    )
