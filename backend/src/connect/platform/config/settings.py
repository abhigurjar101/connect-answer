"""Process settings loaded from CONNECT_* environment variables."""

from functools import lru_cache
from typing import Literal, Self
from urllib.parse import urlparse, urlsplit, urlunsplit

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["local", "dev", "stage", "prod"]

_DEFAULT_APP_URL = "postgresql+psycopg://connect_app:connect_app@localhost:5432/connect"
_DEFAULT_MIGRATION_URL = "postgresql+psycopg://connect:connect@localhost:5432/connect"
# Database per tenant (ADR-002). Local defaults: PostgreSQL 18 on port 5418.
_LOCAL_PG = "localhost:5418"
SecretStoreKind = Literal["local", "azure_key_vault"]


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
        populate_by_name=True,
    )

    env: Environment = "local"
    database_url: str = _DEFAULT_APP_URL
    database_migration_url: str = _DEFAULT_MIGRATION_URL
    # The shared control-plane database (tenant registry, routing, lifecycle) and the
    # shared platform database (jobs, work items). App role and owner role each.
    control_plane_database_url: str = (
        f"postgresql+psycopg://connect_app:connect_app@{_LOCAL_PG}/connect_control"
    )
    control_plane_migration_url: str = (
        f"postgresql+psycopg://connect:connect@{_LOCAL_PG}/connect_control"
    )
    platform_database_url: str = (
        f"postgresql+psycopg://connect_app:connect_app@{_LOCAL_PG}/connect_platform"
    )
    platform_migration_url: str = (
        f"postgresql+psycopg://connect:connect@{_LOCAL_PG}/connect_platform"
    )
    # The tenant cluster. `direct` is the provisioner's address (it creates databases and
    # roles, which a pooler cannot); `pooled` is where the API reaches tenant databases
    # (PgBouncer in transaction mode on Azure, port 6432). Neither carries a tenant's
    # password: those come from the secret store.
    tenant_cluster_code: str = "local-1"
    tenant_cluster_region: str = "local"
    tenant_cluster_direct_url: str = (
        f"postgresql+psycopg://connect_provisioner:connect_provisioner@{_LOCAL_PG}/postgres"
    )
    tenant_cluster_pooled_url: str = f"postgresql+psycopg://{_LOCAL_PG}"
    # Where tenant database passwords live. `local` is a JSON file for development only.
    secret_store: SecretStoreKind = "local"
    local_secret_store_path: str = ".local/secrets.json"
    key_vault_url: str = ""
    # The key that wraps each organization's field-encryption data keys (D38):
    #   secret:<name>   a 32-byte key kept in the secret store (local and dev only);
    #   keyvault:<url>  a Key Vault key, which never leaves the vault (required elsewhere).
    field_kek: str = "secret:platform/field-kek"
    # Bounded per-process cache of tenant engines (blueprint 17 §1).
    tenant_engine_cache_size: int = Field(default=150, ge=1)
    tenant_engine_idle_seconds: int = Field(default=300, ge=10)
    # Tests run each request on its own event loop; pooled asyncpg connections belong to the
    # loop that opened them, so tests open a fresh connection per session instead.
    database_null_pool: bool = False
    # Ory Hydra, the platform's authorization server (ADR-003). Empty switches the platform
    # sign-in off and the API accepts no Hydra tokens.
    hydra_public_url: str = ""
    hydra_admin_url: str = ""
    hydra_audience: str = ""
    # The BFF: where browsers reach it, its OAuth client at Hydra, and the API it calls.
    bff_public_url: str = "http://localhost:8010"
    bff_client_id: str = "connect-bff"
    bff_client_secret: str = ""
    bff_api_url: str = "http://127.0.0.1:8000"
    # Where the login screen lives (main-web), and the return addresses the BFF accepts.
    login_page_url: str = "http://localhost:4173/login"
    # Where relative return paths after sign-in go. Empty: the BFF's own origin, which is
    # right in production (the app and /bff share an origin). Locally: main-web's address.
    bff_app_url: str = ""
    # The passkey relying party (D40): the domain passkeys belong to. Empty: the login page's
    # host. Passkeys work only on the web origins in `cors_origins` under that domain.
    passkey_rp_id: str = ""
    # Process settings the container images set (deploy/). Locally the API listens on 8000
    # and the BFF on the port in `bff_public_url`.
    http_port: int | None = None
    http_workers: int = Field(default=1, ge=1, le=16)
    health_port: int = 8081
    bff_session_idle_minutes: int = Field(default=20, ge=1, le=120)
    bff_session_absolute_hours: int = Field(default=24, ge=1)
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
    graph_tenant_id: str = ""
    graph_client_id: str = ""
    graph_client_secret: str = ""
    smtp_host: str = ""
    smtp_port: int = 1025
    ses_region: str = ""
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    vapi_api_key: str = ""
    vapi_phone_number_id: str = ""
    vapi_concierge_assistant_id: str = ""
    voice_call_daily_cap: int = Field(default=50, ge=1)
    voice_call_number_cooldown_hours: int = Field(default=12, ge=1)
    # FluidPay. The API key is a secret. The public key is shown to browsers by design.
    fluidpay_api_key: str = ""
    fluidpay_public_key: str = ""
    fluidpay_base_url: str = "https://sandbox.fluidpay.com"
    # Sign-in emails, separated by commas, that hire an AI employee at no charge. For
    # our own people and for testing. Empty means everyone pays.
    free_hire_emails: str = ""
    anthropic_api_key: str = ""
    # Azure OpenAI, for Sam. When all three are set it is used instead of Anthropic.
    # The plain Azure names (AZURE_OPENAI_ENDPOINT and so on) work too, as the Azure
    # tools and templates write them. Only the host of the endpoint is used.
    azure_openai_endpoint: str = Field(
        default="",
        validation_alias=AliasChoices("CONNECT_AZURE_OPENAI_ENDPOINT", "AZURE_OPENAI_ENDPOINT"),
    )
    azure_openai_api_key: str = Field(
        default="",
        validation_alias=AliasChoices(
            "CONNECT_AZURE_OPENAI_API_KEY",
            "CONNECT_AZURE_OPENAI_KEY",
            "AZURE_OPENAI_API_KEY",
            "AZURE_OPENAI_KEY",
        ),
    )
    azure_openai_deployment: str = Field(
        default="",
        validation_alias=AliasChoices("CONNECT_AZURE_OPENAI_DEPLOYMENT", "AZURE_OPENAI_DEPLOYMENT"),
    )
    azure_openai_api_version: str = Field(
        default="2024-10-21",
        validation_alias=AliasChoices(
            "CONNECT_AZURE_OPENAI_API_VERSION", "AZURE_OPENAI_API_VERSION"
        ),
    )
    concierge_model: str = "claude-opus-5-5"
    concierge_leads_to: str = ""
    # The model behind Sam's Brain, drafts and chat. Sam is cheaper than the concierge.
    outreach_model: str = "claude-sonnet-5-5"
    # Our multi-tenant Entra app, which customers approve so Sam can send from their
    # Microsoft 365 or Outlook mailbox. Register `{api_public_url}/api/v1/outreach/
    # microsoft/callback` as its Web redirect URI. Empty switches Microsoft off.
    outreach_microsoft_client_id: str = ""
    outreach_microsoft_client_secret: str = ""
    outbox_retention_days: int = Field(default=7, ge=1)
    outbox_max_attempts: int = Field(default=8, ge=1)
    session_lifetime_hours: int = Field(default=12, ge=1)
    session_idle_minutes: int = Field(default=30, ge=5)
    login_max_failures: int = Field(default=5, ge=1)
    login_window_minutes: int = Field(default=15, ge=1)
    # Where the web app lives. Links in account emails start with it.
    web_base_url: str = "http://localhost:5173"
    # Where this API is reached from the internet. Google sends people back to it after
    # they sign in, and links in the emails Sam sends (unsubscribe) point at it.
    api_public_url: str = "http://localhost:8000"
    # Encrypts stored secrets and signs tokens. One Fernet key, or several separated by
    # commas, newest first. Empty switches mailbox connections off.
    secret_key: str = ""
    unverified_signup_days: int = Field(default=7, ge=1)

    @model_validator(mode="after")
    def normalize(self) -> Self:
        if self.auth_dev_bypass and self.env != "local":
            raise ValueError("CONNECT_AUTH_DEV_BYPASS is allowed only when CONNECT_ENV=local")
        self.database_url = normalize_database_url(self.database_url)
        self.database_migration_url = normalize_database_url(self.database_migration_url)
        for name in (
            "control_plane_database_url",
            "control_plane_migration_url",
            "platform_database_url",
            "platform_migration_url",
            "tenant_cluster_direct_url",
            "tenant_cluster_pooled_url",
        ):
            setattr(self, name, normalize_database_url(getattr(self, name)))
        if self.env not in ("local", "dev") and self.secret_store == "local":
            # Production refuses unsafe settings (blueprint 21, 22 §6.1).
            raise ValueError("CONNECT_SECRET_STORE=local is allowed only in local and dev")
        if self.secret_store == "azure_key_vault" and not self.key_vault_url:
            raise ValueError("CONNECT_KEY_VAULT_URL is required with azure_key_vault")
        kind, _, target = self.field_kek.partition(":")
        if kind not in ("secret", "keyvault") or not target:
            raise ValueError("CONNECT_FIELD_KEK is secret:<name> or keyvault:<key url>")
        if kind == "secret" and self.env not in ("local", "dev"):
            # Outside local and dev the KEK must stay inside Key Vault (D38).
            raise ValueError("CONNECT_FIELD_KEK=secret:... is allowed only in local and dev")
        return self

    @property
    def auth_dev_bypass_active(self) -> bool:
        return self.env == "local" and self.auth_dev_bypass

    @property
    def api_public_url_usable(self) -> bool:
        """Local runs may point at localhost. Anywhere else a localhost address would send
        Google, and every unsubscribe link, to a place nobody can reach."""
        if self.env == "local":
            return True
        host = (urlparse(self.api_public_url).hostname or "").lower()
        return host not in {"", "localhost", "127.0.0.1", "::1"} and not host.endswith(".localhost")

    @property
    def session_cookie_secure(self) -> bool:
        """Local development runs on plain HTTP, where a Secure cookie is never sent."""
        return self.env != "local"

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def passkey_rp(self) -> str:
        return (self.passkey_rp_id or urlparse(self.login_page_url).hostname or "").lower()

    @property
    def passkey_origins(self) -> list[str]:
        """Our web origins on the relying party's domain, where passkeys are made and used."""
        rp = self.passkey_rp
        found: list[str] = []
        for origin in self.cors_origin_list:
            host = (urlparse(origin).hostname or "").lower()
            if rp and (host == rp or host.endswith(f".{rp}")):
                found.append(origin.rstrip("/"))
        return found

    @property
    def free_hire_email_set(self) -> frozenset[str]:
        return frozenset(
            item.strip().lower() for item in self.free_hire_emails.split(",") if item.strip()
        )

    @property
    def entra_issuer(self) -> str:
        return f"https://login.microsoftonline.com/{self.entra_tenant_id}/v2.0"

    @property
    def entra_configured(self) -> bool:
        return bool(self.entra_tenant_id and self.entra_audience)


@lru_cache(maxsize=1)
def load_settings() -> Settings:
    return Settings()
