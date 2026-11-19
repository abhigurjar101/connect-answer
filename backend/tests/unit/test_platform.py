"""Platform unit tests that do not need PostgreSQL."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from pydantic import ValidationError
from starlette.datastructures import Headers

from connect.ai.tools.registry import ToolRegistry, ToolSpec
from connect.hosts.scheduler.main import scheduled_jobs
from connect.platform.auth.dev_bypass import principal_from_dev_headers
from connect.platform.auth.entra import decode_entra_token, principal_from_entra_claims
from connect.platform.common.errors import UnauthorizedError
from connect.platform.common.pagination import page_from
from connect.platform.common.time import utc_cutoff
from connect.platform.config.settings import Settings, normalize_database_url
from connect.platform.jobs import Misfire
from connect.platform.messaging.relay import delivery_fields
from connect.platform.observability.redaction import redact


def test_database_url_accepts_libpq_schemes() -> None:
    assert normalize_database_url("postgres://connect@localhost/connect").startswith(
        "postgresql+psycopg://"
    )
    assert normalize_database_url("postgresql://connect@localhost/connect").startswith(
        "postgresql+psycopg://"
    )


def test_dev_bypass_is_rejected_outside_local() -> None:
    with pytest.raises(ValidationError):
        Settings(
            env="prod",
            auth_dev_bypass=True,
            secret_store="azure_key_vault",
            key_vault_url="https://example.vault.azure.net",
        )


def test_production_refuses_the_local_secret_store() -> None:
    with pytest.raises(ValidationError, match="SECRET_STORE"):
        Settings(env="prod")
    with pytest.raises(ValidationError, match="KEY_VAULT_URL"):
        Settings(env="prod", secret_store="azure_key_vault")
    assert Settings(env="dev").secret_store == "local"


def test_production_keeps_the_field_kek_in_key_vault() -> None:
    vault = {"secret_store": "azure_key_vault", "key_vault_url": "https://example.vault.azure.net"}
    with pytest.raises(ValidationError, match="FIELD_KEK=secret"):
        Settings(env="prod", **vault)  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="FIELD_KEK is"):
        Settings(env="dev", field_kek="plain-key")
    kek = "keyvault:https://example.vault.azure.net/keys/connect-field-kek"
    assert Settings(env="prod", field_kek=kek, **vault).field_kek == kek  # type: ignore[arg-type]
    assert Settings(env="dev").field_kek == "secret:platform/field-kek"


def test_dev_headers_build_a_client_principal() -> None:
    user_id = UUID("33333333-3333-4333-8333-333333333333")
    tenant_id = UUID("11111111-1111-4111-8111-111111111111")
    principal = principal_from_dev_headers(
        Headers(
            {
                "x-connect-dev-kind": "client",
                "x-connect-dev-user-id": str(user_id),
                "x-connect-dev-email": "owner@example.test",
                "x-connect-dev-tenant-ids": str(tenant_id),
            }
        )
    )
    assert principal.kind == "client"
    assert principal.allows_tenant(tenant_id)
    assert principal.allows_tenant(uuid4()) is False


def test_dev_headers_reject_an_unknown_kind() -> None:
    with pytest.raises(UnauthorizedError):
        principal_from_dev_headers(Headers({"x-connect-dev-kind": "root"}))


def test_entra_staff_claims() -> None:
    user_id = uuid4()
    principal = principal_from_entra_claims(
        {"oid": str(user_id), "preferred_username": "staff@example.test", "roles": ["Staff"]}
    )
    assert principal.kind == "staff"
    assert principal.user_id == user_id


def test_entra_token_roundtrip() -> None:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    user_id = uuid4()
    issuer = "https://login.microsoftonline.com/contoso/v2.0"
    now = datetime.now(UTC)
    token = jwt.encode(
        {
            "oid": str(user_id),
            "preferred_username": "staff@example.test",
            "roles": ["Staff"],
            "aud": "api://connect",
            "iss": issuer,
            "iat": now,
            "exp": now + timedelta(minutes=5),
        },
        key,
        algorithm="RS256",
    )
    principal = decode_entra_token(
        token,
        key=key.public_key(),
        audience="api://connect",
        issuer=issuer,
    )
    assert principal.email == "staff@example.test"


def test_redaction_removes_phi_and_nested_secrets() -> None:
    redacted = redact(
        {"email": "person@example.test", "profile": {"mrn": "123"}, "slug": "example"}
    )
    assert redacted == {"email": "[redacted]", "profile": {"mrn": "[redacted]"}, "slug": "example"}


def test_delivery_fields_omit_payload() -> None:
    fields = delivery_fields(message_id=uuid4(), event_type="tenant.created")
    assert set(fields) == {"message_id", "event_type"}


def test_retention_cutoff() -> None:
    now = datetime(2026, 11, 12, tzinfo=UTC)
    assert utc_cutoff(now=now, days=7) == datetime(2026, 11, 5, tzinfo=UTC)


def test_page_cursor_uses_the_last_visible_item() -> None:
    page = page_from(["a", "b", "c"], limit=2, cursor_of=lambda item: item)
    assert page.items == ["a", "b"]
    assert page.next_cursor == "b"


def test_tool_registry_is_least_privilege() -> None:
    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            name="tenant.read",
            description="Read tenant profile",
            allowed_employees=frozenset({"service"}),
        )
    )
    assert [tool.name for tool in registry.tools_for("service")] == ["tenant.read"]
    assert registry.tools_for("sales") == []
    assert registry.get("missing") is None


def test_scheduler_registers_periodic_jobs() -> None:
    jobs = scheduled_jobs(Settings(env="local", auth_dev_bypass=False))
    assert all(job.misfire is Misfire.SKIP for job in jobs)
    assert {job.code for job in jobs} == {
        "check-alerts",
        "charge-subscriptions",
        "send-outreach",
        "read-replies",
        "send-summaries",
        "run-crawls",
        "weekly-reports",
        "purge-outbox",
        "purge-sessions",
        "purge-unverified-signups",
    }
