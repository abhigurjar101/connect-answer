"""Sam against PostgreSQL: what is stored, and that one tenant cannot touch another's
leads, settings or email."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from connect.modules.outreach.application.desk import Actor, SalesDesk
from connect.modules.outreach.domain.lead import clean_lead
from connect.modules.outreach.domain.template import clean_template
from connect.modules.outreach.infrastructure.repository import (
    SqlAgentStore,
    SqlFollowUpStore,
    SqlGroupStore,
    SqlLeadStore,
    SqlMailboxStore,
    SqlTemplateStore,
)
from connect.platform.tenancy.context import apply_session_context

pytestmark = [pytest.mark.integration, pytest.mark.isolation]

NOW = datetime(2026, 11, 17, 15, 0, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
OWNER = Actor(user_id=UUID("33333333-3333-4333-8333-333333333333"), administrator=True)
ADA = clean_lead(email="ada@example.com", first_name="Ada", last_name="Lovelace", company="Acme")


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


def _as_client(session: Session, tenant_id: UUID) -> SalesDesk:
    apply_session_context(
        session, principal_kind="client", tenant_id=tenant_id, tenant_ids=frozenset({tenant_id})
    )
    return SalesDesk(
        agents=SqlAgentStore(session),
        leads=SqlLeadStore(session),
        templates=SqlTemplateStore(session),
        mailboxes=SqlMailboxStore(session),
        follow_ups=SqlFollowUpStore(session),
        groups=SqlGroupStore(session),
        clock=lambda: NOW,
    )


def test_a_non_medical_tenant_in_setup_hires_sam_and_keeps_its_work(
    admin_engine: Engine, app_session: Session
) -> None:
    _tenants(admin_engine)
    desk = _as_client(app_session, TENANT)
    desk.hire(OWNER, TENANT, business_name="Example Co")
    desk.add_lead(TENANT, ADA)
    result = desk.import_leads(
        TENANT, "Email,First Name,Company\nADA@example.com,Ada,Acme\nbo@example.com,Bo,Zed\n"
    )
    desk.save_template(OWNER, TENANT, clean_template(subject="Hi {{firstName}}", body="Hello."))
    app_session.commit()

    desk = _as_client(app_session, TENANT)
    assert (result.added, result.duplicates) == (1, 1)
    overview = desk.overview(TENANT)
    assert overview.agent is not None
    assert overview.agent.settings.test_mode is True
    assert (overview.active_leads, overview.template_saved) == (2, True)
    assert desk.leads(TENANT, query="zed", status=None, limit=25, offset=0).total == 1
    assert desk.preview(TENANT, lead_id=None).subject == "Hi Ada"


def test_one_tenant_sees_nothing_of_anothers_sam(
    admin_engine: Engine, app_session: Session
) -> None:
    _tenants(admin_engine)
    desk = _as_client(app_session, TENANT)
    desk.hire(OWNER, TENANT, business_name="Example Co")
    lead = desk.add_lead(TENANT, ADA)
    desk.save_template(OWNER, TENANT, clean_template(subject="Hello", body="Hi."))
    app_session.commit()

    # Signed in to the other tenant, even a query that names the first tenant finds nothing.
    other = _as_client(app_session, OTHER)
    assert other.overview(TENANT).agent is None
    assert SqlLeadStore(app_session).get(TENANT, lead.id) is None
    assert SqlLeadStore(app_session).count(TENANT, query="", status=None) == 0
    assert SqlTemplateStore(app_session).get(TENANT) is None
    app_session.rollback()

    # And it cannot write a lead into the first tenant.
    _as_client(app_session, OTHER)
    with pytest.raises(DBAPIError):
        app_session.execute(
            text(
                "INSERT INTO sales_leads (id, tenant_id, email, status, source, created_at,"
                " updated_at) VALUES (gen_random_uuid(), :tenant, 'x@example.com', 'active',"
                " 'manual', now(), now())"
            ),
            {"tenant": TENANT},
        )
    app_session.rollback()


def test_no_rows_are_visible_without_a_signed_in_principal(
    admin_engine: Engine, app_session: Session
) -> None:
    _tenants(admin_engine)
    desk = _as_client(app_session, TENANT)
    desk.hire(OWNER, TENANT, business_name="Example Co")
    desk.add_lead(TENANT, ADA)
    app_session.commit()

    for table in ("sales_agents", "sales_leads", "sales_email_templates"):
        assert app_session.scalar(text(f"SELECT count(*) FROM {table}")) == 0
