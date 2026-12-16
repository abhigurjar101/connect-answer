"""Outreach tables. Every row belongs to one tenant."""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    Text,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from connect.platform.persistence.base import Base


class SalesAgentRow(Base):
    """Sam for one tenant: when it was hired, and its settings."""

    __tablename__ = "sales_agents"

    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    hired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    hired_by: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    agent_name: Mapped[str] = mapped_column(Text, nullable=False)
    business_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    from_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    reply_to: Mapped[str] = mapped_column(Text, nullable=False, default="")
    mailing_address: Mapped[str] = mapped_column(Text, nullable=False, default="")
    time_zone: Mapped[str] = mapped_column(Text, nullable=False)
    mode: Mapped[str] = mapped_column(Text, nullable=False)
    test_mode: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    test_address: Mapped[str] = mapped_column(Text, nullable=False, default="")
    follow_up_gap_days: Mapped[int] = mapped_column(Integer, nullable=False)
    max_touches: Mapped[int] = mapped_column(Integer, nullable=False)
    daily_cap: Mapped[int] = mapped_column(Integer, nullable=False)
    window_start: Mapped[str] = mapped_column(Text, nullable=False)
    window_end: Mapped[str] = mapped_column(Text, nullable=False)
    running: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    track_opens: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="off")
    summary_sent_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    signature: Mapped[str] = mapped_column(Text, nullable=False, default="")
    booking_url: Mapped[str] = mapped_column(Text, nullable=False, default="")
    append_booking: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    hot_on: Mapped[str] = mapped_column(Text, nullable=False, default="")
    notify_emails: Mapped[str] = mapped_column(Text, nullable=False, default="")
    report_emails: Mapped[str] = mapped_column(Text, nullable=False, default="")
    weekly_report: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # Weekday numbers, Monday 0, comma-separated (t_0061).
    send_days: Mapped[str] = mapped_column(Text, nullable=False, default="0,1,2,3,4")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesLeadRow(Base):
    __tablename__ = "sales_leads"
    __table_args__ = (
        Index(
            "sales_leads_email_unique",
            "tenant_id",
            "email",
            unique=True,
            postgresql_where=text("email <> ''"),
        ),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    email: Mapped[str] = mapped_column(Text, nullable=False)
    first_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    last_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    company: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    phone: Mapped[str] = mapped_column(Text, nullable=False, default="")
    website: Mapped[str] = mapped_column(Text, nullable=False, default="")
    city: Mapped[str] = mapped_column(Text, nullable=False, default="")
    industry: Mapped[str] = mapped_column(Text, nullable=False, default="")
    notes: Mapped[str] = mapped_column(Text, nullable=False, default="")
    guessed: Mapped[str] = mapped_column(Text, nullable=False, default="")
    template_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_templates.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # How sure the source was of the address, or "" (t_0063).
    certainty: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # The person this one is a backup contact for (t_0063).
    backup_of: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_leads.id", ondelete="SET NULL"), nullable=True
    )
    # Organization link & move tracking.
    org_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_orgs.id", ondelete="SET NULL"), nullable=True
    )
    moved: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Extended identity & custom fields added in t_0119.
    custom_fields: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    phone_e164: Mapped[str] = mapped_column(Text, nullable=False, default="")
    composite_identity_hash: Mapped[str] = mapped_column(Text, nullable=False, default="")


class SalesEmailTemplateRow(Base):
    __tablename__ = "sales_email_templates"

    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_by: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)


class SalesFollowUpRow(Base):
    """The second, third and later emails of the sequence."""

    __tablename__ = "sales_follow_ups"

    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    touch: Mapped[int] = mapped_column(Integer, primary_key=True)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesMailboxRow(Base):
    """The mailbox Sam sends from, Google or Microsoft. The secret and the refresh token
    are encrypted. A Microsoft mailbox has no client id or secret of its own."""

    __tablename__ = "sales_mailboxes"

    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    client_id: Mapped[str] = mapped_column(Text, nullable=False)
    client_secret_sealed: Mapped[str] = mapped_column(Text, nullable=False)
    refresh_token_sealed: Mapped[str] = mapped_column(Text, nullable=False, default="")
    address: Mapped[str] = mapped_column(Text, nullable=False, default="")
    state: Mapped[str] = mapped_column(Text, nullable=False)
    pending_hash: Mapped[str] = mapped_column(Text, nullable=False, default="")
    pending_expires: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    can_read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    replies_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False, default="google")
    mailbox_type: Mapped[str] = mapped_column(Text, nullable=False, default="own")
    connected_user: Mapped[str] = mapped_column(Text, nullable=False, default="")
    personal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    wants_read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesSendRow(Base):
    """One email Sam sent, or tried to. A lead can have only one real first email that is
    not `failed`, which is what stops a second copy."""

    __tablename__ = "sales_sends"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    lead_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_leads.id", ondelete="SET NULL"), nullable=True
    )
    touch: Mapped[int] = mapped_column(Integer, nullable=False)
    to_address: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    is_test: Mapped[bool] = mapped_column(Boolean, nullable=False)
    provider_message_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    template_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_templates.id", ondelete="SET NULL"), nullable=True
    )
    thread_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Our own Message-ID, saved before the provider is called (t_0061).
    header_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # When the Sent folder was last looked at for an `unknown` send (t_0061).
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # A campaign's email: which campaign, enrolment and step (t_0063). Empty otherwise.
    campaign_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_campaigns.id", ondelete="SET NULL"), nullable=True
    )
    enrolment_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_enrolments.id", ondelete="SET NULL"), nullable=True
    )
    step: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # The Message-ID Sam put on a campaign's first email itself (t_0065).
    rfc_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # The extra mailbox it went from; None for the first mailbox (t_0066).
    mailbox_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    # 'A' or 'B' for a step with an experiment, else empty (t_0066).
    variant: Mapped[str] = mapped_column(Text, nullable=False, default="")


class SalesSendTriesRow(Base):
    """Failed tries of one step for one lead, and when the next may be made (t_0061)."""

    __tablename__ = "sales_send_tries"

    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    lead_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_leads.id", ondelete="CASCADE"), primary_key=True
    )
    touch: Mapped[int] = mapped_column(Integer, primary_key=True)
    tries: Mapped[int] = mapped_column(Integer, nullable=False)
    last_error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    next_try_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    stopped: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesReplyRow(Base):
    """A reply to one of Sam's emails. Only the sender, subject and a short preview are
    kept, never the full message."""

    __tablename__ = "sales_replies"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    lead_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_leads.id", ondelete="CASCADE"), nullable=False
    )
    thread_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    message_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    from_address: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    snippet: Mapped[str] = mapped_column(Text, nullable=False)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_test: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # The reply's own Message-ID header (t_0065).
    header_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # The extra mailbox it was read from; None for the first mailbox (t_0066).
    mailbox_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)


class SalesHandoffRow(Base):
    """A lead handed to the team because they look ready to talk."""

    __tablename__ = "sales_handoffs"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    lead_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_leads.id", ondelete="CASCADE"), nullable=False
    )
    reply_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_replies.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(Text, nullable=False)
    meeting_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    team_replied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Sam's summary with evidence, as JSON (t_0065).
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")


class SalesEventRow(Base):
    """An open or a click on one real email. No address, no device details."""

    __tablename__ = "sales_events"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    send_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_sends.id", ondelete="CASCADE"), nullable=False
    )
    lead_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_leads.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False, default="")
    likely_scanner: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    is_test: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class SalesBrainSourceRow(Base):
    __tablename__ = "sales_brain_sources"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesBrainFactRow(Base):
    __tablename__ = "sales_brain_facts"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    source_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_brain_sources.id", ondelete="CASCADE"), nullable=True
    )
    pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesStyleRow(Base):
    __tablename__ = "sales_style"

    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    rules: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesAiUsageRow(Base):
    """How many times an organization used the language model in a month."""

    __tablename__ = "sales_ai_usage"

    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    period: Mapped[str] = mapped_column(Text, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    uses: Mapped[int] = mapped_column(Integer, nullable=False)


class SalesTemplateRow(Base):
    """One of up to 10 emails. One is the default."""

    __tablename__ = "sales_templates"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesGroupRow(Base):
    __tablename__ = "sales_groups"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(Text, nullable=False)
    template_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_templates.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesGroupMemberRow(Base):
    __tablename__ = "sales_group_members"

    group_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_groups.id", ondelete="CASCADE"), primary_key=True
    )
    lead_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_leads.id", ondelete="CASCADE"), primary_key=True
    )
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesBrainPageRow(Base):
    """A page of a customer's website Sam has read, and a hash of its text."""

    __tablename__ = "sales_brain_pages"

    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    url: Mapped[str] = mapped_column(Text, primary_key=True)
    content_hash: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesBrainCrawlRow(Base):
    __tablename__ = "sales_brain_crawls"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    pages_found: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    pages_read: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    facts_added: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The last time the read said it was still working.
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SalesBusinessProfileRow(Base):
    __tablename__ = "sales_business_profiles"

    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True
    )
    profile: Mapped[str] = mapped_column(Text, nullable=False)
    source_url: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesReportRow(Base):
    """One weekly report, kept so the customer can look back."""

    __tablename__ = "sales_reports"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("tenants.id", ondelete="CASCADE"), nullable=False
    )
    period_start: Mapped[date] = mapped_column(Date, nullable=False)
    period_end: Mapped[date] = mapped_column(Date, nullable=False)
    data: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    emailed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# Campaigns (t_0063)


class SalesCampaignRow(Base):
    """One Campaign Plan. `policy` holds the sending policy as JSON."""

    __tablename__ = "sales_campaigns"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    audience_rule: Mapped[str] = mapped_column(Text, nullable=False, default="")
    mailbox: Mapped[str] = mapped_column(Text, nullable=False, default="")
    policy: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    content_mode: Mapped[str] = mapped_column(Text, nullable=False, default="exact")
    state: Mapped[str] = mapped_column(Text, nullable=False, default="draft")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    second_approver_required: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    closure_wait: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    closure_unit: Mapped[str] = mapped_column(Text, nullable=False, default="business")
    hold_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ai_written: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    apply_to: Mapped[str] = mapped_column(Text, nullable=False, default="new_only")
    created_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    launched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # Follow-ups go under the first email (t_0065). Off for locked copy by default.
    thread_follow_ups: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # The AI-assisted plan behind it, or {} (t_0065).
    strategy: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class SalesCampaignStepRow(Base):
    __tablename__ = "sales_campaign_steps"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    campaign_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_campaigns.id", ondelete="CASCADE"), nullable=False
    )
    campaign_version: Mapped[int] = mapped_column(Integer, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    template_key: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    template_version: Mapped[int] = mapped_column(Integer, nullable=False)
    delay: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unit: Mapped[str] = mapped_column(Text, nullable=False, default="business")


class SalesTemplateVersionRow(Base):
    """An immutable version of a campaign email."""

    __tablename__ = "sales_template_versions"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    template_key: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    subject: Mapped[str] = mapped_column(Text, nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False)
    signature: Mapped[str] = mapped_column(Text, nullable=False, default="")
    locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    valid_until: Mapped[date | None] = mapped_column(Date, nullable=True)
    source_document: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ai_written: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)


class SalesEnrolmentRow(Base):
    """One person in one campaign."""

    __tablename__ = "sales_enrolments"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    campaign_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_campaigns.id", ondelete="CASCADE"), nullable=False
    )
    lead_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_leads.id", ondelete="CASCADE"), nullable=False
    )
    state: Mapped[str] = mapped_column(Text, nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    rule: Mapped[str] = mapped_column(Text, nullable=False, default="")
    current_step: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    next_due: Mapped[date | None] = mapped_column(Date, nullable=True)
    campaign_version: Mapped[int] = mapped_column(Integer, nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    # Replies up to this time are dealt with (t_0065).
    replies_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SalesCampaignApprovalRow(Base):
    __tablename__ = "sales_campaign_approvals"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    campaign_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_campaigns.id", ondelete="CASCADE"), nullable=False
    )
    checkpoint: Mapped[str] = mapped_column(Text, nullable=False)
    approved_by: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    approved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    campaign_version: Mapped[int] = mapped_column(Integer, nullable=False)


# Living lists (t_0064)


class SalesOrgRow(Base):
    """An organization, by business email domain or, without one, by normalised name."""

    __tablename__ = "sales_orgs"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    name_key: Mapped[str] = mapped_column(Text, nullable=False)
    domain: Mapped[str] = mapped_column(Text, nullable=False, default="")
    do_not_contact: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesDomainBlockRow(Base):
    """An email domain marked do not contact."""

    __tablename__ = "sales_domain_blocks"

    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    domain: Mapped[str] = mapped_column(Text, primary_key=True)
    created_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesMappingProfileRow(Base):
    __tablename__ = "sales_mapping_profiles"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    signature: Mapped[str] = mapped_column(Text, nullable=False)
    headers: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    mapping: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    approved_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesImportBatchRow(Base):
    """One upload, and for a re-import its difference from Sam's list."""

    __tablename__ = "sales_import_batches"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    filename: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    signature: Mapped[str] = mapped_column(Text, nullable=False, default="")
    profile_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("sales_mapping_profiles.id", ondelete="SET NULL"),
        nullable=True,
    )
    campaign_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_campaigns.id", ondelete="SET NULL"), nullable=True
    )
    state: Mapped[str] = mapped_column(Text, nullable=False)
    counts: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    headers: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    mapping: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    structure_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    diff: Mapped[list[Any]] = mapped_column(JSONB, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    applied_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SalesLeadSourceRow(Base):
    """Where one detail of a lead came from."""

    __tablename__ = "sales_lead_sources"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    lead_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_leads.id", ondelete="CASCADE"), nullable=False
    )
    batch_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("sales_import_batches.id", ondelete="CASCADE"),
        nullable=False,
    )
    field: Mapped[str] = mapped_column(Text, nullable=False)
    source_value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    normalised_value: Mapped[str] = mapped_column(Text, nullable=False, default="")
    certainty: Mapped[str] = mapped_column(Text, nullable=False, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesDomainCheckRow(Base):
    """Whether a domain accepts mail, checked at most once a day."""

    __tablename__ = "sales_domain_checks"

    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    domain: Mapped[str] = mapped_column(Text, primary_key=True)
    checked_on: Mapped[date] = mapped_column(Date, primary_key=True)
    accepts: Mapped[bool] = mapped_column(Boolean, nullable=False)


class SalesReplyReviewRow(Base):
    """What Sam made of one reply with AI, its draft answer and what happened (t_0065)."""

    __tablename__ = "sales_reply_reviews"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    reply_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_replies.id", ondelete="CASCADE"), nullable=False
    )
    lead_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_leads.id", ondelete="CASCADE"), nullable=False
    )
    campaign_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_campaigns.id", ondelete="SET NULL"), nullable=True
    )
    enrolment_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_enrolments.id", ondelete="SET NULL"), nullable=True
    )
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    source: Mapped[str] = mapped_column(Text, nullable=False)
    evidence: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    next_step: Mapped[str] = mapped_column(Text, nullable=False, default="")
    return_on: Mapped[date | None] = mapped_column(Date, nullable=True)
    referral_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    referral_email: Mapped[str] = mapped_column(Text, nullable=False, default="")
    topics: Mapped[list[Any]] = mapped_column(JSONB, nullable=False, default=list)
    draft_subject: Mapped[str] = mapped_column(Text, nullable=False, default="")
    draft_body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    level: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)
    why: Mapped[str] = mapped_column(Text, nullable=False, default="")
    person_kind: Mapped[str] = mapped_column(Text, nullable=False, default="")
    agreed: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    decided_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    send_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_sends.id", ondelete="SET NULL"), nullable=True
    )
    referral_lead_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_leads.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesReplyAutonomyRow(Base):
    """How far Sam may act on one kind of reply. No row: Shadow (t_0065)."""

    __tablename__ = "sales_reply_autonomy"

    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    kind: Mapped[str] = mapped_column(Text, primary_key=True)
    level: Mapped[str] = mapped_column(Text, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesExtraMailboxRow(Base):
    """A mailbox besides the first one, with its own From name, signature and daily
    limit (t_0066). Secrets are encrypted as for `sales_mailboxes`."""

    __tablename__ = "sales_extra_mailboxes"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    label: Mapped[str] = mapped_column(Text, nullable=False, default="")
    from_name: Mapped[str] = mapped_column(Text, nullable=False, default="")
    signature: Mapped[str] = mapped_column(Text, nullable=False, default="")
    daily_cap: Mapped[int] = mapped_column(Integer, nullable=False)
    client_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    client_secret_sealed: Mapped[str] = mapped_column(Text, nullable=False, default="")
    refresh_token_sealed: Mapped[str] = mapped_column(Text, nullable=False, default="")
    address: Mapped[str] = mapped_column(Text, nullable=False, default="")
    state: Mapped[str] = mapped_column(Text, nullable=False)
    pending_hash: Mapped[str] = mapped_column(Text, nullable=False, default="")
    pending_expires: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    connected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    can_read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    replies_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    provider: Mapped[str] = mapped_column(Text, nullable=False, default="google")
    mailbox_type: Mapped[str] = mapped_column(Text, nullable=False, default="own")
    connected_user: Mapped[str] = mapped_column(Text, nullable=False, default="")
    personal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    wants_read: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesMailboxHealthRow(Base):
    """A mailbox whose campaigns were paused for bounces or complaints (t_0066)."""

    __tablename__ = "sales_mailbox_health"

    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    # `default` for the first mailbox, else the extra mailbox's id.
    mailbox_key: Mapped[str] = mapped_column(Text, primary_key=True)
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cleared_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesDomainAuthRow(Base):
    """SPF, DKIM and DMARC for a sending domain, kept for a day (t_0066)."""

    __tablename__ = "sales_domain_auth"

    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    domain: Mapped[str] = mapped_column(Text, primary_key=True)
    checked_on: Mapped[date] = mapped_column(Date, primary_key=True)
    spf: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    dkim: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    dmarc: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    dmarc_policy: Mapped[str] = mapped_column(Text, nullable=False, default="")


class SalesSendingRulesRow(Base):
    """Auto-pause thresholds and an experiment's minimum sample. No row: defaults."""

    __tablename__ = "sales_sending_rules"

    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    bounce_rate: Mapped[float] = mapped_column(Float, nullable=False)
    bounce_min_sends: Mapped[int] = mapped_column(Integer, nullable=False)
    complaint_rate: Mapped[float] = mapped_column(Float, nullable=False)
    experiment_min_sends: Mapped[int] = mapped_column(Integer, nullable=False)
    updated_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesBookingHookRow(Base):
    """A booking webhook is set up. The secret is in the secret store only (t_0066)."""

    __tablename__ = "sales_booking_hooks"

    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    rotated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    rotated_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)


class SalesMeetingRow(Base):
    """A confirmed meeting, from a booking tool or marked by a person (t_0066)."""

    __tablename__ = "sales_meetings"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    lead_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_leads.id", ondelete="CASCADE"), nullable=False
    )
    source: Mapped[str] = mapped_column(Text, nullable=False)
    event_id: Mapped[str] = mapped_column(Text, nullable=False, default="")
    starts_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SalesStepVariantRow(Base):
    """Variant B of one campaign step: its own approved template version (t_0066)."""

    __tablename__ = "sales_step_variants"

    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    campaign_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("sales_campaigns.id", ondelete="CASCADE"), primary_key=True
    )
    campaign_version: Mapped[int] = mapped_column(Integer, primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    kind: Mapped[str] = mapped_column(Text, nullable=False)
    template_key: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    template_version: Mapped[int] = mapped_column(Integer, nullable=False)
    created_by: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class TenantCustomFieldRow(Base):
    """Tenant custom field catalog registered by universal imports or settings (t_0119)."""

    __tablename__ = "tenant_custom_fields"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    tenant_id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), nullable=False)
    entity_type: Mapped[str] = mapped_column(Text, nullable=False)
    field_key: Mapped[str] = mapped_column(Text, nullable=False)
    display_label: Mapped[str] = mapped_column(Text, nullable=False)
    data_type: Mapped[str] = mapped_column(Text, nullable=False, default="text")
    validation_rules: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    is_searchable: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    exposed_to_ai: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_by_job_id: Mapped[UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
