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
    openai_model: str = "gpt-6-luna"
    openai_base_url: str = "https://api.openai.com/v1"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.1"
    llm_timeout_s: float = 30.0
    llm_max_leads_per_list: int = 100
    # Writing an email takes longer than returning a score, above all on a local Ollama model.
    draft_llm_timeout_s: float = 180.0
    # With a provider set, an agent proposes the next step for each reply; a person approves it.
    reply_agent_enabled: bool = True

    # Website reader
    crawler_enabled: bool = True
    crawler_user_agent: str = "WindProspectBot/0.1 (+https://wind-erp.example/bot)"
    crawler_concurrency: int = 8
    crawler_max_pages_per_site: int = 4
    crawler_timeout_s: float = 10.0
    crawler_max_bytes: int = 1_500_000
    crawler_max_sites_per_list: int = 150
    # JavaScript fallback: render a page in headless Chromium (Playwright) only when the
    # plain HTML is almost empty. Off by default because it needs Chromium installed
    # (the Docker image has it; locally run `playwright install --only-shell chromium`).
    crawler_js_render: bool = False
    crawler_js_min_text_chars: int = 200  # below this much visible text, a page "looks JS-built"
    crawler_js_concurrency: int = 2  # browser pages open at once, per worker
    crawler_js_timeout_s: float = 20.0  # whole render, navigation included
    crawler_js_max_requests: int = 60  # sub-requests (scripts, API calls) per rendered page
    crawler_js_chromium_path: str | None = None  # custom Chromium binary; default: Playwright's

    # Live web search: finds company websites that the reference places do not know.
    web_search_provider: Literal["none", "searxng", "brave"] = "none"
    web_search_searxng_url: str = "http://localhost:8888"
    # SearXNG relays to public engines, which block bursts: leave a pause between queries.
    web_search_searxng_delay_s: float = 4.0
    brave_api_key: SecretStr | None = None
    web_search_timeout_s: float = 20.0
    web_search_max_queries: int = 12  # per lead list (engine quota / cost cap)
    web_search_max_sites_per_list: int = 60  # sites opened per lead list

    # Email sending. "test" (default): emails can only go to the tenant's own test address.
    # "live": approved emails may also go to companies. "off": nothing is sent at all.
    # Checked by the API, by the worker and again right before the SMTP connection.
    sending_mode: Literal["off", "test", "live"] = "test"
    # Address of this app as seen by recipients, for unsubscribe links. Live sending refuses
    # to start unless it is a public https address.
    public_url: str = "http://localhost:8080"
    # Encrypts mailbox passwords and signs unsubscribe links. Default: derived from
    # jwt_secret. Changing it means reconnecting mailboxes and breaks links already sent.
    mail_secret: SecretStr | None = None
    smtp_timeout_s: float = 20.0
    # Local mail catcher only (Mailpit...): allows private hosts, any port and no TLS.
    smtp_allow_insecure: bool = False
    sending_gap_min_s: int = 60  # random pause between two emails of a tenant
    sending_gap_max_s: int = 240
    test_sends_per_day: int = 50
    reply_check_interval_s: int = 120  # how often each mailbox is read for replies

    # WIND ERP. Address without path, e.g. https://erp.example.com. Empty: the ERP is simulated.
    erp_base_url: str = ""
    erp_token: SecretStr | None = None  # sent as "Authorization: Bearer ..."
    # The ERP tenant that dev logins with a free name ("demo-partner") stand for.
    erp_dev_tenant_id: str = ""
    # Use the clients of every ERP tenant, for every login. For the test ERP only: companies
    # then see each other's clients in their searches.
    erp_all_tenants: bool = False
    erp_page_size: int = 100
    erp_max_pages: int = 1000
    erp_timeout_s: float = 30.0
    erp_cache_s: int = 600  # searches close together read the client list once per worker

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
