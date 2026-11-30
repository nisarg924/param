"""Application settings, loaded from environment variables (and `.env` outside tests)."""

import os
from functools import lru_cache
from typing import Literal, Self

from dotenv import load_dotenv
from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# LangChain, LangSmith and the LLM SDKs read os.environ directly, so `.env` must be exported
# to the process rather than only parsed into Settings.
if os.getenv("APP_ENV") != "test":
    load_dotenv()

INSECURE_SECRET = "change-me-in-development-only-0123456789"  # noqa: S105


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore", env_ignore_empty=True)

    app_env: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"

    # Storage
    database_url: str = "sqlite+aiosqlite:///./param.db"
    redis_url: str | None = None  # unset: in-process rate limits and background tasks

    # Auth
    jwt_secret: SecretStr = SecretStr(INSECURE_SECRET)
    access_token_minutes: int = 15
    refresh_token_days: int = 30
    otp_ttl_minutes: int = Field(default=10, ge=5, le=10)
    otp_max_attempts: int = 5
    web_login_otp_required: bool = False

    # LLM: "<provider>:<model>"; the provider's own *_API_KEY variable must be set
    llm_model: str = "anthropic:claude-sonnet-5-5"
    # Comma-separated "<provider>:<model>" list, tried in order when LLM_MODEL fails
    llm_fallback_models: str = ""
    llm_max_tokens: int = 4096
    llm_timeout_seconds: int = 60
    agent_max_model_calls: int = 8
    chat_history_messages: int = 20
    chat_limit_per_minute: int = 15
    chat_limit_per_day: int = 200

    # Job sources
    adzuna_app_id: str | None = None
    adzuna_app_key: SecretStr | None = None
    job_cache_minutes: int = 60

    # WhatsApp Cloud API
    whatsapp_access_token: SecretStr | None = None
    whatsapp_phone_number_id: str | None = None
    whatsapp_verify_token: SecretStr | None = None
    whatsapp_app_secret: SecretStr | None = None
    whatsapp_graph_version: str = "v23.0"
    whatsapp_alert_template: str = "param_job_alert"
    whatsapp_otp_template: str = "param_otp"
    whatsapp_template_language: str = "en"

    # Email
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str = "Param <no-reply@example.com>"

    # Monitoring
    sentry_dsn: SecretStr | None = None

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def whatsapp_enabled(self) -> bool:
        return bool(self.whatsapp_access_token and self.whatsapp_phone_number_id)

    @model_validator(mode="after")
    def validate_production(self) -> Self:
        if not self.is_production:
            return self
        problems = []
        secret = self.jwt_secret.get_secret_value()
        if secret == INSECURE_SECRET or len(secret) < 32:
            problems.append("JWT_SECRET must be a unique value of at least 32 characters")
        if not self.database_url.startswith("postgresql+psycopg://"):
            problems.append("DATABASE_URL must start with postgresql+psycopg://")
        if not self.redis_url:
            problems.append("REDIS_URL is required")
        if not self.smtp_host:
            problems.append("SMTP_HOST is required to deliver verification codes")
        if self.whatsapp_enabled and not (self.whatsapp_app_secret and self.whatsapp_verify_token):
            problems.append("WHATSAPP_APP_SECRET and WHATSAPP_VERIFY_TOKEN are required")
        if problems:
            raise ValueError("Invalid production configuration: " + "; ".join(problems))
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
