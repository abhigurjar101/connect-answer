# pyright: reportPrivateUsage=false
"""Full patient identity on Intake's lists (W6) against PostgreSQL: who the grants allow,
by the organization's own catalog (since P29, `intake.patient_identity` alone), what the
catalog sync gives an organization's own role, and the audit entry in its hash-chained
log, with no patient value in it. All data is invented."""

import json
from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import create_engine, pool, text
from sqlalchemy.engine import Engine
from test_outreach_send_db import TENANT, _tenants

from connect.modules.intake.api.dependencies import GrantedIdentity
from connect.modules.intake.application.identity import SHOWN_ACTION, ListIdentity
from connect.modules.tenants.infrastructure.fleet import sync_catalog
from connect.platform.auth.permissions import granted_level
from connect.platform.common.ids import new_id
from connect.platform.persistence.audit_log import SqlAuditLog, verify_chain
from connect.platform.security.catalog import INTAKE_ORDERS, INTAKE_PATIENT_IDENTITY, Level
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

NOW = datetime(2026, 11, 30, tzinfo=UTC)


async def _person(
    tenant_dbs: TenantDatabases, role: str | None, own: dict[str, int] | None = None
) -> UUID:
    """A person with a system role, or none, and grants of their own."""
    user_id = new_id()
    async with tenant_dbs.session(TENANT, admin=True) as session:
        await session.execute(
            text(
                "INSERT INTO app_user (id, email, full_name, email_verified_at, created_at,"
                " updated_at) VALUES (:id, :email, 'Person', :now, :now, :now)"
            ),
            {"id": user_id, "email": f"{user_id.hex[:8]}@example.test", "now": NOW},
        )
        if role is not None:
            await session.execute(
                text(
                    "INSERT INTO user_role (id, tenant_id, user_id, role, created_at)"
                    " VALUES (:id, :tenant, :user, :role, :now)"
                ),
                {"id": new_id(), "tenant": TENANT, "user": user_id, "role": role, "now": NOW},
            )
        for code, level in (own or {}).items():
            await session.execute(
                text(
                    "INSERT INTO user_permission (user_id, functionality_code, level)"
                    " VALUES (:user, :code, :level)"
                ),
                {"user": user_id, "code": code, "level": level},
            )
        await session.commit()
    return user_id


async def test_who_sees_full_identity_and_the_audit_entry_on_real_storage(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    member = await _person(tenant_dbs, "member")
    owner = await _person(tenant_dbs, "owner")
    admin = await _person(tenant_dbs, "admin")
    looks_only = await _person(tenant_dbs, None, {INTAKE_ORDERS: 1})
    works_only = await _person(tenant_dbs, None, {INTAKE_ORDERS: 2})
    granted = await _person(tenant_dbs, None, {INTAKE_ORDERS: 1, INTAKE_PATIENT_IDENTITY: 1})
    member_denied = await _person(tenant_dbs, "member", {INTAKE_PATIENT_IDENTITY: 0})
    stranger = new_id()

    async with tenant_dbs.session(TENANT) as session:
        gate = GrantedIdentity(session)
        # intake.patient_identity read alone decides (P29, 1 December 2026).
        assert await gate.allowed(member) is True
        assert await gate.allowed(owner) is True
        assert await gate.allowed(admin) is True
        assert await gate.allowed(granted) is True
        assert await gate.allowed(looks_only) is False
        # Working orders alone no longer shows names.
        assert await granted_level(session, works_only, INTAKE_ORDERS) is Level.WRITE
        assert await gate.allowed(works_only) is False
        # A deny on the person hides names from a member, who works orders.
        assert await granted_level(session, member_denied, INTAKE_ORDERS) is Level.WRITE
        assert await gate.allowed(member_denied) is False
        assert await gate.allowed(stranger) is False

        lists = ListIdentity(gate, SqlAuditLog(session), TENANT)
        await lists.shown(member, "work list", 3, ["payer", "assignee"])
        await lists.shown(member, "board", 0, ["search"])  # nothing shown, nothing written
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        rows = (
            await session.execute(
                text(
                    "SELECT actor_kind, actor_id, action, target_type, target_id,"
                    " detail::text AS detail FROM audit_entry WHERE action = :action"
                ),
                {"action": SHOWN_ACTION},
            )
        ).all()
        assert len(rows) == 1
        [row] = rows
        assert (row.actor_kind, row.actor_id, row.target_type, row.target_id) == (
            "user",
            member,
            "intake_list",
            "work list",
        )
        assert json.loads(row.detail) == {
            "filters": "assignee,payer",
            "list": "work list",
            "patients": 3,
            "tenant": str(TENANT),
        }
        report = await verify_chain(session)
        assert report.intact and report.entries >= 1


async def _role(tenant_dbs: TenantDatabases, code: str, levels: dict[str, int]) -> UUID:
    """An organization's own role (not a system one) with its levels, and one person in it."""
    async with tenant_dbs.session(TENANT, admin=True) as session:
        await session.execute(
            text("INSERT INTO role (code, name, is_system) VALUES (:code, :name, false)"),
            {"code": code, "name": code.replace("_", " ").title()},
        )
        for functionality, level in levels.items():
            await session.execute(
                text(
                    "INSERT INTO role_permission (role_code, functionality_code, level)"
                    " VALUES (:role, :code, :level)"
                ),
                {"role": code, "code": functionality, "level": level},
            )
        await session.commit()
    return await _person(tenant_dbs, code)


async def test_an_organizations_own_role_that_works_orders_keeps_names_after_the_sync(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    """P29: before, `intake.orders` write showed names. A role the organization made, which
    the system defaults do not reach, is given `intake.patient_identity` read by the
    catalog sync when it works orders and has no level for it; a level it has is kept."""
    _tenants(admin_engine, tenant_dbs)
    clerk = await _role(tenant_dbs, "clerk", {INTAKE_ORDERS: 2})
    hidden = await _role(
        tenant_dbs, "clerk_no_names", {INTAKE_ORDERS: 2, INTAKE_PATIENT_IDENTITY: 0}
    )
    viewer = await _role(tenant_dbs, "viewer", {INTAKE_ORDERS: 1})
    member = await _person(tenant_dbs, "member")

    async with tenant_dbs.session(TENANT) as session:
        gate = GrantedIdentity(session)
        assert await gate.allowed(clerk) is False  # before the sync

    for _ in range(2):  # the fleet runner syncs on every release; the second run is a no-op
        engine = create_engine(tenant_dbs.url(TENANT, admin=True), poolclass=pool.NullPool)
        try:
            with engine.begin() as connection:
                sync_catalog(connection)
        finally:
            engine.dispose()

    async with tenant_dbs.session(TENANT) as session:
        gate = GrantedIdentity(session)
        assert await gate.allowed(clerk) is True
        assert await gate.allowed(hidden) is False  # the organization's deny is kept
        assert await gate.allowed(viewer) is False  # looks at orders only: initials
        assert await gate.allowed(member) is True
        rows = await session.execute(
            text("SELECT role_code, level FROM role_permission WHERE functionality_code = :code"),
            {"code": INTAKE_PATIENT_IDENTITY},
        )
        levels = {str(row.role_code): int(row.level) for row in rows}
    assert levels == {
        "owner": 2,
        "admin": 2,
        "member": 1,
        "clerk": 1,
        "clerk_no_names": 0,
    }
