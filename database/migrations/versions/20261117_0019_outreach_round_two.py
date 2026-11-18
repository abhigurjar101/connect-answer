"""Outreach, round two: several emails and groups, richer leads, hot-lead rules and alerts,
a full website read for the Brain, and weekly reports.

- `sales_templates` holds up to 10 emails. The one email saved so far is copied in as the
  default. `sales_email_templates` is left in place, unused, so a downgrade loses nothing.
- `sales_groups` and `sales_group_members`: named groups of leads, each optionally tied to
  one of the emails.
- Leads get title, phone, website, city, industry, notes, which of their details were
  guessed, and an email of their own.
- `sales_agents` gets the signature, booking link, which replies count as hot, who is told
  about a hot lead, and who gets the weekly report.
- The Brain gets a record of website pages read, of each website read, a business profile,
  and a rule that the same fact is never stored twice.
- `sales_reports` keeps each weekly report.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261117_0019"
down_revision: str | None = "20261117_0018"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SCHEMA = "public"

_STAFF = "current_setting('app.principal_kind', true) = 'staff'"
_IN_MY_TENANTS = (
    "tenant_id::text = ANY ("
    "string_to_array(coalesce(current_setting('app.tenant_ids', true), ''), ','))"
)
_IS_ACTIVE_TENANT = (
    "current_setting('app.tenant_id', true) <> '' "
    "AND tenant_id::text = current_setting('app.tenant_id', true)"
)
_MINE = f"({_STAFF} OR ({_IS_ACTIVE_TENANT} AND {_IN_MY_TENANTS}))"

_NEW_TABLES = (
    "sales_templates",
    "sales_groups",
    "sales_group_members",
    "sales_brain_pages",
    "sales_brain_crawls",
    "sales_business_profiles",
    "sales_reports",
)

_GRANTS = """
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'connect_app') THEN
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.sales_templates TO connect_app;
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.sales_groups TO connect_app;
    GRANT SELECT, INSERT, DELETE ON TABLE public.sales_group_members TO connect_app;
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE public.sales_brain_pages TO connect_app;
    GRANT SELECT, INSERT, UPDATE ON TABLE public.sales_brain_crawls TO connect_app;
    GRANT SELECT, INSERT, UPDATE ON TABLE public.sales_business_profiles TO connect_app;
    GRANT SELECT, INSERT, UPDATE ON TABLE public.sales_reports TO connect_app;
  END IF;
END
$$
"""


def _tenant(primary: bool = False) -> sa.Column[sa.Uuid]:
    return sa.Column(
        "tenant_id",
        sa.Uuid(),
        sa.ForeignKey("public.tenants.id", ondelete="CASCADE"),
        primary_key=primary,
        nullable=False,
    )


def _text(name: str, default: str = "") -> sa.Column[sa.Text]:
    return sa.Column(name, sa.Text(), nullable=False, server_default=default)


def upgrade() -> None:
    # Several emails, and groups of leads.
    op.create_table(
        "sales_templates",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "name", name="sales_templates_name_unique"),
        schema=_SCHEMA,
    )
    op.create_index(
        "sales_templates_one_default",
        "sales_templates",
        ["tenant_id"],
        unique=True,
        schema=_SCHEMA,
        postgresql_where=sa.text("is_default"),
    )
    op.execute(
        sa.text(
            "INSERT INTO public.sales_templates "
            "(id, tenant_id, name, subject, body, is_default, created_at, updated_at) "
            "SELECT gen_random_uuid(), tenant_id, 'Main email', subject, body, true, "
            "updated_at, updated_at FROM public.sales_email_templates"
        )
    )
    op.create_table(
        "sales_groups",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column(
            "template_id",
            sa.Uuid(),
            sa.ForeignKey("public.sales_templates.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("tenant_id", "name", name="sales_groups_name_unique"),
        schema=_SCHEMA,
    )
    op.create_table(
        "sales_group_members",
        sa.Column(
            "group_id",
            sa.Uuid(),
            sa.ForeignKey("public.sales_groups.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "lead_id",
            sa.Uuid(),
            sa.ForeignKey("public.sales_leads.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        _tenant(),
        sa.Column("added_at", sa.DateTime(timezone=True), nullable=False),
        schema=_SCHEMA,
    )
    op.create_index(
        "sales_group_members_lead_idx",
        "sales_group_members",
        ["tenant_id", "lead_id"],
        schema=_SCHEMA,
    )

    # Richer leads.
    for name in ("title", "phone", "website", "city", "industry", "notes", "guessed"):
        op.add_column("sales_leads", _text(name), schema=_SCHEMA)
    op.add_column(
        "sales_leads",
        sa.Column(
            "template_id",
            sa.Uuid(),
            sa.ForeignKey("public.sales_templates.id", ondelete="SET NULL"),
            nullable=True,
        ),
        schema=_SCHEMA,
    )
    op.drop_constraint("sales_leads_source", "sales_leads", schema=_SCHEMA)
    op.create_check_constraint(
        "sales_leads_source",
        "sales_leads",
        "source IN ('manual', 'import', 'file')",
        schema=_SCHEMA,
    )
    op.add_column(
        "sales_sends",
        sa.Column(
            "template_id",
            sa.Uuid(),
            sa.ForeignKey("public.sales_templates.id", ondelete="SET NULL"),
            nullable=True,
        ),
        schema=_SCHEMA,
    )

    # Signature, booking link, hot-lead rules, alerts, the weekly report.
    for name, default in (
        ("signature", ""),
        ("booking_url", ""),
        ("hot_on", "interested,call_request,question,booking_click"),
        ("notify_emails", ""),
        ("report_emails", ""),
    ):
        op.add_column("sales_agents", _text(name, default), schema=_SCHEMA)
    op.add_column(
        "sales_agents",
        sa.Column("append_booking", sa.Boolean(), nullable=False, server_default=sa.true()),
        schema=_SCHEMA,
    )
    op.add_column(
        "sales_agents",
        sa.Column("weekly_report", sa.Boolean(), nullable=False, server_default=sa.true()),
        schema=_SCHEMA,
    )

    # Hot leads: why each one is hot, and whether the team has answered.
    op.add_column("sales_handoffs", _text("reason"), schema=_SCHEMA)
    op.add_column(
        "sales_handoffs",
        sa.Column("team_replied_at", sa.DateTime(timezone=True), nullable=True),
        schema=_SCHEMA,
    )
    op.add_column(
        "sales_handoffs",
        sa.Column("reminded_at", sa.DateTime(timezone=True), nullable=True),
        schema=_SCHEMA,
    )
    op.add_column(
        "sales_handoffs",
        sa.Column("notified_at", sa.DateTime(timezone=True), nullable=True),
        schema=_SCHEMA,
    )
    op.drop_constraint("sales_replies_kind", "sales_replies", schema=_SCHEMA)
    op.create_check_constraint(
        "sales_replies_kind",
        "sales_replies",
        "kind IN ('interested', 'call_request', 'question', 'not_now', 'not_interested', "
        "'wrong_person', 'opt_out', 'complaint', 'out_of_office', 'auto_reply', 'bounce', "
        "'other', 'team')",
        schema=_SCHEMA,
    )

    # The Brain grows: pages read, each website read, the business profile.
    op.create_table(
        "sales_brain_pages",
        _tenant(primary=True),
        sa.Column("url", sa.Text(), primary_key=True),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("title", sa.Text(), nullable=False, server_default=""),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=False),
        schema=_SCHEMA,
    )
    op.create_table(
        "sales_brain_crawls",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("pages_found", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("pages_read", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("facts_added", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'done', 'failed')", name="sales_brain_crawls_status"
        ),
        schema=_SCHEMA,
    )
    op.create_index(
        "sales_brain_crawls_queue_idx",
        "sales_brain_crawls",
        ["status", "created_at"],
        schema=_SCHEMA,
    )
    op.create_table(
        "sales_business_profiles",
        _tenant(primary=True),
        sa.Column("profile", sa.Text(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False, server_default=""),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        schema=_SCHEMA,
    )
    op.execute(
        sa.text(
            "DELETE FROM public.sales_brain_facts a USING public.sales_brain_facts b "
            "WHERE a.tenant_id = b.tenant_id AND lower(a.text) = lower(b.text) "
            "AND (a.created_at, a.id) > (b.created_at, b.id)"
        )
    )
    op.drop_constraint("sales_brain_facts_kind", "sales_brain_facts", schema=_SCHEMA)
    op.create_check_constraint(
        "sales_brain_facts_kind",
        "sales_brain_facts",
        "kind IN ('about', 'offer', 'proof', 'objection', 'faq', 'how', 'audience', "
        "'team', 'contact', 'other')",
        schema=_SCHEMA,
    )
    op.execute(
        sa.text(
            "CREATE UNIQUE INDEX sales_brain_facts_once ON public.sales_brain_facts "
            "(tenant_id, md5(lower(text)))"
        )
    )

    # Weekly reports.
    op.create_table(
        "sales_reports",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _tenant(),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("data", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("emailed_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint("tenant_id", "period_start", name="sales_reports_week_unique"),
        schema=_SCHEMA,
    )

    op.execute(sa.text(_GRANTS))
    for table in _NEW_TABLES:
        op.execute(sa.text(f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY"))
        op.execute(sa.text(f"ALTER TABLE public.{table} FORCE ROW LEVEL SECURITY"))
        op.execute(
            sa.text(
                f"CREATE POLICY {table}_tenant ON public.{table} "
                f"FOR ALL USING {_MINE} WITH CHECK {_MINE}"
            )
        )


def downgrade() -> None:
    op.drop_table("sales_reports", schema=_SCHEMA)
    op.execute(sa.text("DROP INDEX IF EXISTS public.sales_brain_facts_once"))
    op.execute(
        sa.text(
            "UPDATE public.sales_brain_facts SET kind = 'other' WHERE kind IN ('team', 'contact')"
        )
    )
    op.drop_constraint("sales_brain_facts_kind", "sales_brain_facts", schema=_SCHEMA)
    op.create_check_constraint(
        "sales_brain_facts_kind",
        "sales_brain_facts",
        "kind IN ('about', 'offer', 'proof', 'objection', 'faq', 'how', 'audience', 'other')",
        schema=_SCHEMA,
    )
    op.drop_table("sales_business_profiles", schema=_SCHEMA)
    op.drop_table("sales_brain_crawls", schema=_SCHEMA)
    op.drop_table("sales_brain_pages", schema=_SCHEMA)
    op.execute(sa.text("DELETE FROM public.sales_replies WHERE kind = 'team'"))
    op.drop_constraint("sales_replies_kind", "sales_replies", schema=_SCHEMA)
    op.create_check_constraint(
        "sales_replies_kind",
        "sales_replies",
        "kind IN ('interested', 'call_request', 'question', 'not_now', 'not_interested', "
        "'wrong_person', 'opt_out', 'complaint', 'out_of_office', 'auto_reply', 'bounce', "
        "'other')",
        schema=_SCHEMA,
    )
    for name in ("notified_at", "reminded_at", "team_replied_at", "reason"):
        op.drop_column("sales_handoffs", name, schema=_SCHEMA)
    for name in (
        "weekly_report",
        "append_booking",
        "report_emails",
        "notify_emails",
        "hot_on",
        "booking_url",
        "signature",
    ):
        op.drop_column("sales_agents", name, schema=_SCHEMA)
    op.drop_column("sales_sends", "template_id", schema=_SCHEMA)
    op.execute(sa.text("UPDATE public.sales_leads SET source = 'import' WHERE source = 'file'"))
    op.drop_constraint("sales_leads_source", "sales_leads", schema=_SCHEMA)
    op.create_check_constraint(
        "sales_leads_source", "sales_leads", "source IN ('manual', 'import')", schema=_SCHEMA
    )
    op.drop_column("sales_leads", "template_id", schema=_SCHEMA)
    for name in ("guessed", "notes", "industry", "city", "website", "phone", "title"):
        op.drop_column("sales_leads", name, schema=_SCHEMA)
    op.drop_table("sales_group_members", schema=_SCHEMA)
    op.drop_table("sales_groups", schema=_SCHEMA)
    op.drop_table("sales_templates", schema=_SCHEMA)
