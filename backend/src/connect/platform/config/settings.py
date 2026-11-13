"""Process settings loaded from CONNECT_* environment variables."""

from functools import lru_cache
from typing import Literal, Self
from urllib.parse import urlsplit, urlunsplit

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["local", "dev", "stage", "prod"]

_DEFAULT_APP_URL = "postgresql+psycopg://connect_app:connect_app@localhost:5432/connect"
_DEFAULT_MIGRATION_URL = "postgresql+psycopg://connect:connect@localhost:5432/connect"


def normalize_database_url(url: str) -> str:
    """Accept libpq URLs and pin the psycopg SQLAlchemy driver."""
    parts = urlsplit(url)
    scheme = parts.scheme
    if scheme in {"postgres", "postgresql"}:
        scheme = "postgresql+psycopg"
    return urlunsplit((scheme, parts.netloc, parts.path, parts.query, parts.fragment))


class Settings(BaseSettings):
    """Runtime configuration.

    Variable names are listed in the repository ``.env.example`` with no values.
    Defaults exist so a local process can boot. Empty environment values are ignored.
    """

    model_config = SettingsConfigDict(
        env_prefix="CONNECT_",
        env_file=".env",
        env_ignore_empty=True,
        extra="ignore",
    )

    env: Environment = "local"
    database_url: str = _DEFAULT_APP_URL
    database_migration_url: str = _DEFAULT_MIGRATION_URL
    auth_dev_bypass: bool = False
    entra_tenant_id: str = ""
    entra_client_id: str = ""
    entra_audience: str = ""
    sentry_dsn: str = ""
    otel_exporter_otlp_endpoint: str = ""
    log_level: str = "INFO"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    s3_endpoint_url: str = ""
    s3_bucket: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_region: str = "us-east-1"
    email_from: str = ""
    smtp_host: str = ""
    smtp_port: int = 1025
    ses_region: str = ""
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    vapi_api_key: str = ""
    anthropic_api_key: str = ""
    concierge_model: str = "claude-opus-5-5"
    concierge_leads_to: str = ""
    outbox_retention_days: int = Field(default=7, ge=1)

    @model_validator(mode="after")
    def normalize(self) -> Self:
        if self.auth_dev_bypass and self.env != "local":
            raise ValueError("CONNECT_AUTH_DEV_BYPASS is allowed only when CONNECT_ENV=local")
        self.database_url = normalize_database_url(self.database_url)
        self.database_migration_url = normalize_database_url(self.database_migration_url)
        return self

    @property
    def auth_dev_bypass_active(self) -> bool:
        return self.env == "local" and self.auth_dev_bypass

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def entra_issuer(self) -> str:
        return f"https://login.microsoftonline.com/{self.entra_tenant_id}/v2.0"

    @property
    def entra_configured(self) -> bool:
        return bool(self.entra_tenant_id and self.entra_audience)


@lru_cache(maxsize=1)
def load_settings() -> Settings:
    return Settings()
