from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]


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
    app_secret_key: str = "dev-insecure-secret-change-me"
    encryption_key: str = ""

    database_url: str = "postgresql+asyncpg://taskpilot:taskpilot@localhost:5433/taskpilot"
    checkpoint_database_url: str = "postgresql://taskpilot:taskpilot@localhost:5433/taskpilot"
    redis_url: str = "redis://localhost:6380/0"
    celery_broker_url: str = "redis://localhost:6380/1"
    celery_result_backend: str = "redis://localhost:6380/2"

    ollama_base_url: str = "http://127.0.0.1:11434"
    # Context length requested from Ollama. Its own default can be far larger than needed and exhaust memory.
    ollama_num_ctx: int = 8192

    frontend_url: str = "http://localhost:3000"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    cookie_secure: bool = False
    access_token_ttl_minutes: int = 60 * 24 * 7

    upload_dir: str = "./data/uploads"
    max_upload_mb: int = 15
    trash_retention_days: int = 30
    embeddings_backend: str = "auto"  # auto | fastembed | hash | off

    log_level: str = "INFO"
    otel_exporter_otlp_endpoint: str = ""
    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = ""

    google_client_id: str = ""
    google_client_secret: str = ""
    google_oauth_redirect_uri: str = "http://localhost:8000/api/v1/integrations/gmail/callback"
    gmail_token_encryption_key: str = ""

    # LLM router tuning
    llm_max_attempts_per_provider: int = 2
    llm_default_timeout_seconds: int = 45
    llm_overall_timeout_seconds: float = 120.0
    circuit_failure_threshold: int = 3
    circuit_cooldown_seconds: int = 60

    # Assistant limits
    max_graph_iterations: int = 16
    graph_timeout_seconds: float = 150.0
    assistant_max_plan_actions: int = 25

    # Auth rate limits (requests per minute)
    rate_limit_general: int = 300
    rate_limit_auth: int = 30
    rate_limit_ai: int = 40

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def upload_path(self) -> Path:
        p = Path(self.upload_dir)
        if not p.is_absolute():
            p = BACKEND_DIR / p
        return p.resolve()

    @property
    def is_production(self) -> bool:
        return self.app_env.lower() in {"production", "prod"}


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
