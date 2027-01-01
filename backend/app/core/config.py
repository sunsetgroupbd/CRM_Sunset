from datetime import date
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings. Every secret comes from the environment."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", case_sensitive=False, extra="ignore"
    )

    app_name: str = "Sunset CRM"
    version: str = "0.1.0"
    environment: str = "development"
    api_v1_prefix: str = "/api/v1"

    # Required - deliberately has no default so a database path/password is never hardcoded.
    database_url: str
    jwt_secret: str
    jwt_algorithm: str = "HS256"

    # Access token lifetime in minutes. 0 (or less) issues non-expiring tokens.
    access_token_minutes: int = 30
    refresh_token_days: int = 7
    login_max_attempts: int = 5
    login_lock_minutes: int = 15
    # Failed sign-ins allowed per client IP inside the window (0 turns the IP limit off).
    login_ip_max_failures: int = 20
    login_rate_window_minutes: int = 10
    # Forgot-password requests allowed per client IP per 10 minutes.
    forgot_password_per_ip: int = 5
    # Largest request body the Facebook webhook will read.
    webhook_max_bytes: int = 256 * 1024

    admin_email: str | None = None
    admin_password: str | None = None
    admin_name: str = "System Administrator"
    # Job ID the admin signs in with (users sign in with a Job ID, not an email).
    admin_job_id: str = "ADMIN"

    cors_origins: str = "http://localhost:3000"
    upload_dir: str = "./uploads"
    max_upload_mb: int = 10
    integration_encryption_key: str | None = None

    # Sign-in against Supabase. When set, Job ID + password are checked only there
    # (public.profiles.employee_id -> auth.users); all other data stays in DATABASE_URL.
    supabase_db_url: str | None = None
    supabase_timeout_seconds: int = 10

    # Meetings pulled from the Sunset Call Dashboard (GET, X-API-Key header). The pull is off
    # until CALL_DASHBOARD_API_KEY is set; it then runs every CALL_DASHBOARD_FETCH_MINUTES.
    call_dashboard_meetings_url: str = "https://callapi.sunsetgroupbd.com/api/v1/integrations/meetings"
    call_dashboard_api_key: str | None = None
    call_dashboard_fetch_minutes: int = 2
    call_dashboard_timeout_seconds: int = 20
    # The first pull reads every meeting dated from this day on.
    call_dashboard_history_from: date = date(2024, 1, 1)

    # Staff assistant (Claude). Off ("not connected yet") until ANTHROPIC_API_KEY is set.
    anthropic_api_key: str | None = None
    assistant_model: str = "claude-opus-5-6"
    assistant_daily_limit: int = 100  # questions per person per day

    # Swagger UI / ReDoc under /api/v1. Development shows them by default; production
    # shows them when API_DOCS_ENABLED=true. Setting both credentials protects the docs
    # paths with HTTP Basic auth; leaving them blank makes the docs public.
    api_docs_enabled: bool = False
    api_docs_username: str | None = None
    api_docs_password: str | None = None

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def is_production(self) -> bool:
        return self.environment.lower() in {"production", "prod"}

    @property
    def api_docs_credentials_set(self) -> bool:
        return bool(self.api_docs_username and self.api_docs_password)

    @property
    def serve_api_docs(self) -> bool:
        return self.api_docs_enabled if self.is_production else True


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
