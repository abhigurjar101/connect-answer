"""Tenant persistence against PostgreSQL."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy.orm import Session

from connect.modules.tenants.application.commands import CreateTenantCommand
from connect.modules.tenants.application.services import CreateTenant
from connect.modules.tenants.infrastructure.repository import SqlTenantRepository
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.messaging.models import OutboxRow
from connect.platform.messaging.outbox import SqlInbox, SqlOutbox
from connect.platform.messaging.relay import relay_once
from connect.platform.tenancy.context import apply_session_context

pytestmark = pytest.mark.integration


def _staff(session: Session) -> None:
    apply_session_context(session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset())


def test_create_tenant_is_visible_to_staff(app_session: Session) -> None:
    _staff(app_session)
    moment = datetime(2026, 11, 12, tzinfo=UTC)
    created = CreateTenant(
        SqlTenantRepository(app_session), SqlOutbox(app_session), clock=lambda: moment
    ).execute(
        CreateTenantCommand(name="Example Medical", slug="example-medical", healthcare_enabled=True)
    )
    found = SqlTenantRepository(app_session).get(created.id)
    assert found is not None
    assert found.slug == "example-medical"
    app_session.commit()


def test_outbox_relay_marks_messages_published(app_session: Session) -> None:
    _staff(app_session)
    moment = datetime(2026, 11, 12, tzinfo=UTC)
    CreateTenant(
        SqlTenantRepository(app_session), SqlOutbox(app_session), clock=lambda: moment
    ).execute(CreateTenantCommand(name="Relay", slug="relay", healthcare_enabled=False))
    delivered = relay_once(app_session, now=utcnow())
    assert len(delivered) == 1
    assert delivered[0]["event_type"] == "tenant.created"
    app_session.commit()

    _staff(app_session)
    row = app_session.get(OutboxRow, UUID(delivered[0]["message_id"]))
    assert row is not None
    assert row.published_at is not None


def test_inbox_dedupes_a_message(app_session: Session) -> None:
    _staff(app_session)
    inbox = SqlInbox(app_session)
    message_id = new_id()
    received = datetime(2026, 11, 12, tzinfo=UTC)
    CreateTenant(
        SqlTenantRepository(app_session),
        SqlOutbox(app_session),
        clock=lambda: received,
    ).execute(CreateTenantCommand(name="Inbox", slug="inbox", healthcare_enabled=False))
    tenant = SqlTenantRepository(app_session).get_by_slug("inbox")
    assert tenant is not None
    assert inbox.record(tenant_id=tenant.id.value, message_id=message_id, received_at=received)
    assert (
        inbox.record(tenant_id=tenant.id.value, message_id=message_id, received_at=received)
        is False
    )
