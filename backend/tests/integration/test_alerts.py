"""Staff alerts against PostgreSQL (the control plane, decision D21): each check finds its
problem, the alert resolves when the problem is gone, and only staff can see alerts."""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.ext.asyncio import AsyncSession

from connect.hosts.scheduler.alerts import (
    REGISTRY_TABLES,
    protection_findings,
    run_alert_checks,
)
from connect.platform.alerts.alerts import Finding
from connect.platform.alerts.checks import unprotected_tables
from connect.platform.alerts.store import SqlAlertStore
from connect.platform.tenancy.context import apply_session_context

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

NOW = datetime(2026, 11, 16, 15, 0, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
STAFF = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")


def _seed(admin_engine: Engine) -> None:
    with admin_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                " updated_at, organization_type, lifecycle_status, go_live_requested_at)"
                " VALUES (:id, 'Example Clinic', 'example', true, :then, :then, 'clinic',"
                " 'pending_approval', :then)"
            ),
            {"id": TENANT, "then": NOW - timedelta(days=3)},
        )
        connection.execute(
            text(
                "INSERT INTO messaging_outbox (id, tenant_id, event_type, payload,"
                " occurred_at, attempts, failed_at)"
                " VALUES (:id, NULL, 'platform.email_requested',"
                ' \'{"to": "owner@exampleclinic.test"}\', :then, 8, :then)'
            ),
            {"id": uuid4(), "then": NOW - timedelta(hours=2)},
        )
        connection.execute(
            text(
                "INSERT INTO messaging_outbox (id, tenant_id, event_type, payload,"
                " occurred_at, attempts)"
                " VALUES (:id, NULL, 'platform.email_requested', '{}', :then, 0)"
            ),
            {"id": uuid4(), "then": NOW - timedelta(hours=1)},
        )
        connection.execute(
            text(
                "INSERT INTO organization_invitations (id, email, organization_name,"
                " organization_type, invited_by, created_at, expires_at)"
                " VALUES (:id, 'new@exampleclinic.test', 'North Clinic', 'clinic', :by,"
                " :then, :expired)"
            ),
            {
                "id": uuid4(),
                "by": STAFF,
                "then": NOW - timedelta(days=20),
                "expired": NOW - timedelta(days=6),
            },
        )


def _fix(admin_engine: Engine) -> None:
    with admin_engine.begin() as connection:
        connection.execute(text("UPDATE tenants SET lifecycle_status = 'active'"))
        connection.execute(text("DELETE FROM messaging_outbox"))
        connection.execute(text("UPDATE organization_invitations SET revoked_at = now()"))


# Failed sign-ins are recorded in each organization's own database (D30); the scheduler runs
# that check per organization (`sign_in_findings`) and hands the findings in.
SIGN_IN = [
    Finding(
        rule="signin.repeated_failures",
        key="CA-EXAMPLE:account:aaaaaaaaaaaaaaaa",
        severity="warning",
        title="Repeated failed sign-ins on one account (CA-EXAMPLE)",
        detail="10 failed sign-ins on one account since 14:50 UTC.",
    )
]


async def test_checks_open_alerts_and_resolve_them_when_the_problem_is_gone(
    app_session: AsyncSession, admin_engine: Engine
) -> None:
    _seed(admin_engine)
    outcome = await run_alert_checks(app_session, now=NOW, tenant_findings=SIGN_IN)
    await app_session.commit()
    assert (outcome.opened, outcome.resolved) == (5, 0)

    await apply_session_context(
        app_session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    store = SqlAlertStore(app_session)
    alerts = await store.list(state="open", limit=25, offset=0)
    # Most serious first.
    assert [item.severity for item in alerts] == [
        "critical",
        "critical",
        "warning",
        "warning",
        "info",
    ]
    by_rule = {item.rule: item for item in alerts}
    assert set(by_rule) == {
        "delivery.failed",
        "delivery.stalled",
        "approval.waiting",
        "signin.repeated_failures",
        "invitation.expired",
    }
    assert by_rule["approval.waiting"].tenant_id == TENANT
    assert "13 Nov 2026" in by_rule["approval.waiting"].detail
    assert "1 queued messages" in by_rule["delivery.stalled"].detail
    # The payload held an address. The alert must not.
    assert "exampleclinic" not in by_rule["delivery.failed"].detail
    assert await store.open_by_severity() == {"critical": 2, "warning": 2, "info": 1}

    # Running again changes nothing but the time last seen.
    later = NOW + timedelta(minutes=5)
    again = await run_alert_checks(app_session, now=later, tenant_findings=SIGN_IN)
    await app_session.commit()
    assert (again.opened, again.resolved) == (0, 0)

    await apply_session_context(
        app_session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    waiting = by_rule["approval.waiting"]
    await store.acknowledge(waiting.id, by=STAFF, email="reviewer@connectanswer.test", now=later)
    seen = await store.get(waiting.id)
    assert seen is not None
    assert seen.state == "acknowledged"
    assert seen.first_seen_at == NOW
    assert seen.last_seen_at == later
    assert seen.acknowledged_email == "reviewer@connectanswer.test"
    await app_session.commit()

    _fix(admin_engine)
    fixed = await run_alert_checks(app_session, now=NOW + timedelta(minutes=10))
    await app_session.commit()
    assert (fixed.opened, fixed.resolved) == (0, 5)
    await apply_session_context(
        app_session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    assert await store.count(state="open") == 0
    assert await store.count(state="resolved") == 5
    assert await store.count(state="all") == 5


async def test_every_control_plane_tenant_table_is_protected(app_session: AsyncSession) -> None:
    await apply_session_context(
        app_session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    assert await protection_findings(app_session) == []
    # Only the registry's own tables go without row-level security.
    found = {item.key for item in await unprotected_tables(app_session)}
    assert found == {f"table:{name}" for name in REGISTRY_TABLES}


async def test_an_unprotected_tenant_table_is_found(
    app_session: AsyncSession, admin_engine: Engine
) -> None:
    with admin_engine.begin() as connection:
        connection.execute(text("ALTER TABLE tenant_memberships NO FORCE ROW LEVEL SECURITY"))
    try:
        await apply_session_context(
            app_session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        found = await protection_findings(app_session)
        assert [(item.key, item.severity) for item in found] == [
            ("table:tenant_memberships", "critical")
        ]
    finally:
        with admin_engine.begin() as connection:
            connection.execute(text("ALTER TABLE tenant_memberships FORCE ROW LEVEL SECURITY"))


async def test_a_client_cannot_see_or_write_alerts(
    app_session: AsyncSession, admin_engine: Engine
) -> None:
    _seed(admin_engine)
    await run_alert_checks(app_session, now=NOW)
    await app_session.commit()
    await apply_session_context(
        app_session, principal_kind="client", tenant_id=TENANT, tenant_ids=frozenset({TENANT})
    )
    store = SqlAlertStore(app_session)
    assert await store.count(state="all") == 0
    assert await store.list(state="all", limit=25, offset=0) == []
