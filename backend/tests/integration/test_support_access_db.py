"""Time-limited support access against PostgreSQL: staff ask, only the organization
decides, a standing approval starts access at once, another organization sees nothing, the
window never grows, and the trail is only added to. All data is invented."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.tenants.application.staff import StaffActor
from connect.modules.tenants.application.support_access import ClientActor, SupportAccessDesk
from connect.modules.tenants.infrastructure.support_access_repository import (
    SqlSupportAccessStore,
)
from connect.platform.common.errors import NotFoundError
from connect.platform.tenancy.context import apply_session_context

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
STAFF = StaffActor(uuid4(), "helper@connectanswer.example", frozenset({"tenants.read"}))
ADMIN = ClientActor(uuid4(), "owner@example.test", TENANT)
OTHER_ADMIN = ClientActor(uuid4(), "owner@other.test", OTHER)


def _tenants(admin_engine: Engine) -> None:
    with admin_engine.begin() as connection:
        for tenant_id, slug in ((TENANT, "example"), (OTHER, "other")):
            connection.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                    " updated_at, organization_type, lifecycle_status)"
                    " VALUES (:id, :name, :slug, false, :now, :now, 'business', 'onboarding')"
                ),
                {"id": tenant_id, "name": f"{slug.title()} Co", "slug": slug, "now": NOW},
            )


async def _as_staff(session: AsyncSession) -> None:
    await apply_session_context(
        session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )


async def _as_client(session: AsyncSession, tenant_id: UUID = TENANT) -> None:
    await apply_session_context(
        session, principal_kind="client", tenant_id=tenant_id, tenant_ids=frozenset({tenant_id})
    )


def _desk(session: AsyncSession) -> SupportAccessDesk:
    return SupportAccessDesk(SqlSupportAccessStore(session), clock=lambda: datetime.now(UTC))


async def test_staff_ask_and_only_the_organization_decides(
    admin_engine: Engine, app_session: AsyncSession
) -> None:
    _tenants(admin_engine)
    await _as_staff(app_session)
    grant = await _desk(app_session).ask(STAFF, TENANT, hours=2, reason="look at a sync problem")
    await app_session.commit()
    assert grant.state == "requested"

    # Staff cannot approve their own request, even writing the row directly.
    await _as_staff(app_session)
    with pytest.raises(DBAPIError, match="only the organization decides"):
        await app_session.execute(
            text(
                "UPDATE support_access_grants SET state = 'approved', starts_at = now(),"
                " expires_at = now() + interval '1 hour' WHERE id = :id"
            ),
            {"id": grant.id},
        )
    await app_session.rollback()

    # Another organization's administrator does not see it.
    await _as_client(app_session, OTHER)
    with pytest.raises(NotFoundError):
        await _desk(app_session).client_approve(OTHER_ADMIN, grant.id)
    await app_session.rollback()

    await _as_client(app_session)
    approved = await _desk(app_session).client_approve(ADMIN, grant.id, "go ahead")
    await app_session.commit()
    assert approved.state == "approved" and approved.active(datetime.now(UTC))

    # The window never grows and the request never changes.
    await _as_client(app_session)
    with pytest.raises(DBAPIError):
        await app_session.execute(
            text(
                "UPDATE support_access_grants SET expires_at = expires_at + interval '9 hours'"
                " WHERE id = :id"
            ),
            {"id": grant.id},
        )
    await app_session.rollback()
    await _as_staff(app_session)
    with pytest.raises(DBAPIError, match="time is up"):
        await app_session.execute(
            text("UPDATE support_access_grants SET state = 'expired' WHERE id = :id"),
            {"id": grant.id},
        )
    await app_session.rollback()

    # Acting under it is recorded; the trail is only added to.
    await _as_staff(app_session)
    await _desk(app_session).use(STAFF, grant.id, "viewed AI employees")
    await app_session.commit()
    # The application deletes nothing (no policy lets it), and no one rewrites a line.
    await _as_staff(app_session)
    try:
        gone = await app_session.execute(
            text("DELETE FROM support_access_events WHERE grant_id = :id"), {"id": grant.id}
        )
        assert getattr(gone, "rowcount", 0) == 0
    except DBAPIError:
        pass
    await app_session.rollback()
    with pytest.raises(DBAPIError, match="only added to"), admin_engine.begin() as connection:
        connection.execute(
            text("UPDATE support_access_events SET detail = 'x' WHERE grant_id = :id"),
            {"id": grant.id},
        )

    await _as_client(app_session)
    ended = await _desk(app_session).client_end(ADMIN, grant.id, "done")
    await app_session.commit()
    assert ended.state == "revoked"
    await _as_client(app_session)
    actions = [e.action for e in await _desk(app_session).events(grant.id, tenant_id=TENANT)]
    await app_session.rollback()
    assert actions[:3] == ["requested", "approved", "viewed AI employees"]
    assert actions[-1] == "ended early"

    # The other organization sees none of it.
    await _as_client(app_session, OTHER)
    grants, _, _ = await _desk(app_session).client_list(OTHER_ADMIN)
    await app_session.rollback()
    assert grants == []


async def test_a_standing_approval_lets_staff_start_at_once_and_nothing_else(
    admin_engine: Engine, app_session: AsyncSession
) -> None:
    _tenants(admin_engine)
    await _as_client(app_session)
    standing = await _desk(app_session).add_preapproval(
        ADMIN, max_hours=4, valid_days=30, staff_email=STAFF.email
    )
    await app_session.commit()

    await _as_staff(app_session)
    covered = await _desk(app_session).ask(STAFF, TENANT, hours=3, reason="monthly health check")
    await app_session.commit()
    assert covered.state == "approved" and covered.preapproval_id == standing.id

    # Staff cannot write an approved grant the standing approval does not cover.
    await _as_staff(app_session)
    with pytest.raises(DBAPIError):
        await app_session.execute(
            text(
                "INSERT INTO support_access_grants (id, tenant_id, staff_user_id, staff_email,"
                " reason, hours, state, requested_at, preapproval_id, starts_at, expires_at)"
                " VALUES (:id, :tenant, :staff, :email, 'too long a stay', 10, 'approved',"
                " now(), :pre, now(), now() + interval '10 hours')"
            ),
            {
                "id": uuid4(),
                "tenant": TENANT,
                "staff": STAFF.user_id,
                "email": STAFF.email,
                "pre": standing.id,
            },
        )
    await app_session.rollback()

    # Only the organization writes standing approvals.
    await _as_staff(app_session)
    with pytest.raises(DBAPIError):
        await app_session.execute(
            text(
                "INSERT INTO support_access_preapprovals (id, tenant_id, max_hours, valid_until,"
                " created_by, created_email, created_at)"
                " VALUES (:id, :tenant, 72, now() + interval '1 day', :by, 'x@y.test', now())"
            ),
            {"id": uuid4(), "tenant": TENANT, "by": STAFF.user_id},
        )
    await app_session.rollback()

    await _as_client(app_session)
    await _desk(app_session).revoke_preapproval(ADMIN, standing.id)
    await app_session.commit()
    await _as_staff(app_session)
    after = await _desk(app_session).ask(STAFF, TENANT, hours=1, reason="monthly health check")
    await app_session.commit()
    assert after.state == "requested"
