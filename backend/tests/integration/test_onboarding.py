"""Onboarding against PostgreSQL: the business profile and branches in the organization's
own database, people and invitations in the control plane through row-level security, and
the go-live request."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from connect.modules.identity.infrastructure.people import SqlPeopleDirectory
from connect.modules.tenants.application.people import People
from connect.modules.tenants.application.setup import (
    Actor,
    BranchInput,
    OrganizationSetup,
    ProfileInput,
)
from connect.modules.tenants.domain.organization import Address
from connect.modules.tenants.infrastructure.handlers import build_tenant_handlers
from connect.modules.tenants.infrastructure.invitation_desk import SqlInvitationDesk
from connect.modules.tenants.infrastructure.models import (
    BranchRow,
    InvitationRow,
    MembershipRow,
    ProfileRow,
    TenantRow,
)
from connect.modules.tenants.infrastructure.setup_repository import (
    SqlBranchStore,
    SqlInvitationStore,
    SqlMemberStore,
    SqlProfileStore,
    SqlSkipStore,
    SqlTenantLifecycle,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.messaging.outbox import SqlOutbox
from connect.platform.messaging.relay import relay_once
from connect.platform.tenancy.context import apply_session_context
from testsupport import TenantDatabases

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

NOW = datetime(2026, 11, 16, tzinfo=UTC)
TENANT_A = UUID("11111111-1111-4111-8111-111111111111")
TENANT_B = UUID("44444444-4444-4444-8444-444444444444")
OWNER_A = UUID("33333333-3333-4333-8333-333333333333")
OWNER_B = UUID("55555555-5555-4555-8555-555555555555")
ADDRESS = Address(line1="100 Main St", city="Fairfax", state="VA", postal_code="22030")
BASE = "https://app.example.test"


class Mailbox:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    def send(self, *, to: str, subject: str, body: str) -> str:
        self.sent.append((to, subject, body))
        return subject

    def last_token(self) -> str:
        return self.sent[-1][2].split("#token=")[1].split()[0]


@pytest.fixture
def two_tenants(admin_engine: Engine, tenant_dbs: TenantDatabases, clean_database: None) -> None:
    with admin_engine.begin() as connection:
        for tenant_id, slug, owner in (
            (TENANT_A, "tenant-a", OWNER_A),
            (TENANT_B, "tenant-b", OWNER_B),
        ):
            connection.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, healthcare_enabled, created_at,"
                    " updated_at, organization_type, lifecycle_status)"
                    " VALUES (:id, :name, :slug, true, :now, :now, 'clinic', 'onboarding')"
                ),
                {"id": tenant_id, "name": slug.title(), "slug": slug, "now": NOW},
            )
            connection.execute(
                text(
                    "INSERT INTO tenant_memberships (id, tenant_id, user_id, role, created_at)"
                    " VALUES (:id, :tenant_id, :user_id, 'owner', :now)"
                ),
                {"id": new_id(), "tenant_id": tenant_id, "user_id": owner, "now": NOW},
            )
    tenant_dbs.provision_all()


def _as_owner_a(session: Session) -> Actor:
    apply_session_context(
        session, principal_kind="client", tenant_id=TENANT_A, tenant_ids=frozenset({TENANT_A})
    )
    return Actor(user_id=OWNER_A, is_staff=False, role="owner")


def _setup(session: Session, tenant_session: Session) -> OrganizationSetup:
    """`session` is the control plane; `tenant_session` is the organization's own database."""
    return OrganizationSetup(
        tenants=SqlTenantLifecycle(session),
        profiles=SqlProfileStore(tenant_session),
        branches=SqlBranchStore(tenant_session),
        skips=SqlSkipStore(tenant_session),
        members=SqlMemberStore(session),
        invitations=SqlInvitationStore(session),
        outbox=SqlOutbox(session),
    )


def _people(session: Session) -> People:
    return People(
        members=SqlMemberStore(session),
        invitations=SqlInvitationStore(session),
        directory=SqlPeopleDirectory(session),
        outbox=SqlOutbox(session),
    )


def _invite(session: Session, email: str, role: str = "member") -> str:
    """Invite as tenant A's owner, let the worker send it, and return the emailed token."""
    actor = _as_owner_a(session)
    _people(session).invite(actor, TENANT_A, email=email, role=role)
    session.commit()
    mailbox = Mailbox()
    apply_session_context(session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset())
    relay_once(session, now=utcnow(), handlers=build_tenant_handlers(mailbox, web_base_url=BASE))
    session.commit()
    assert mailbox.sent[-1][0] == email
    return mailbox.last_token()


def _complete_setup(session: Session, tenant_session: Session) -> Actor:
    actor = _as_owner_a(session)
    setup = _setup(session, tenant_session)
    setup.save_profile(
        actor,
        TENANT_A,
        ProfileInput(
            legal_name="Tenant A LLC",
            tax_id="12-3456789",
            npi="",
            address=ADDRESS,
            go_live_date=None,
        ),
    )
    setup.add_branch(
        actor, TENANT_A, BranchInput(name="Main Office", address=ADDRESS, phone="", npi="")
    )
    return actor


def test_setup_is_stored_and_the_checklist_reflects_it(
    app_session: Session, tenant_dbs: TenantDatabases, two_tenants: None
) -> None:
    with tenant_dbs.session(TENANT_A) as tenant_session:
        _complete_setup(app_session, tenant_session)
        tenant_session.commit()
        app_session.commit()

    with tenant_dbs.session(TENANT_A) as tenant_session:
        actor = _as_owner_a(app_session)
        tenant, checklist = _setup(app_session, tenant_session).checklist(actor, TENANT_A)
    assert tenant.lifecycle_status == "onboarding"
    statuses = {item.key: item.status for item in checklist.sections}
    assert statuses["organization_profile"] == "completed"
    assert statuses["branches"] == "completed"
    assert checklist.can_request_go_live is True


def test_a_tenant_cannot_read_or_change_another_tenants_setup(
    app_session: Session, tenant_dbs: TenantDatabases, two_tenants: None
) -> None:
    with tenant_dbs.session(TENANT_B, admin=True) as session_b:
        session_b.execute(
            text(
                "INSERT INTO tenant_profiles (tenant_id, legal_name, updated_at)"
                " VALUES (:id, 'Tenant B LLC', :now)"
            ),
            {"id": TENANT_B, "now": NOW},
        )
        session_b.execute(
            text(
                "INSERT INTO tenant_branches (id, tenant_id, name, created_at, updated_at)"
                " VALUES (:id, :tenant_id, 'B Office', :now, :now)"
            ),
            {"id": new_id(), "tenant_id": TENANT_B, "now": NOW},
        )
        session_b.commit()

    # B's setup is in B's database. A's database has none of it, even asked by B's id, and
    # changing everything there changes nothing of B's.
    with tenant_dbs.session(TENANT_A) as session_a:
        assert session_a.scalars(select(ProfileRow.tenant_id)).all() == []
        assert session_a.scalars(select(BranchRow.tenant_id)).all() == []
        assert SqlProfileStore(session_a).get(TENANT_B) is None
        changed = session_a.execute(update(ProfileRow).values(legal_name="Taken over"))
        assert changed.rowcount == 0  # pyright: ignore[reportAttributeAccessIssue]
        session_a.commit()
    with tenant_dbs.session(TENANT_B) as session_b:
        profile = SqlProfileStore(session_b).get(TENANT_B)
        assert profile is not None and profile.legal_name == "Tenant B LLC"
        assert session_b.scalars(select(BranchRow.name)).all() == ["B Office"]

    # People are still in the control plane, kept apart by row-level security.
    _as_owner_a(app_session)
    assert SqlMemberStore(app_session).list(TENANT_B) == []

    # Naming another tenant as active does not help: it is not in the caller's list.
    apply_session_context(
        app_session, principal_kind="client", tenant_id=TENANT_B, tenant_ids=frozenset({TENANT_A})
    )
    app_session.add(
        InvitationRow(
            id=new_id(),
            tenant_id=TENANT_B,
            email="planted@example.test",
            role="admin",
            invited_by=OWNER_A,
            created_at=NOW,
        )
    )
    with pytest.raises(DBAPIError):
        app_session.flush()


def test_an_invited_person_joins_only_the_inviting_tenant_with_the_invited_role(
    app_session: Session, admin_engine: Engine, two_tenants: None
) -> None:
    token = _invite(app_session, "new.person@example.test", role="member")
    # With no session context the row is invisible, so read it as staff.
    assert app_session.execute(text("SELECT count(*) FROM tenant_invitations")).scalar_one() == 0
    apply_session_context(
        app_session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    stored = app_session.execute(text("SELECT token_hash FROM tenant_invitations")).scalar_one()
    assert stored != token

    desk = SqlInvitationDesk(app_session)
    preview = desk.preview(token)
    assert preview is not None
    assert (preview.tenant_id, preview.organization_name, preview.email, preview.role) == (
        TENANT_A,
        "Tenant-A",
        "new.person@example.test",
        "member",
    )
    assert desk.preview("not-the-token") is None

    user_id = new_id()
    assert desk.accept(token, user_id, now=utcnow()) is True
    app_session.commit()
    with admin_engine.connect() as connection:
        rows = connection.execute(
            text("SELECT tenant_id, role FROM tenant_memberships WHERE user_id = :id"),
            {"id": user_id},
        ).all()
    assert [tuple(row) for row in rows] == [(TENANT_A, "member")]
    assert desk.accept(token, new_id(), now=utcnow()) is False
    assert desk.preview(token) is None


def test_holding_an_invitation_token_allows_nothing_but_that_membership(
    app_session: Session, two_tenants: None
) -> None:
    token = _invite(app_session, "new.person@example.test", role="member")
    desk = SqlInvitationDesk(app_session)
    user_id = new_id()

    def holder() -> None:
        desk._as_holder(token, user_id=user_id)  # pyright: ignore[reportPrivateUsage]

    for tenant_id, member, role in (
        (TENANT_A, user_id, "admin"),
        (TENANT_A, user_id, "owner"),
        (TENANT_B, user_id, "member"),
        (TENANT_A, new_id(), "member"),
    ):
        holder()
        app_session.add(
            MembershipRow(
                id=new_id(), tenant_id=tenant_id, user_id=member, role=role, created_at=NOW
            )
        )
        with pytest.raises(DBAPIError):
            app_session.flush()
        app_session.rollback()

    holder()
    assert app_session.scalars(select(TenantRow.id)).all() == []
    assert app_session.scalars(select(MembershipRow.id)).all() == []
    assert len(app_session.scalars(select(InvitationRow.id)).all()) == 1


def test_a_revoked_or_resent_invitation_stops_working(
    app_session: Session, two_tenants: None
) -> None:
    first = _invite(app_session, "new.person@example.test")
    actor = _as_owner_a(app_session)
    invitation = SqlInvitationStore(app_session).list(TENANT_A)[0]

    _people(app_session).resend(actor, TENANT_A, invitation.id)
    app_session.commit()
    mailbox = Mailbox()
    apply_session_context(
        app_session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
    )
    relay_once(
        app_session, now=utcnow(), handlers=build_tenant_handlers(mailbox, web_base_url=BASE)
    )
    app_session.commit()
    second = mailbox.last_token()
    desk = SqlInvitationDesk(app_session)
    assert desk.preview(first) is None
    assert desk.preview(second) is not None
    app_session.rollback()

    actor = _as_owner_a(app_session)
    _people(app_session).revoke(actor, TENANT_A, invitation.id)
    app_session.commit()
    assert desk.preview(second) is None
    assert desk.accept(second, new_id(), now=utcnow()) is False


def test_a_tenant_can_ask_to_go_live_but_cannot_activate_itself(
    app_session: Session, admin_engine: Engine, tenant_dbs: TenantDatabases, two_tenants: None
) -> None:
    with tenant_dbs.session(TENANT_A) as tenant_session:
        _complete_setup(app_session, tenant_session)
        tenant_session.commit()
        app_session.commit()

    _as_owner_a(app_session)
    for status in ("active", "suspended"):
        with pytest.raises(DBAPIError), app_session.begin_nested():
            app_session.execute(
                update(TenantRow).where(TenantRow.id == TENANT_A).values(lifecycle_status=status)
            )
    others = app_session.execute(
        update(TenantRow)
        .where(TenantRow.id == TENANT_B)
        .values(lifecycle_status="pending_approval")
    )
    assert others.rowcount == 0  # pyright: ignore[reportAttributeAccessIssue]

    with tenant_dbs.session(TENANT_A) as tenant_session:
        actor = _as_owner_a(app_session)
        _setup(app_session, tenant_session).request_go_live(actor, TENANT_A)
        app_session.commit()
    with admin_engine.connect() as connection:
        statuses = dict(
            connection.execute(text("SELECT slug, lifecycle_status FROM tenants")).all()  # pyright: ignore[reportArgumentType]
        )
    assert statuses == {"tenant-a": "pending_approval", "tenant-b": "onboarding"}
