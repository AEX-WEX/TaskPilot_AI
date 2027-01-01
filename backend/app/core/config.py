"""All backend settings, read once from environment variables and the ``.env`` files.

Every other module imports the shared ``settings`` object from here. A field name is also the
name of its environment variable (case does not matter), so ``app_secret_key`` is ``APP_SECRET_KEY``.
The defaults suit local development with the ports from docker-compose.
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# The backend/ folder. Relative paths below are resolved from here, not from the current directory.
BACKEND_DIR = Path(__file__).resolve().parents[2]


# Order of priority: real environment variables, then the repo-root .env, then backend/.env, then these defaults.
# Unknown variables are ignored so the .env files may also hold values for other tools.
class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(str(BACKEND_DIR / ".env"), str(BACKEND_DIR.parent / ".env")),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = "TaskPilot AI"
    app_env: str = "development"
    app_version: str = "1.0.0"
    # Signs login tokens and the Gmail OAuth state. Also the source of the encryption key when encryption_key is empty.
    app_secret_key: str = "dev-insecure-secret-change-me"
    # Encrypts stored provider API keys (see app.core.crypto). Changing it makes saved keys unreadable.
    encryption_key: str = ""

    # Two URLs for the same database: SQLAlchemy uses asyncpg, the LangGraph checkpointer uses psycopg.
    database_url: str = "postgresql+asyncpg://taskpilot:taskpilot@localhost:5433/taskpilot"
    checkpoint_database_url: str = "postgresql://taskpilot:taskpilot@localhost:5433/taskpilot"
    # Valkey (Redis-compatible). Celery uses the broker and result URLs; redis_url itself is not read by the app.
    redis_url: str = "redis://localhost:6380/0"
    celery_broker_url: str = "redis://localhost:6380/1"
    celery_result_backend: str = "redis://localhost:6380/2"

    ollama_base_url: str = "http://127.0.0.1:11434"
    # Context length requested from Ollama. Its own default can be far larger than needed and exhaust memory.
    ollama_num_ctx: int = 8192

    frontend_url: str = "http://localhost:3000"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    cookie_secure: bool = False
    # 7 days.
    access_token_ttl_minutes: int = 60 * 24 * 7

    upload_dir: str = "./data/uploads"
    max_upload_mb: int = 15
    # Items in the trash are deleted for good after this many days.
    trash_retention_days: int = 30
    embeddings_backend: str = "auto"  # auto | fastembed | hash | off

    log_level: str = "INFO"
    # Optional tracing. Empty means off (see app.main).
    otel_exporter_otlp_endpoint: str = ""
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = ""
    langfuse_capture_content: bool = False
    # provider:model -> USD per million input and output tokens.
    ai_token_prices: dict[str, tuple[float, float]] = {}

    # Gmail sign-in. Without client id and secret the Gmail feature reports itself as not configured.
    google_client_id: str = ""
    google_client_secret: str = ""
    google_oauth_redirect_uri: str = "http://localhost:8000/api/v1/integrations/gmail/callback"
    # Optional separate key for Gmail tokens. When empty, encryption_key is used for them too.
    gmail_token_encryption_key: str = ""

    # LLM router tuning
    # Tries per provider before the next one in the chain is used.
    llm_max_attempts_per_provider: int = 2
    # Not read by the app: the timeout per call comes from the user's AI settings.
    llm_default_timeout_seconds: int = 45
    # Time budget for one request across all providers and retries, in seconds.
    llm_overall_timeout_seconds: float = 120.0
    # After this many failures in a row a provider is skipped for the cooldown time (seconds).
    circuit_failure_threshold: int = 3
    circuit_cooldown_seconds: int = 60

    # Assistant limits
    # Used as LangGraph's recursion limit, so a routing mistake cannot loop forever.
    max_graph_iterations: int = 16
    # Longer than the LLM budget above, so the built-in fallback still has time to answer.
    graph_timeout_seconds: float = 150.0
    # Not read by the app: the real limit is in sanitize_plan (app/agents/pipeline.py).
    assistant_max_plan_actions: int = 25

    # Rate limits (requests per minute, per user or IP; see app.core.rate_limit)
    rate_limit_general: int = 300
    rate_limit_auth: int = 30
    rate_limit_ai: int = 40

    @property
    def cors_origin_list(self) -> list[str]:
        """``cors_origins`` is one comma-separated string; the CORS middleware needs a list."""
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def upload_path(self) -> Path:
        """Absolute upload folder. A relative ``upload_dir`` is taken from backend/."""
        p = Path(self.upload_dir)
        if not p.is_absolute():
            p = BACKEND_DIR / p
        return p.resolve()

    def token_cost(self, provider, model, prompt, completion) -> dict[str, float] | None:
        """Estimated USD. Missing rates or usage are distinct from a free call."""
        rates = self.ai_token_prices.get(f"{provider}:{model}")
        if rates is None and provider == "ollama":
            rates = (0, 0)
        if rates is None or not (prompt or completion):
            return None
        incoming = (prompt or 0) * rates[0]
        outgoing = (completion or 0) * rates[1]
        return dict(input=incoming / 1e6, output=outgoing / 1e6, total=(incoming + outgoing) / 1e6)

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() in {"production", "prod"}


@lru_cache
def get_settings() -> Settings:
    """Build the settings once. The cache makes every caller share the same object."""
    return Settings()


settings = get_settings()
