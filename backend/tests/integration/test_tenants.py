"""Tenant persistence against PostgreSQL: the registry and the outbox in the control plane."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from connect.modules.tenants.application.commands import CreateTenantCommand
from connect.modules.tenants.application.services import CreateTenant
from connect.modules.tenants.infrastructure.repository import SqlTenantRepository
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.messaging.models import OutboxRow
from connect.platform.messaging.outbox import SqlInbox, SqlOutbox
from connect.platform.messaging.relay import OutboxMessage, relay_once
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

    # The registry row waits for its own database, which the worker is asked to create.
    _staff(app_session)
    registry = app_session.execute(
        text("SELECT key, status, database_name FROM tenants WHERE id = :id"),
        {"id": created.id.value},
    ).one()
    assert registry.key.startswith("examplemedical")
    assert (registry.status, registry.database_name) == ("provisioning", None)
    operations = app_session.execute(
        text("SELECT kind, state FROM tenant_operation WHERE tenant_id = :id"),
        {"id": created.id.value},
    ).all()
    assert [tuple(row) for row in operations] == [("provision", "queued")]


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


def test_a_failing_handler_keeps_its_row_and_rolls_back_its_work(app_session: Session) -> None:
    _staff(app_session)
    moment = datetime(2026, 11, 12, tzinfo=UTC)
    message_id = SqlOutbox(app_session).append(
        tenant_id=None, event_type="test.fails", payload={}, occurred_at=moment
    )
    SqlOutbox(app_session).append(
        tenant_id=None, event_type="test.works", payload={}, occurred_at=moment
    )
    app_session.flush()

    def fail(session: Session, message: OutboxMessage) -> None:
        SqlOutbox(session).append(
            tenant_id=None, event_type="test.side_effect", payload={}, occurred_at=moment
        )
        session.flush()
        raise ConnectionError("down")

    now = utcnow()
    delivered = relay_once(
        app_session, now=now, handlers={"test.fails": fail, "test.works": lambda _s, _m: None}
    )
    assert [item["event_type"] for item in delivered] == ["test.works"]
    app_session.commit()

    _staff(app_session)
    failed = app_session.get(OutboxRow, message_id)
    assert failed is not None
    assert failed.published_at is None
    assert failed.attempts == 1
    assert failed.next_attempt_at is not None
    side_effects = app_session.scalars(
        select(OutboxRow).where(OutboxRow.event_type == "test.side_effect")
    ).all()
    assert side_effects == []
    assert relay_once(app_session, now=now, handlers={"test.fails": fail}) == []


def test_a_client_cannot_see_an_event_with_no_tenant(app_session: Session) -> None:
    _staff(app_session)
    SqlOutbox(app_session).append(
        tenant_id=None,
        event_type="test.platform",
        payload={},
        occurred_at=datetime(2026, 11, 12, tzinfo=UTC),
    )
    app_session.commit()

    tenant_id = new_id()
    apply_session_context(
        app_session,
        principal_kind="client",
        tenant_id=tenant_id,
        tenant_ids=frozenset({tenant_id}),
    )
    assert app_session.scalars(select(OutboxRow)).all() == []
