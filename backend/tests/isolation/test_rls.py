"""Row-level security for the restricted application role."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from connect.modules.tenants.infrastructure.models import MembershipRow, TenantRow
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

TENANT_A = UUID("11111111-1111-4111-8111-111111111111")
TENANT_B = UUID("44444444-4444-4444-8444-444444444444")
USER_A = UUID("33333333-3333-4333-8333-333333333333")
USER_B = UUID("55555555-5555-4555-8555-555555555555")
NOW = datetime(2026, 11, 12, tzinfo=UTC)


def test_app_role_cannot_bypass_rls(app_session: Session) -> None:
    assert role_enforces_rls(app_session) is True


def test_client_cannot_read_or_write_outside_its_tenant(
    app_session: Session,
    admin_engine: Engine,
) -> None:
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at, updated_at)
                VALUES
                  (:tenant_a, 'A', 'tenant-a', false, :now, :now),
                  (:tenant_b, 'B', 'tenant-b', false, :now, :now)
                """
            ),
            {"tenant_a": TENANT_A, "tenant_b": TENANT_B, "now": NOW},
        )
        connection.execute(
            text(
                """
                INSERT INTO tenant_memberships (id, tenant_id, user_id, role, created_at)
                VALUES
                  (:membership_a, :tenant_a, :user_a, 'owner', :now),
                  (:membership_b, :tenant_b, :user_b, 'owner', :now)
                """
            ),
            {
                "membership_a": UUID("22222222-2222-4222-8222-222222222222"),
                "membership_b": UUID("66666666-6666-4666-8666-666666666666"),
                "tenant_a": TENANT_A,
                "tenant_b": TENANT_B,
                "user_a": USER_A,
                "user_b": USER_B,
                "now": NOW,
            },
        )

    apply_session_context(
        app_session,
        principal_kind="client",
        tenant_id=TENANT_A,
        tenant_ids=frozenset({TENANT_A}),
    )
    visible = set(app_session.scalars(select(MembershipRow.tenant_id)).all())
    assert visible == {TENANT_A}

    app_session.add(
        MembershipRow(
            id=UUID("77777777-7777-4777-8777-777777777777"),
            tenant_id=TENANT_B,
            user_id=UUID("88888888-8888-4888-8888-888888888888"),
            role="member",
            created_at=NOW,
        )
    )
    with pytest.raises(DBAPIError):
        app_session.flush()
    app_session.rollback()

    apply_session_context(
        app_session,
        principal_kind="client",
        tenant_id=None,
        tenant_ids=frozenset(),
    )
    app_session.add(
        TenantRow(
            id=UUID("99999999-9999-4999-8999-999999999999"),
            name="Unscoped",
            slug="unscoped",
            healthcare_enabled=False,
            created_at=NOW,
            updated_at=NOW,
        )
    )
    with pytest.raises(DBAPIError):
        app_session.flush()


def test_a_person_reads_their_own_memberships_and_no_one_elses(
    app_session: Session,
    admin_engine: Engine,
) -> None:
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                """
                INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at, updated_at)
                VALUES
                  (:tenant_a, 'A', 'tenant-a', false, :now, :now),
                  (:tenant_b, 'B', 'tenant-b', false, :now, :now)
                """
            ),
            {"tenant_a": TENANT_A, "tenant_b": TENANT_B, "now": NOW},
        )
        connection.execute(
            text(
                """
                INSERT INTO tenant_memberships (id, tenant_id, user_id, role, created_at)
                VALUES
                  (:membership_a, :tenant_a, :user_a, 'owner', :now),
                  (:membership_b, :tenant_b, :user_b, 'owner', :now)
                """
            ),
            {
                "membership_a": UUID("22222222-2222-4222-8222-222222222222"),
                "membership_b": UUID("66666666-6666-4666-8666-666666666666"),
                "tenant_a": TENANT_A,
                "tenant_b": TENANT_B,
                "user_a": USER_A,
                "user_b": USER_B,
                "now": NOW,
            },
        )

    # Signed in, tenants not yet known: only the person's own membership is visible.
    apply_session_context(
        app_session,
        principal_kind="client",
        tenant_id=None,
        tenant_ids=frozenset(),
        user_id=USER_A,
    )
    assert set(app_session.scalars(select(MembershipRow.user_id)).all()) == {USER_A}
    assert app_session.scalars(select(TenantRow.id)).all() == []

    # Knowing who you are is not a way to write: the membership still needs a tenant.
    app_session.add(
        MembershipRow(
            id=UUID("77777777-7777-4777-8777-777777777777"),
            tenant_id=TENANT_B,
            user_id=USER_A,
            role="owner",
            created_at=NOW,
        )
    )
    with pytest.raises(DBAPIError):
        app_session.flush()
    app_session.rollback()

    # No user and no tenants: nothing is visible.
    apply_session_context(
        app_session, principal_kind="client", tenant_id=None, tenant_ids=frozenset()
    )
    assert app_session.scalars(select(MembershipRow.user_id)).all() == []
