# pyright: reportPrivateUsage=false
"""Teams, account administration and sign-in rules against PostgreSQL: a team with a
manager and members (one name per organization, case aside), the CRM showing a rep only
their teams' accounts, a task given to a team, deactivating and reactivating a person,
their activity read back from the audit log, and the organization's sign-in rules saved
and read by sign-in. All names are invented."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from test_outreach_send_db import TENANT, _tenants

from connect.composition.crm.wiring import crm_with
from connect.composition.directory.wiring import directory_service
from connect.composition.identity.teams import team_directory
from connect.composition.workqueue.wiring import workqueue_service
from connect.modules.directory.domain.entries import Place
from connect.modules.identity.application.administration import (
    AdminActor,
    OrganizationSignIn,
    PeopleAccounts,
    PersonActivity,
    Teams,
)
from connect.modules.identity.application.services import SignInPolicy
from connect.modules.identity.infrastructure.administration import (
    SqlAccountStore,
    SqlActivitySource,
    SqlSignInSettingsStore,
    SqlTeamStore,
    organization_sign_in_settings,
)
from connect.modules.identity.infrastructure.repository import SqlAuthEventLog
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.messaging.outbox import SqlOutbox
from connect.platform.persistence.audit_log import SqlAuditLog
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration]

ADMIN = UUID("33333333-3333-4333-8333-333333333301")
LEAD = UUID("33333333-3333-4333-8333-333333333302")
REP = UUID("33333333-3333-4333-8333-333333333303")
OTHER_REP = UUID("33333333-3333-4333-8333-333333333304")
NOW = datetime(2026, 12, 1, 9, 0, tzinfo=UTC)


async def _people(tenant_dbs: TenantDatabases) -> None:
    async with tenant_dbs.session(TENANT, admin=True) as session:
        for user_id, name, role in (
            (ADMIN, "Avery Admin", "admin"),
            (LEAD, "Lee Lead", "member"),
            (REP, "Robin Rep", "member"),
            (OTHER_REP, "Morgan Other", "member"),
        ):
            await session.execute(
                text(
                    "INSERT INTO app_user (id, email, full_name, email_verified_at, created_at,"
                    " updated_at) VALUES (:id, :email, :name, now(), now(), now())"
                ),
                {"id": user_id, "email": f"{user_id.hex[-4:]}@example.test", "name": name},
            )
            await session.execute(
                text(
                    "INSERT INTO user_role (id, tenant_id, user_id, role, created_at)"
                    " VALUES (:id, :tenant, :user, :role, now())"
                ),
                {"id": uuid4(), "tenant": TENANT, "user": user_id, "role": role},
            )
        await session.commit()


@pytest.mark.isolation
async def test_teams_scope_the_crm_and_take_tasks(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    await _people(tenant_dbs)
    actor = AdminActor(user_id=ADMIN, is_staff=False, role="admin")
    async with tenant_dbs.session(TENANT) as session:
        accounts = SqlAccountStore(session)
        teams = Teams(teams=SqlTeamStore(session), accounts=accounts, audit=SqlAuditLog(session))
        west = await teams.create(actor, TENANT, name="West", manager_user_id=LEAD)
        await teams.add_member(actor, TENANT, west.team.id, REP)
        with pytest.raises(ConflictError, match="already has this name"):
            await teams.create(actor, TENANT, name="WEST")
        # The failed insert left the transaction usable.
        east = await teams.create(actor, TENANT, name="East")
        await teams.add_member(actor, TENANT, east.team.id, OTHER_REP)

        directory = directory_service(session)
        crm = crm_with(session)
        owned = {}
        for owner, name in ((REP, "Robin's Clinic"), (OTHER_REP, "Morgan's Clinic")):
            place = await directory.add_place(TENANT, ADMIN, Place(uuid4(), TENANT, name, NOW, NOW))
            view = await crm.add_account(
                TENANT, ADMIN, directory_kind="place", directory_id=place.id, owner_user_id=owner
            )
            owned[owner] = view.account.id
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        scope = team_directory(session)
        assert await scope.people_in_view(TENANT, LEAD) == {LEAD, REP}
        crm = crm_with(session)
        crm.limit_to(await scope.people_in_view(TENANT, LEAD))
        found, total = await crm.accounts(TENANT)
        assert total == 1 and found[0].account.id == owned[REP]
        with pytest.raises(NotFoundError):
            await crm.account(TENANT, owned[OTHER_REP])
        place = await directory_service(session).add_place(
            TENANT, LEAD, Place(uuid4(), TENANT, "Another Clinic", NOW, NOW)
        )
        with pytest.raises(ValidationError, match="yourself or someone in your teams"):
            await crm.add_account(
                TENANT, LEAD, directory_kind="place", directory_id=place.id, owner_user_id=OTHER_REP
            )
        await session.rollback()

    async with tenant_dbs.session(TENANT) as session:
        work = workqueue_service(session)
        task = await work.add_task(
            TENANT,
            REP,
            title="Call the clinic back",
            record_type="crm_account",
            record_id=owned[REP],
            assigned_team_id=west.team.id,
        )
        await session.commit()
    async with tenant_dbs.session(TENANT) as session:
        work = workqueue_service(session)
        found_tasks, total = await work.tasks(TENANT, LEAD, view="teams")
        assert total == 1 and found_tasks[0].id == task.id
        assert await work.tasks(TENANT, OTHER_REP, view="teams") == ([], 0)


@pytest.mark.isolation
async def test_deactivation_activity_and_sign_in_rules(
    admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None
) -> None:
    _tenants(admin_engine, tenant_dbs)
    await _people(tenant_dbs)
    actor = AdminActor(user_id=ADMIN, is_staff=False, role="admin")
    async with tenant_dbs.session(TENANT) as session:
        store = SqlAccountStore(session)
        audit = SqlAuditLog(session)
        settings = SqlSignInSettingsStore(session)
        people = PeopleAccounts(
            accounts=store,
            events=SqlAuthEventLog(session),
            settings=settings,
            outbox=SqlOutbox(session),
            audit=audit,
            policy=SignInPolicy(),
        )
        view = await people.deactivate(actor, TENANT, REP)
        assert view.status == "deactivated" and view.account.deactivated_at is not None
        await people.reactivate(actor, TENANT, REP)
        await people.unlock(actor, TENANT, REP)
        await OrganizationSignIn(settings=settings, audit=audit).save(
            actor, TENANT, require_two_step=True, session_hours=8, lockout_failures=4
        )
        await session.commit()

    async with tenant_dbs.session(TENANT) as session:
        entries = await PersonActivity(
            accounts=SqlAccountStore(session), source=SqlActivitySource(session)
        ).activity(actor, TENANT, REP)
        labels = [item.label for item in entries]
        assert "Account deactivated" in labels and "Account reactivated" in labels
        assert "An administrator lifted the lock" in labels
        rules = await organization_sign_in_settings(session)
        assert rules is not None and rules.require_two_step
        assert (rules.session_hours, rules.lockout_failures) == (8, 4)
        status = await session.scalar(
            text("SELECT status FROM app_user WHERE id = :id"), {"id": REP}
        )
        assert status == "active"
