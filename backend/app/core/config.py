from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """12-factor configuration. Every value comes from the environment (prefix WP_)."""

    model_config = SettingsConfigDict(env_prefix="WP_", env_file=".env", extra="ignore")

    env: Literal["dev", "test", "prod"] = "dev"
    log_level: str = "INFO"

    # The runtime role is NOT the table owner, so Postgres row-level security applies.
    database_url: str = "postgresql+asyncpg://wind_app:wind_app@localhost:5432/wind"
    # Owner role, used only by migrations and reference-data loaders.
    database_admin_url: str = "postgresql+asyncpg://wind_owner:wind_owner@localhost:5432/wind"
    db_pool_size: int = 10

    # Auth. In production the ERP's OIDC issuer signs tokens (RS256 + JWKS).
    # Until then a dev login endpoint issues HS256 tokens with the same claims.
    jwt_secret: SecretStr = SecretStr("dev-only-change-me-dev-only-change-me")
    jwt_issuer: str = "wind-prospecting-dev"
    jwt_audience: str = "wind-prospecting"
    jwt_ttl_minutes: int = 60
    dev_login_enabled: bool = True

    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:4200"])

    # LLM provider: "none" keeps scoring rules-only.
    llm_provider: Literal["none", "openai", "ollama"] = "none"
    openai_api_key: SecretStr | None = None
    openai_model: str = "gpt-4.1-mini"
    openai_base_url: str = "https://api.openai.com/v1"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1"
    llm_timeout_s: float = 30.0
    llm_max_leads_per_list: int = 100

    # Website reader
    crawler_enabled: bool = True
    crawler_user_agent: str = "WindProspectBot/0.1 (+https://wind-erp.example/bot)"
    crawler_concurrency: int = 8
    crawler_max_pages_per_site: int = 4
    crawler_timeout_s: float = 10.0
    crawler_max_bytes: int = 1_500_000
    crawler_max_sites_per_list: int = 150

    # Worker
    worker_poll_interval_s: float = 1.0
    worker_job_timeout_s: int = 1800
    job_lock_timeout_s: int = 2100

    # Search
    max_candidates_per_search: int = 5000
    default_list_size: int = 200


@lru_cache
def get_settings() -> Settings:
    return Settings()
