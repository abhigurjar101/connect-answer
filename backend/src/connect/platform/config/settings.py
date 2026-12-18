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
    # Valkey or Azure Managed Redis (ADR-013, D44): `redis://` locally, `rediss://` on Azure.
    # Empty: no shared cache; every read goes to the database.
    cache_url: str = ""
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
    # The proxies in front of this host (the ingress; the BFF in front of the API): IP
    # addresses or networks, comma separated. Only from these is X-Forwarded-For believed.
    trusted_proxies: str = "127.0.0.1,::1"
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
    # An outside bucket staff load documents from (final parity, loader). Read only. Empty
    # bucket: the loader says the S3 document source is not set up.
    loader_s3_bucket: str = ""
    loader_s3_region: str = "us-east-1"
    loader_s3_endpoint_url: str = ""
    loader_s3_access_key_id: str = ""
    loader_s3_secret_access_key: str = ""
    # `loader_s3_bucket` may name several buckets, comma separated, all read with the same
    # key. Staged loader batches are cleared (their rows deleted) after this many days.
    loader_batch_keep_days: int = Field(default=7, ge=1, le=90)
    # Rows one staged loader batch may hold. Checking, loading and reconciling run as
    # background jobs, so a large file is fine; 200,000 is the most the format takes.
    loader_batch_max_rows: int = Field(default=200_000, ge=1, le=200_000)
    # Power BI reports embedded in Reporting (final parity). A service principal of the
    # owner's Entra tenant with access to one workspace. Any empty: "not set up".
    powerbi_tenant_id: str = ""
    powerbi_client_id: str = ""
    powerbi_client_secret: str = ""
    powerbi_workspace_id: str = ""
    # Embeddings for vector search (Sam's Brain, the copilot): an Azure OpenAI embeddings
    # deployment on the same endpoint and key as the chat model. Empty: a local hashing
    # embedding locally, and keyword search elsewhere.
    azure_openai_embedding_deployment: str = ""
    email_from: str = ""
    graph_tenant_id: str = ""
    graph_client_id: str = ""
    graph_client_secret: str = ""
    smtp_host: str = ""
    smtp_port: int = 1025
    ses_region: str = ""
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    # On a developer's machine patient texts and Intake's emails to doctors go to the
    # simulated outbox even when Twilio or Microsoft 365 is set, so real faxes read
    # locally never message a real person. True sends them for real. Ignored elsewhere.
    local_live_sends: bool = False
    # The number, or the messaging service, patient texts go out from.
    twilio_from_number: str = ""
    twilio_messaging_service_sid: str = ""
    # A Twilio API key (SK...) and its secret sign in in place of the auth token when set.
    twilio_api_key_sid: str = ""
    twilio_api_key_secret: str = ""
    # Kept for later use; nothing is sent through them yet.
    twilio_conversations_service_sid: str = ""
    twilio_verify_service_sid: str = ""
    # Twilio Lookup (line type intelligence) is a paid add-on: off until the owner turns it on.
    twilio_lookup: bool = False
    # Video visits through Twilio Video (with the API key above): off until the owner turns
    # it on. On a developer's machine a local fake stands in while it is off.
    twilio_video: bool = False
    # Whole-reply words, comma separated, that turn a number's text consent off or on.
    # Carriers' own opt-out words (cancel, end, quit, revoke, optout) always turn it off.
    messaging_opt_out_words: str = "dnd,stop,stopall,unsubscribe"
    messaging_opt_in_words: str = "hello,hi,start,subscribe,unstop"
    # The Intake employee's outside systems. Each one left empty stays "not connected":
    # an order that needs it stops with a task for a person instead of failing.
    # Azure Document Intelligence, which reads the words on a fax.
    intake_document_reader_endpoint: str = ""
    intake_document_reader_key: str = ""
    # Ask the document reader for its barcodes add-on, which Azure charges for. Off by
    # default: the reference printed under the barcode is read from the words anyway.
    intake_document_reader_barcodes: bool = False
    # CMS's public "Order and Referring" data (PECOS), used by the Rx check "NPI enrolled" for
    # Medicare orders. Default: CMS's data API, which always serves the latest release and is
    # asked one NPI at a time. Also accepts a path to a downloaded CSV, or an https URL to one.
    # "off": that part shows "Not checked", never OK (an empty value is ignored). Switched
    # on by the owner, 1 Dec 2026.
    intake_pecos_order_referring_source: str = (
        "https://data.cms.gov/data-api/v1/dataset/c99b5865-1119-4436-bb80-c5af2773ea1f/data"
    )
    # The public NPI registry (NPPES) API. Only an NPI is sent. "off": not looked up.
    intake_nppes_url: str = "https://npiregistry.cms.hhs.gov/api/"
    # Fax mailboxes our own Entra app (the graph_* credentials, with Mail.Read) may read
    # for an organization: `<tenant id>=<mailbox>` pairs, separated by commas. The app can
    # read any mailbox it was granted, so an organization naming a mailbox in Intake's
    # Settings is not enough: it must be listed here. On a developer's machine an empty
    # list lets any organization use it.
    intake_fax_app_mailboxes: str = ""
    # Shared and personal mailboxes an organization's people may use in the app's Mailbox
    # (our Entra app, with Mail.ReadWrite and Mail.Send): `<tenant id>=<mailbox>` pairs,
    # separated by commas. Naming a mailbox in the app is not enough: it must be listed
    # here. On a developer's machine an empty list lets any organization use any mailbox.
    staff_mailbox_app_mailboxes: str = ""
    # Only mail received this many days back is read from such a mailbox, newest first.
    intake_fax_lookback_days: int = Field(default=2, ge=1, le=30)
    # CMS's Medicare Coverage Database "Current LCDs" download (a zip of CSV files), read
    # weekly into Intake's LCD reference: an https URL or a file path. Default: CMS's own
    # address, which always holds the current file (switched on by the owner, 1 Dec 2026;
    # proven against the 23 November 2026 file). "off": nothing is fetched and the
    # reference stays as it is.
    intake_lcd_download_url: str = (
        "https://downloads.cms.gov/medicare-coverage-database/downloads/exports/current_lcd.zip"
    )
    # CMS's quarterly HCPCS Level II file ("alpha-numeric HCPCS file", a zip of a fixed-width
    # text file and a spreadsheet), checked weekly into the reference HCPCS codes of every
    # organization. Default: CMS's quarterly update page, from which the newest file already
    # in effect is picked each week (switched on by the owner, 1 Dec 2026). Also accepts one
    # zip's https URL or a file path. "off": nothing is fetched and the codes stay as they
    # are (Intake then uses its fallback table for rental months).
    reference_hcpcs_download_url: str = (
        "https://www.cms.gov/medicare/coding/hcpcsreleasecodesets/hcpcs-quarterly-update"
    )
    # CMS's ICD-10-CM code descriptions file (the zip holding `icd10cm_order_<year>.txt`,
    # such as `https://www.cms.gov/files/zip/2027-code-descriptions-tabular-order.zip`, or
    # a path to a copy), checked weekly into the ICD-10 codes of every active organization.
    # CMS publishes a new file each October and sometimes an April update; an organization
    # that already has the file named is not written again. Empty or "off" (the default
    # until the owner switches it on): nothing is fetched, and staff load the file by hand
    # as before.
    reference_icd10_download_url: str = ""
    # The OIG's List of Excluded Individuals/Entities (LEIE), the public "UPDATED.csv"
    # (`https://oig.hhs.gov/exclusions/downloadables/UPDATED.csv`) or a path to a copy,
    # read when a doctor is screened. Empty or "off" (the default until the owner switches
    # it on): screening says "not set up" and nothing is fetched.
    directory_oig_leie_source: str = ""
    # Availity's Coverages API, for eligibility.
    availity_token_url: str = ""
    availity_coverages_url: str = ""
    availity_client_id: str = ""
    availity_client_secret: str = ""
    # A demo plan's canned answer (`X-Api-Mock-Scenario-ID`). Only a demo plan reads it: a
    # live plan ignores the header and answers for real (seen 28 November 2026). Empty on a
    # live plan.
    availity_mock_scenario: str = ""
    # Availity's Configurations and Payer List, for each payer's rules. Empty: beside the
    # coverages URL.
    availity_configurations_url: str = ""
    availity_payer_list_url: str = ""
    # The plan's call limits, shared by every process and organization. Every call counts,
    # the token and each poll included. A demo plan allows 5 a second and 500 a day; a
    # standard one 100 and 100,000.
    availity_calls_per_second: int = Field(default=5, ge=1, le=1000)
    availity_calls_per_day: int = Field(default=500, ge=1, le=10_000_000)
    # Send one coverages request per service type (one check, several provider calls, each
    # counted). Off: one request carries every service type.
    availity_one_per_service_type: bool = False
    # Which Availity API eligibility uses: `classic` (the older Coverages API above; the
    # default, and what an empty value means) or `extend` (Availity Extend, the settings
    # below). Extend is off until chosen; the older adapter is untouched either way.
    availity_api: str = "classic"
    # Availity Extend (https only; empty means Extend is not set up). The token URL and the
    # API base are not guessed: the sandbox is `https://build.api.availity.com/sandbox/api/v1`
    # (token `https://avlogin.availity.com/oauth/v1/token`); the production base is not known.
    # Extend signs in with `availity_client_id`/`availity_client_secret` unless its own pair
    # is given here.
    availity_extend_token_url: str = ""
    availity_extend_base_url: str = ""
    availity_extend_client_id: str = ""
    availity_extend_client_secret: str = ""
    # Digidms, a second eligibility provider for a client that uses it (needs the owner's
    # account). Used when Availity is not set up. The password is a secret.
    digidms_token_url: str = ""
    digidms_check_url: str = ""
    digidms_username: str = ""
    digidms_password: str = ""
    # Prior authorization through Availity's Service Reviews API, for payers whose route is
    # `availity`. Sold apart from coverage checks: off until the plan includes it. Uses the
    # same credentials and token as eligibility, and each payer's rules from the
    # Configurations API (`availity_configurations_url`). Empty URL: Availity's own.
    availity_service_reviews_enabled: bool = False
    availity_service_reviews_url: str = ""
    # A demo plan's canned service review (`SR-...` scenario ids). A live plan ignores it
    # and every request is real. Empty on a live plan.
    availity_service_reviews_mock_scenario: str = ""
    vapi_api_key: str = ""
    vapi_phone_number_id: str = ""
    vapi_concierge_assistant_id: str = ""
    # The saved Vapi assistant for Intake's outbound calls to patients and payers. Empty:
    # Intake's Voice AI calls are not connected (a simulator stands in on a developer's machine).
    vapi_intake_assistant_id: str = ""
    # The saved Vapi assistant for Alex's calls to leads who asked (patient acquisition).
    # Never one of the CPAP assistants. Empty: Alex's calls are not connected (a simulator
    # stands in on a developer's machine).
    vapi_acquisition_assistant_id: str = ""
    voice_call_daily_cap: int = Field(default=50, ge=1)
    voice_call_number_cooldown_hours: int = Field(default=12, ge=1)
    # FluidPay. The API key is a secret. The public key is shown to browsers by design.
    fluidpay_api_key: str = ""
    fluidpay_public_key: str = ""
    fluidpay_base_url: str = "https://sandbox.fluidpay.com"
    # Who takes patients' payments: `runpayments`, `cardconnect`, `instamed`, or empty
    # (none; the local fake on a developer's machine). Each is used only when its settings
    # below are set; secrets come from the secret store.
    patient_payments_provider: str = ""
    runpayments_api_url: str = "https://javelin.runpayments.io/api/v1/"
    runpayments_api_key: str = ""
    runpayments_refresh_token: str = ""
    runpayments_mid: str = ""
    runpayments_reporting_url: str = "https://apps.runpayments.io/ords/sprint/api/3p/v1/"
    runpayments_reporting_client_id: str = ""
    runpayments_reporting_client_secret: str = ""
    runpayments_webhook_secret: str = ""
    # Saved cards for payment plans, a charge after setup and monthly rentals (decision P22,
    # changed 30 November 2026). True only once Run has turned on stored cards (tokens) for
    # the merchant account. Off: the patient pays on Run's page, as before.
    runpayments_stored_cards: bool = False
    # CardConnect (Fiserv CardPointe): the gateway API user and password are secrets; the
    # hosted payment page address comes from the merchant's CardPointe portal.
    cardconnect_gateway_url: str = ""
    cardconnect_username: str = ""
    cardconnect_password: str = ""
    cardconnect_merchant_id: str = ""
    cardconnect_page_url: str = ""
    # InstaMed: the API key and secret are secrets.
    instamed_api_url: str = "https://connect.instamed.com/rest/"
    instamed_page_url: str = "https://online.instamed.com/providers/Form/SSO/SSO"
    instamed_api_key: str = ""
    instamed_api_secret: str = ""
    instamed_outlet_id: str = ""
    # The clearinghouse: `optum`, `availity`, or empty (none; the local fake on a developer's
    # machine).
    clearinghouse_provider: str = ""
    optum_token_url: str = "https://sandbox-apigw.optum.com/apip/auth/v2/token"
    optum_base_url: str = "https://sandbox-apigw.optum.com/medicalnetwork/"
    optum_client_id: str = ""
    optum_client_secret: str = ""
    # `validation` checks claims with Optum and sends none to a payer; `submission` sends.
    optum_claims_mode: Literal["validation", "submission"] = "validation"
    # The ISA receiver id of 837I files sent to Optum's raw X12 endpoint (Optum's sample id
    # until the owner's Optum account says otherwise).
    optum_x12_receiver_id: str = "CLAIMSCH"
    # Claims through Availity as batch X12 files over CAQH CORE Phase II (HTTP MIME
    # multipart). Off until the owner's Availity EDI account is set up. The CORE URL, user
    # name and password come with that account (the password is a secret). The submitter id
    # is the client's Availity EDI id (ISA06); the receiver is Availity's (ISA08).
    availity_claims_enabled: bool = False
    availity_claims_core_url: str = ""
    availity_claims_username: str = ""
    availity_claims_password: str = ""
    availity_claims_submitter_id: str = ""
    availity_claims_receiver_id: str = "030240928"
    availity_claims_usage: Literal["test", "production"] = "test"
    # Availity's REST Claim Statuses API (live 276/277), signed in with the eligibility
    # client credentials above. Empty: status requests go as a 276 batch and the answers
    # come back as 277 files.
    availity_claims_status_url: str = ""
    # Claims through a clearinghouse's SFTP mailbox: ABILITY ESolutions (`esolutions_*`)
    # or another clearinghouse (`sftp_*`). Off until the owner's account is set up. The
    # password or private key (PEM text) is a secret. The host key is the server's SHA-256
    # fingerprint ("SHA256:..."); a server that does not match is refused. Folder names,
    # receiver id and file prefix come with the account. Files picked up are left in the
    # mailbox unless `*_remove_after_pickup` is on (billing keeps each name once).
    esolutions_enabled: bool = False
    esolutions_host: str = ""
    esolutions_port: int = 22
    esolutions_username: str = ""
    esolutions_password: str = ""
    esolutions_private_key: str = ""
    esolutions_host_key: str = ""
    esolutions_submitter_id: str = ""
    esolutions_receiver_id: str = ""
    esolutions_receiver_name: str = "ESOLUTIONS"
    esolutions_send_folder: str = "inbound"
    esolutions_pickup_folder: str = "outbound"
    esolutions_usage: Literal["test", "production"] = "test"
    esolutions_remove_after_pickup: bool = False
    sftp_enabled: bool = False
    sftp_host: str = ""
    sftp_port: int = 22
    sftp_username: str = ""
    sftp_password: str = ""
    sftp_private_key: str = ""
    sftp_host_key: str = ""
    sftp_submitter_id: str = ""
    sftp_receiver_id: str = ""
    sftp_receiver_name: str = ""
    sftp_send_folder: str = "inbound"
    sftp_pickup_folder: str = "outbound"
    sftp_usage: Literal["test", "production"] = "test"
    sftp_remove_after_pickup: bool = False
    # Carriers, the fulfilment partner and the address check (`composition/orders/shipping.py`).
    # Each is used outside a developer's machine only when its own values are set; otherwise it is
    # "not set up". The base addresses default to each vendor's test environment.
    ups_client_id: str = ""
    ups_client_secret: str = ""
    ups_account_number: str = ""
    ups_base_url: str = "https://wwwcie.ups.com"
    fedex_client_id: str = ""
    fedex_client_secret: str = ""
    fedex_account_number: str = ""
    fedex_base_url: str = "https://apis-sandbox.fedex.com"
    # USPS: one developer app (consumer key and secret) for both labels and the Addresses
    # API v3 address check. Empty: address checks say they are not set up (the local
    # stand-in answers on a developer's machine).
    usps_client_id: str = ""
    usps_client_secret: str = ""
    usps_base_url: str = "https://apis-tem.usps.com"
    # USPS labels also need the client's payment account (Enterprise Payment System).
    usps_crid: str = ""
    usps_mid: str = ""
    usps_manifest_mid: str = ""
    usps_account_number: str = ""
    usps_account_type: str = "EPS"
    vgm_base_url: str = ""
    vgm_api_key: str = ""
    vgm_account: str = ""
    # Sign-in emails, separated by commas, that hire an AI employee at no charge. For
    # our own people and for testing. Empty means everyone pays.
    free_hire_emails: str = ""
    anthropic_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("CONNECT_ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY"),
    )
    gemini_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("CONNECT_GEMINI_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY"),
    )
    gemini_model: str = Field(
        default="gemini-2.5-flash",
        validation_alias=AliasChoices("CONNECT_GEMINI_MODEL", "GEMINI_MODEL"),
    )
    openai_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("CONNECT_OPENAI_API_KEY", "OPENAI_API_KEY"),
    )
    openai_model: str = Field(
        default="gpt-4.1",
        validation_alias=AliasChoices("CONNECT_OPENAI_MODEL", "OPENAI_MODEL"),
    )
    ollama_base_url: str = Field(
        default="",
        validation_alias=AliasChoices("CONNECT_OLLAMA_BASE_URL", "OLLAMA_BASE_URL"),
    )
    ollama_vision_model: str = Field(
        default="",
        validation_alias=AliasChoices("CONNECT_OLLAMA_VISION_MODEL", "OLLAMA_VISION_MODEL"),
    )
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
    # GroqCloud (OpenAI-compatible). Local synthetic import testing only; stage and
    # production import inference stay on the configured Azure model.
    groq_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("CONNECT_GROQ_API_KEY", "GROQ_API_KEY"),
    )
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_model: str = "openai/gpt-oss-120b"
    groq_vision_model: str = "qwen/qwen3.8-27b"
    groq_audio_model: str = "whisper-large-v3-turbo"
    groq_tts_model: str = "canopylabs/orpheus-v1-english"
    # Azure AI Speech, for Scribe's recordings. Both empty: Scribe says speech to text is
    # not set up and the clinician types or pastes the conversation. Only https is used.
    azure_speech_endpoint: str = ""
    azure_speech_key: str = ""
    # Azure AI Translator and Azure text to speech, for Scribe's translated instructions, the
    # English view of a recorded visit, reading a note aloud and audio instructions. Use the
    # North America addresses so patient text stays in US regions
    # (api-nam.cognitive.microsofttranslator.com and eastus.tts.speech.microsoft.com).
    # The Translator region is sent as `Ocp-Apim-Subscription-Region` (the key belongs to a
    # multi-service resource). Empty: the feature says it is not set up and sends nothing.
    azure_translator_endpoint: str = ""
    azure_translator_key: str = ""
    azure_translator_region: str = ""
    azure_tts_endpoint: str = ""
    azure_tts_key: str = ""
    # The neural voice used for each language code (a JSON object in the environment).
    azure_tts_voices: dict[str, str] = {
        "en": "en-US-JennyNeural",
        "es": "es-US-PalomaNeural",
    }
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
    # The doctor portal's "My organizations": a doctor who signs in to several client
    # organizations sees the others. Keeps a key of NPI and proven phone or email, and the
    # tenant id, in the control plane (cp_0010). Off by default (owner decision pending).
    pro_organizations: bool = False
    # Cloudflare Turnstile, the CAPTCHA of the public sign-in pages. The site key is
    # public; the secret is read from the secret store under this name. Both empty: no
    # CAPTCHA outside a developer's machine (the rate limits stand alone).
    turnstile_site_key: str = ""
    turnstile_secret_name: str = ""
    # Where this API is reached from the internet. Google sends people back to it after
    # they sign in, and links in the emails Sam sends (unsubscribe) point at it.
    api_public_url: str = "http://localhost:8000"
    # Encrypts stored secrets and signs tokens. One Fernet key, or several separated by
    # commas, newest first. Empty switches mailbox connections off.
    secret_key: str = ""
    unverified_signup_days: int = Field(default=7, ge=1)
    # Bonafide, the client's own order system, driven by the browser worker with each
    # client's login (kept in the secret store, never here). Off until the real screens are
    # recorded. The base address is the only host the worker may open.
    intake_bonafide_enabled: bool = False
    intake_bonafide_base_url: str = ""
    intake_bonafide_headless: bool = True
    intake_bonafide_step_timeout_seconds: float = Field(default=20.0, ge=1, le=300)
    intake_bonafide_total_timeout_seconds: float = Field(default=180.0, ge=10, le=1800)
    # The local "try it" order system (GF16): on a developer's machine, Intake's hand-over and
    # the order-system operations use one in-memory fake with every operation, instead of
    # the simulator. It calls nothing outside. Off by default; refused outside `local`.
    intake_dme_try_it: bool = False
    # A client's own browser agents (myCGS, Noridian, Parachute, payer portals), each with
    # the client's login from the secret store. Off: no agent runs from an order (studio
    # test runs still work on a developer's machine). Each agent names its allowed hosts.
    intake_browser_agents_enabled: bool = False
    intake_browser_agents_headless: bool = True
    intake_browser_agents_step_timeout_seconds: float = Field(default=20.0, ge=1, le=300)
    intake_browser_agents_total_timeout_seconds: float = Field(default=180.0, ge=10, le=1800)
    # Fax vendors a client may choose in Intake (eFax, Faxage), each with the client's own
    # account in the secret store. Off: only the mailbox route works (the simulator stands in
    # on a developer's machine). The shapes are UNPROVEN until a real account is used.
    intake_fax_vendors_enabled: bool = False
    intake_efax_base_url: str = ""
    intake_faxage_base_url: str = "https://api.faxage.com/httpsfax.php"
    # The knowledge library's raw snapshots outside a developer's machine: an Azure storage
    # account (workload identity, no key) and its container. Empty: no snapshot is kept and
    # each release says so. Needs the account (see the dev bring-up list).
    knowledge_snapshot_account_url: str = ""
    knowledge_snapshot_container: str = "knowledge-snapshots"
    # The weekly HCPCS, LCD and ICD jobs fetch public CMS files today. On: a job whose source
    # needs recorded terms acceptance skips its fetch until a named staff member accepted
    # them in the library. Off (today's behavior) by default.
    knowledge_jobs_require_terms: bool = False
    # The scheduled source check: sources switched to "check automatically" are read on its
    # schedule into a release that waits for staff approval. Off by default.
    knowledge_source_check_enabled: bool = False
    # Universal Intelligent File Import Engine (Task 16981): ClamAV daemon, object storage
    # container, upload limits, and raw-file retention days.
    clamav_host: str = ""
    clamav_port: int = Field(default=3310, ge=1, le=65535)
    azure_blob_account_url: str = ""
    imports_storage_account_url: str = ""
    imports_storage_container: str = "universal-imports"
    import_max_file_bytes: int = Field(default=50_000_000, ge=100_000, le=200_000_000)
    import_max_rows: int = Field(default=100_000, ge=100, le=500_000)
    import_retention_days: int = Field(default=30, ge=1, le=3650)
    # LLM document summary (clinical-capable prompts). Off in stage/prod until a clinical
    # owner opts in; local synthetic testing still wires models without this flag.
    import_llm_summary_enabled: bool = False

    @model_validator(mode="after")
    def normalize(self) -> Self:
        if self.auth_dev_bypass and self.env != "local":
            raise ValueError("CONNECT_AUTH_DEV_BYPASS is allowed only when CONNECT_ENV=local")
        if self.intake_dme_try_it and self.env != "local":
            raise ValueError("CONNECT_INTAKE_DME_TRY_IT is allowed only when CONNECT_ENV=local")
        if self.hydra_public_url and not self.hydra_audience and self.env != "local":
            # Without an audience the API would take a Hydra token meant for any client.
            raise ValueError("CONNECT_HYDRA_AUDIENCE is required with a Hydra URL outside local")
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
    def sends_held(self) -> bool:
        """Whether texts and Intake's emails go to the simulated outbox: on a developer's
        machine, unless `local_live_sends` is set."""
        return self.env == "local" and not self.local_live_sends

    @property
    def session_cookie_secure(self) -> bool:
        """Local development runs on plain HTTP, where a Secure cookie is never sent."""
        return self.env != "local"

    @property
    def cors_origin_list(self) -> list[str]:
        return [item.strip() for item in self.cors_origins.split(",") if item.strip()]

    @property
    def trusted_proxy_list(self) -> list[str]:
        return [item.strip() for item in self.trusted_proxies.split(",") if item.strip()]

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

    def fax_app_may_read(self, tenant_id: str, mailbox: str) -> bool:
        """Whether our Entra app may read this mailbox for this organization."""
        return self._app_mailbox_listed(self.intake_fax_app_mailboxes, tenant_id, mailbox)

    def staff_mailbox_allowed(self, tenant_id: str, mailbox: str) -> bool:
        """Whether this organization's people may use this mailbox through our Entra app."""
        return self._app_mailbox_listed(self.staff_mailbox_app_mailboxes, tenant_id, mailbox)

    def _app_mailbox_listed(self, pairs: str, tenant_id: str, mailbox: str) -> bool:
        wanted = mailbox.strip().lower()
        if "@" not in wanted:
            return False
        listed = [item.strip() for item in pairs.split(",") if item.strip()]
        if not listed:
            return self.env == "local"
        for item in listed:
            tenant, _, box = item.partition("=")
            if (
                tenant.strip().lower() == tenant_id.strip().lower()
                and box.strip().lower() == wanted
            ):
                return True
        return False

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
