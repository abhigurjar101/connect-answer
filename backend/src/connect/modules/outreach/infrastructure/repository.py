"""SQL storage for outreach. Row-level security limits every query to the caller's
tenant; the tenant filter in each query is there as well, not instead."""

import base64
import builtins
from datetime import date, datetime, timedelta
from typing import Any, cast
from uuid import UUID

from sqlalchemy import Text as SqlText
from sqlalchemy import and_, delete, func, literal, or_, select, update
from sqlalchemy import cast as sql_cast
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from connect.modules.outreach.application.ports import StoredMailbox
from connect.modules.outreach.domain.agent import (
    DEFAULT_SEND_DAYS,
    Mode,
    SalesAgent,
    Settings,
    Summary,
)
from connect.modules.outreach.domain.brain import Fact, FactKind, Source, SourceKind
from connect.modules.outreach.domain.crawl import (
    Crawl,
    CrawlStatus,
    Profile,
    profile_from_json,
    profile_json,
)
from connect.modules.outreach.domain.groups import Group, SavedTemplate
from connect.modules.outreach.domain.lead import Lead, LeadDetails, LeadSource, LeadStatus
from connect.modules.outreach.domain.mailbox import MailboxState, MailboxType, Provider
from connect.modules.outreach.domain.replies import (
    Handoff,
    HandoffStatus,
    Reply,
    ReplyKind,
)
from connect.modules.outreach.domain.report import ReportRow, Totals
from connect.modules.outreach.domain.retry import Tries
from connect.modules.outreach.domain.sending import Send, SendStatus
from connect.modules.outreach.domain.template import EmailTemplate
from connect.modules.outreach.domain.tracking import Event
from connect.modules.outreach.domain.weekly import (
    EmailStats,
    WeeklyReport,
    WeekNumbers,
    from_json,
    to_json,
)
from connect.modules.outreach.infrastructure.models import (
    SalesAgentRow,
    SalesAiUsageRow,
    SalesBrainCrawlRow,
    SalesBrainFactRow,
    SalesBrainPageRow,
    SalesBrainSourceRow,
    SalesBusinessProfileRow,
    SalesDomainBlockRow,
    SalesEnrolmentRow,
    SalesEventRow,
    SalesFollowUpRow,
    SalesGroupMemberRow,
    SalesGroupRow,
    SalesHandoffRow,
    SalesLeadRow,
    SalesMailboxRow,
    SalesOrgRow,
    SalesReplyRow,
    SalesReportRow,
    SalesSendRow,
    SalesSendTriesRow,
    SalesStyleRow,
    SalesTemplateRow,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import place


def _agent(row: SalesAgentRow) -> SalesAgent:
    return SalesAgent(
        tenant_id=row.tenant_id,
        hired_at=row.hired_at,
        hired_by=row.hired_by,
        settings=Settings(
            agent_name=row.agent_name,
            business_name=row.business_name,
            from_name=row.from_name,
            reply_to=row.reply_to,
            mailing_address=row.mailing_address,
            time_zone=row.time_zone,
            mode=cast(Mode, row.mode),
            test_mode=row.test_mode,
            test_address=row.test_address,
            follow_up_gap_days=row.follow_up_gap_days,
            max_touches=row.max_touches,
            daily_cap=row.daily_cap,
            window_start=row.window_start,
            window_end=row.window_end,
            running=row.running,
            track_opens=row.track_opens,
            summary=cast(Summary, row.summary),
            summary_sent_on=row.summary_sent_on,
            signature=row.signature,
            booking_url=row.booking_url,
            append_booking=row.append_booking,
            hot_on=_split(row.hot_on),
            notify_emails=_split(row.notify_emails),
            report_emails=_split(row.report_emails),
            weekly_report=row.weekly_report,
            send_days=_days(row.send_days),
        ),
    )


def lead_of(row: SalesLeadRow) -> Lead:
    """A lead as stored. Also used by the campaign store."""
    return _lead(row)


def _lead(row: SalesLeadRow) -> Lead:
    return Lead(
        id=row.id,
        tenant_id=row.tenant_id,
        email=row.email,
        first_name=row.first_name,
        last_name=row.last_name,
        company=row.company,
        status=cast(LeadStatus, row.status),
        source=cast(LeadSource, row.source),
        created_at=row.created_at,
        title=row.title,
        phone=row.phone,
        website=row.website,
        city=row.city,
        industry=row.industry,
        notes=row.notes,
        guessed=_split(row.guessed),
        template_id=row.template_id,
        certainty=row.certainty,
        backup_of=row.backup_of,
        org_id=row.org_id,
        moved=row.moved,
        custom_fields={str(k): str(v) for k, v in dict(row.custom_fields or {}).items()},
        phone_e164=row.phone_e164 or "",
        composite_identity_hash=row.composite_identity_hash or "",
    )


def _split(value: str) -> tuple[str, ...]:
    return tuple(part for part in value.split(",") if part)


def _days(value: str) -> tuple[int, ...]:
    days = tuple(sorted({int(part) for part in _split(value) if part.isdigit()}))
    # The column's check keeps it to 0..6 and never empty; Monday to Friday if it were.
    return days or DEFAULT_SEND_DAYS


class SqlAgentStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID) -> SalesAgent | None:
        row = await self._session.scalar(
            select(SalesAgentRow)
            .where(SalesAgentRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _agent(row)

    async def save(self, agent: SalesAgent, *, now: datetime) -> None:
        settings = agent.settings
        values = {
            "agent_name": settings.agent_name,
            "business_name": settings.business_name,
            "from_name": settings.from_name,
            "reply_to": settings.reply_to,
            "mailing_address": settings.mailing_address,
            "time_zone": settings.time_zone,
            "mode": settings.mode,
            "test_mode": settings.test_mode,
            "test_address": settings.test_address,
            "follow_up_gap_days": settings.follow_up_gap_days,
            "max_touches": settings.max_touches,
            "daily_cap": settings.daily_cap,
            "window_start": settings.window_start,
            "window_end": settings.window_end,
            "running": settings.running,
            "track_opens": settings.track_opens,
            "summary": settings.summary,
            "summary_sent_on": settings.summary_sent_on,
            "signature": settings.signature,
            "booking_url": settings.booking_url,
            "append_booking": settings.append_booking,
            "hot_on": ",".join(settings.hot_on),
            "notify_emails": ",".join(settings.notify_emails),
            "report_emails": ",".join(settings.report_emails),
            "weekly_report": settings.weekly_report,
            "send_days": ",".join(str(day) for day in settings.send_days),
            "updated_at": now,
        }
        await self._session.execute(
            insert(SalesAgentRow)
            .values(
                tenant_id=agent.tenant_id,
                hired_at=agent.hired_at,
                hired_by=agent.hired_by,
                **values,
            )
            .on_conflict_do_update(index_elements=[SalesAgentRow.tenant_id], set_=values)
        )

    async def summary_tenants(self) -> list[UUID]:
        rows = await self._session.scalars(
            select(SalesAgentRow.tenant_id).where(SalesAgentRow.summary != "off")
        )
        return list(rows)

    async def mark_summary_sent(self, tenant_id: UUID, day: date, *, now: datetime) -> None:
        await self._session.execute(
            update(SalesAgentRow)
            .where(SalesAgentRow.tenant_id == tenant_id)
            .values(summary_sent_on=day, updated_at=now)
        )

    async def report_tenants(self) -> list[UUID]:
        rows = await self._session.scalars(
            # Every organization with Sam gets its report kept; the email goes only to the
            # addresses it chose.
            select(SalesAgentRow.tenant_id)
        )
        return list(rows)

    async def running_tenants(self) -> list[UUID]:
        rows = await self._session.scalars(
            select(SalesAgentRow.tenant_id).where(
                SalesAgentRow.running.is_(True), SalesAgentRow.mode == "automatic"
            )
        )
        return list(rows)


class SqlLeadStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID, lead_id: UUID) -> Lead | None:
        row = await self._session.scalar(
            select(SalesLeadRow)
            .where(SalesLeadRow.tenant_id == tenant_id, SalesLeadRow.id == lead_id)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _lead(row)

    async def known_emails(self, tenant_id: UUID, emails: list[str]) -> dict[str, LeadStatus]:
        non_empty = [email for email in emails if email]
        if not non_empty:
            return {}
        rows = await self._session.execute(
            select(SalesLeadRow.email, SalesLeadRow.status).where(
                SalesLeadRow.tenant_id == tenant_id,
                SalesLeadRow.email != "",
                SalesLeadRow.email.in_(non_empty),
            )
        )
        return {email: cast(LeadStatus, status) for email, status in rows}

    async def add(self, leads: list[Lead]) -> None:
        if not leads:
            return
        await self._session.execute(
            insert(SalesLeadRow)
            .values(
                [
                    {
                        "id": lead.id,
                        "tenant_id": lead.tenant_id,
                        "email": lead.email,
                        "first_name": lead.first_name,
                        "last_name": lead.last_name,
                        "company": lead.company,
                        "status": lead.status,
                        "source": lead.source,
                        "created_at": lead.created_at,
                        "title": lead.title,
                        "phone": lead.phone,
                        "website": lead.website,
                        "city": lead.city,
                        "industry": lead.industry,
                        "notes": lead.notes,
                        "guessed": ",".join(lead.guessed),
                        "template_id": lead.template_id,
                        "certainty": lead.certainty,
                        "backup_of": lead.backup_of,
                        "org_id": lead.org_id,
                        "moved": lead.moved,
                        "custom_fields": lead.custom_fields,
                        "phone_e164": lead.phone_e164,
                        "composite_identity_hash": lead.composite_identity_hash,
                        "updated_at": lead.created_at,
                    }
                    for lead in leads
                ]
            )
            # Concurrent imports sharing a non-empty email never fail either worker.
            .on_conflict_do_nothing(
                index_elements=["tenant_id", "email"],
                index_where=SalesLeadRow.email != "",
            )
        )

    async def set_status(
        self, tenant_id: UUID, lead_id: UUID, status: LeadStatus, *, now: datetime
    ) -> None:
        await self._session.execute(
            update(SalesLeadRow)
            .where(SalesLeadRow.tenant_id == tenant_id, SalesLeadRow.id == lead_id)
            .values(status=status, updated_at=now)
        )

    @staticmethod
    def _where(
        tenant_id: UUID,
        query: str,
        status: str | None,
        group_id: UUID | None = None,
        needs: bool = False,
    ) -> list[ColumnElement[bool]]:
        filters: list[ColumnElement[bool]] = [SalesLeadRow.tenant_id == tenant_id]
        if status is not None:
            filters.append(SalesLeadRow.status == status)
        if group_id is not None:
            filters.append(
                select(SalesGroupMemberRow.lead_id)
                .where(
                    SalesGroupMemberRow.group_id == group_id,
                    SalesGroupMemberRow.lead_id == SalesLeadRow.id,
                )
                .exists()
            )
        if needs:
            filters.append(
                or_(
                    SalesLeadRow.email == "",
                    SalesLeadRow.first_name == "",
                    SalesLeadRow.company == "",
                    SalesLeadRow.guessed != "",
                )
            )
        if query:
            escaped = query.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like = f"%{escaped}%"
            filters.append(
                or_(
                    SalesLeadRow.email.like(like, escape="\\"),
                    func.lower(SalesLeadRow.first_name).like(like, escape="\\"),
                    func.lower(SalesLeadRow.last_name).like(like, escape="\\"),
                    func.lower(SalesLeadRow.company).like(like, escape="\\"),
                    func.lower(SalesLeadRow.phone).like(like, escape="\\"),
                    func.lower(SalesLeadRow.phone_e164).like(like, escape="\\"),
                    func.lower(sql_cast(SalesLeadRow.custom_fields, SqlText)).like(
                        like, escape="\\"
                    ),
                )
            )
        return filters

    async def list(
        self,
        tenant_id: UUID,
        *,
        query: str,
        status: str | None,
        limit: int,
        offset: int,
        group_id: UUID | None = None,
        needs: bool = False,
    ) -> list[Lead]:
        rows = await self._session.scalars(
            select(SalesLeadRow)
            .where(*self._where(tenant_id, query, status, group_id, needs))
            .order_by(SalesLeadRow.created_at.desc(), SalesLeadRow.email)
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_lead(row) for row in rows]

    async def count(
        self,
        tenant_id: UUID,
        *,
        query: str,
        status: str | None,
        group_id: UUID | None = None,
        needs: bool = False,
    ) -> int:
        statement = (
            select(func.count())
            .select_from(SalesLeadRow)
            .where(*self._where(tenant_id, query, status, group_id, needs))
        )
        return int(await self._session.scalar(statement) or 0)

    async def update(
        self,
        tenant_id: UUID,
        lead_id: UUID,
        details: LeadDetails,
        *,
        template_id: UUID | None,
        now: datetime,
    ) -> None:
        await self._session.execute(
            update(SalesLeadRow)
            .where(SalesLeadRow.tenant_id == tenant_id, SalesLeadRow.id == lead_id)
            .values(
                first_name=details.first_name,
                last_name=details.last_name,
                company=details.company,
                title=details.title,
                phone=details.phone,
                website=details.website,
                city=details.city,
                industry=details.industry,
                notes=details.notes,
                guessed=",".join(details.guessed),
                custom_fields=details.custom_fields,
                template_id=template_id,
                updated_at=now,
            )
        )

    async def ids_for(self, tenant_id: UUID, emails: builtins.list[str]) -> builtins.list[UUID]:
        non_empty = [email for email in emails if email]
        if not non_empty:
            return []
        rows = await self._session.scalars(
            select(SalesLeadRow.id).where(
                SalesLeadRow.tenant_id == tenant_id,
                SalesLeadRow.email != "",
                SalesLeadRow.email.in_(non_empty),
            )
        )
        return list(rows)

    async def first_active(self, tenant_id: UUID) -> Lead | None:
        row = await self._session.scalar(
            select(SalesLeadRow)
            .where(
                SalesLeadRow.tenant_id == tenant_id,
                SalesLeadRow.status == "active",
                SalesLeadRow.email != "",
            )
            .order_by(SalesLeadRow.created_at, SalesLeadRow.email)
            .limit(1)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _lead(row)


def _template(row: SalesTemplateRow) -> SavedTemplate:
    return SavedTemplate(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        subject=row.subject,
        body=row.body,
        is_default=row.is_default,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


class SqlTemplateStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _default(self, tenant_id: UUID) -> SalesTemplateRow | None:
        return await self._session.scalar(
            select(SalesTemplateRow)
            .where(SalesTemplateRow.tenant_id == tenant_id, SalesTemplateRow.is_default.is_(True))
            .execution_options(populate_existing=True)
        )

    async def get(self, tenant_id: UUID) -> EmailTemplate | None:
        row = await self._default(tenant_id)
        return None if row is None else EmailTemplate(subject=row.subject, body=row.body)

    async def save(
        self, tenant_id: UUID, template: EmailTemplate, *, by: UUID, now: datetime
    ) -> None:
        row = await self._default(tenant_id)
        if row is not None:
            await self.update(
                tenant_id,
                row.id,
                name=row.name,
                subject=template.subject,
                body=template.body,
                now=now,
            )
            return
        await self.add(
            SavedTemplate(
                id=new_id(),
                tenant_id=tenant_id,
                name="Main email",
                subject=template.subject,
                body=template.body,
                is_default=True,
                created_at=now,
                updated_at=now,
            )
        )

    async def all(self, tenant_id: UUID) -> list[SavedTemplate]:
        rows = await self._session.scalars(
            select(SalesTemplateRow)
            .where(SalesTemplateRow.tenant_id == tenant_id)
            .order_by(SalesTemplateRow.is_default.desc(), SalesTemplateRow.created_at)
            .execution_options(populate_existing=True)
        )
        return [_template(row) for row in rows]

    async def by_id(self, tenant_id: UUID, template_id: UUID) -> SavedTemplate | None:
        row = await self._session.scalar(
            select(SalesTemplateRow)
            .where(SalesTemplateRow.tenant_id == tenant_id, SalesTemplateRow.id == template_id)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _template(row)

    async def add(self, template: SavedTemplate) -> None:
        await self._session.execute(
            insert(SalesTemplateRow).values(
                id=template.id,
                tenant_id=template.tenant_id,
                name=template.name,
                subject=template.subject,
                body=template.body,
                is_default=template.is_default,
                created_at=template.created_at,
                updated_at=template.updated_at,
            )
        )

    async def update(
        self,
        tenant_id: UUID,
        template_id: UUID,
        *,
        name: str,
        subject: str,
        body: str,
        now: datetime,
    ) -> None:
        await self._session.execute(
            update(SalesTemplateRow)
            .where(SalesTemplateRow.tenant_id == tenant_id, SalesTemplateRow.id == template_id)
            .values(name=name, subject=subject, body=body, updated_at=now)
        )

    async def remove(self, tenant_id: UUID, template_id: UUID) -> None:
        await self._session.execute(
            delete(SalesTemplateRow).where(
                SalesTemplateRow.tenant_id == tenant_id, SalesTemplateRow.id == template_id
            )
        )

    async def make_default(self, tenant_id: UUID, template_id: UUID) -> None:
        # Two statements in one transaction; the unique index allows one default at a time.
        await self._session.execute(
            update(SalesTemplateRow)
            .where(SalesTemplateRow.tenant_id == tenant_id, SalesTemplateRow.is_default.is_(True))
            .values(is_default=False)
        )
        await self._session.execute(
            update(SalesTemplateRow)
            .where(SalesTemplateRow.tenant_id == tenant_id, SalesTemplateRow.id == template_id)
            .values(is_default=True)
        )


class SqlGroupStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def _size(self) -> Any:
        return (
            select(func.count())
            .select_from(SalesGroupMemberRow)
            .where(SalesGroupMemberRow.group_id == SalesGroupRow.id)
            .scalar_subquery()
        )

    def _group(self, row: SalesGroupRow, size: int) -> Group:
        return Group(
            id=row.id,
            tenant_id=row.tenant_id,
            name=row.name,
            template_id=row.template_id,
            created_at=row.created_at,
            size=size,
        )

    async def all(self, tenant_id: UUID) -> list[Group]:
        rows = await self._session.execute(
            select(SalesGroupRow, self._size())
            .where(SalesGroupRow.tenant_id == tenant_id)
            .order_by(SalesGroupRow.created_at, SalesGroupRow.name)
            .execution_options(populate_existing=True)
        )
        return [self._group(row, int(size or 0)) for row, size in rows]

    async def by_id(self, tenant_id: UUID, group_id: UUID) -> Group | None:
        found = (
            await self._session.execute(
                select(SalesGroupRow, self._size())
                .where(SalesGroupRow.tenant_id == tenant_id, SalesGroupRow.id == group_id)
                .execution_options(populate_existing=True)
            )
        ).first()
        return None if found is None else self._group(found[0], int(found[1] or 0))

    async def add(self, group: Group) -> None:
        await self._session.execute(
            insert(SalesGroupRow).values(
                id=group.id,
                tenant_id=group.tenant_id,
                name=group.name,
                template_id=group.template_id,
                created_at=group.created_at,
            )
        )

    async def update(
        self, tenant_id: UUID, group_id: UUID, *, name: str, template_id: UUID | None
    ) -> None:
        await self._session.execute(
            update(SalesGroupRow)
            .where(SalesGroupRow.tenant_id == tenant_id, SalesGroupRow.id == group_id)
            .values(name=name, template_id=template_id)
        )

    async def remove(self, tenant_id: UUID, group_id: UUID) -> None:
        await self._session.execute(
            delete(SalesGroupRow).where(
                SalesGroupRow.tenant_id == tenant_id, SalesGroupRow.id == group_id
            )
        )

    async def add_members(
        self, tenant_id: UUID, group_id: UUID, lead_ids: list[UUID], *, now: datetime
    ) -> int:
        if not lead_ids:
            return 0
        # Only this organization's leads: the select is limited to them.
        chosen = select(
            literal(group_id).label("group_id"),
            SalesLeadRow.id,
            literal(tenant_id).label("tenant_id"),
            literal(now).label("added_at"),
        ).where(SalesLeadRow.tenant_id == tenant_id, SalesLeadRow.id.in_(lead_ids))
        added = (
            await self._session.execute(
                insert(SalesGroupMemberRow)
                .from_select(["group_id", "lead_id", "tenant_id", "added_at"], chosen)
                .on_conflict_do_nothing()
                .returning(SalesGroupMemberRow.lead_id)
            )
        ).all()
        return len(added)

    async def remove_members(self, tenant_id: UUID, group_id: UUID, lead_ids: list[UUID]) -> int:
        if not lead_ids:
            return 0
        gone = (
            await self._session.execute(
                delete(SalesGroupMemberRow)
                .where(
                    SalesGroupMemberRow.tenant_id == tenant_id,
                    SalesGroupMemberRow.group_id == group_id,
                    SalesGroupMemberRow.lead_id.in_(lead_ids),
                )
                .returning(SalesGroupMemberRow.lead_id)
            )
        ).all()
        return len(gone)

    async def templates_for(self, tenant_id: UUID, lead_ids: list[UUID]) -> dict[UUID, UUID]:
        if not lead_ids:
            return {}
        rows = await self._session.execute(
            select(SalesGroupMemberRow.lead_id, SalesGroupRow.template_id)
            .join(SalesGroupRow, SalesGroupRow.id == SalesGroupMemberRow.group_id)
            .where(
                SalesGroupMemberRow.tenant_id == tenant_id,
                SalesGroupMemberRow.lead_id.in_(lead_ids),
                SalesGroupRow.template_id.is_not(None),
            )
            .order_by(SalesGroupRow.created_at, SalesGroupRow.id)
        )
        found: dict[UUID, UUID] = {}
        for lead_id, template_id in rows:
            if lead_id not in found and template_id is not None:
                found[lead_id] = template_id
        return found

    async def groups_of(self, tenant_id: UUID, lead_ids: list[UUID]) -> dict[UUID, list[UUID]]:
        if not lead_ids:
            return {}
        rows = await self._session.execute(
            select(SalesGroupMemberRow.lead_id, SalesGroupMemberRow.group_id).where(
                SalesGroupMemberRow.tenant_id == tenant_id,
                SalesGroupMemberRow.lead_id.in_(lead_ids),
            )
        )
        found: dict[UUID, list[UUID]] = {}
        for lead_id, group_id in rows:
            found.setdefault(lead_id, []).append(group_id)
        return found


class SqlFollowUpStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def all(self, tenant_id: UUID) -> dict[int, EmailTemplate]:
        rows = await self._session.scalars(
            select(SalesFollowUpRow)
            .where(SalesFollowUpRow.tenant_id == tenant_id)
            .order_by(SalesFollowUpRow.touch)
            .execution_options(populate_existing=True)
        )
        return {row.touch: EmailTemplate(subject=row.subject, body=row.body) for row in rows}

    async def save(
        self, tenant_id: UUID, touch: int, template: EmailTemplate, *, now: datetime
    ) -> None:
        values = {"subject": template.subject, "body": template.body, "updated_at": now}
        await self._session.execute(
            insert(SalesFollowUpRow)
            .values(tenant_id=tenant_id, touch=touch, **values)
            .on_conflict_do_update(
                index_elements=[SalesFollowUpRow.tenant_id, SalesFollowUpRow.touch], set_=values
            )
        )

    async def delete(self, tenant_id: UUID, touch: int) -> None:
        await self._session.execute(
            delete(SalesFollowUpRow).where(
                SalesFollowUpRow.tenant_id == tenant_id, SalesFollowUpRow.touch == touch
            )
        )


# The mailbox's client id, client secret and refresh token are sealed with the
# organization's own data key (D38, AES-256-GCM), bound to the column and the tenant, so a
# value copied to another row, column or organization does not open. The secret and the
# token arrive already encrypted with CONNECT_SECRET_KEY, so they carry both layers.
_SEALED = "fk1:"
_MAILBOX_FIELDS = ("client_id", "client_secret_sealed", "refresh_token_sealed")


def _mailbox_place(column: str, tenant_id: UUID) -> bytes:
    return place("sales_mailboxes", column, tenant_id)


def _mailbox(row: SalesMailboxRow, opened: dict[str, str]) -> StoredMailbox:
    return StoredMailbox(
        tenant_id=row.tenant_id,
        client_id=opened["client_id"],
        client_secret_sealed=opened["client_secret_sealed"],
        refresh_token_sealed=opened["refresh_token_sealed"],
        address=row.address,
        state=cast(MailboxState, row.state),
        pending_hash=row.pending_hash,
        pending_expires=row.pending_expires,
        connected_at=row.connected_at,
        can_read=row.can_read,
        replies_checked_at=row.replies_checked_at,
        provider=cast(Provider, row.provider),
        mailbox_type=cast(MailboxType, row.mailbox_type),
        connected_user=row.connected_user,
        personal=row.personal,
        wants_read=row.wants_read,
    )


class SqlMailboxStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _seal(self, tenant_id: UUID, column: str, value: str) -> str:
        if not value:
            return ""
        cipher = await field_cipher(self._session)
        sealed = cipher.seal(value, _mailbox_place(column, tenant_id))
        return _SEALED + base64.b64encode(sealed).decode("ascii")

    async def _open(self, tenant_id: UUID, column: str, stored: str) -> str:
        if not stored.startswith(_SEALED):
            return stored  # saved before field encryption; resealed by get()
        cipher = await field_cipher(self._session)
        sealed = base64.b64decode(stored[len(_SEALED) :])
        return cipher.open(sealed, _mailbox_place(column, tenant_id))

    async def get(self, tenant_id: UUID) -> StoredMailbox | None:
        row = await self._session.scalar(
            select(SalesMailboxRow)
            .where(SalesMailboxRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        if row is None:
            return None
        stored = {column: cast(str, getattr(row, column)) for column in _MAILBOX_FIELDS}
        opened = {
            column: await self._open(tenant_id, column, value) for column, value in stored.items()
        }
        legacy = {
            column: await self._seal(tenant_id, column, opened[column])
            for column, value in stored.items()
            if value and not value.startswith(_SEALED)
        }
        if legacy:
            await self._update(tenant_id, **legacy)
        return _mailbox(row, opened)

    async def save_app(
        self, tenant_id: UUID, *, client_id: str, client_secret_sealed: str, now: datetime
    ) -> None:
        values = {
            "client_id": await self._seal(tenant_id, "client_id", client_id),
            "client_secret_sealed": await self._seal(
                tenant_id, "client_secret_sealed", client_secret_sealed
            ),
            # Saving a client forgets the sign-in that belonged to the old one.
            "refresh_token_sealed": "",
            "address": "",
            "state": "app_saved",
            "pending_hash": "",
            "pending_expires": None,
            "connected_at": None,
            "updated_at": now,
            "provider": "google",
            "mailbox_type": "own",
            "connected_user": "",
            "personal": False,
            "wants_read": True,
            "can_read": False,
        }
        await self._session.execute(
            insert(SalesMailboxRow)
            .values(tenant_id=tenant_id, **values)
            .on_conflict_do_update(index_elements=[SalesMailboxRow.tenant_id], set_=values)
        )

    async def _update(self, tenant_id: UUID, **values: object) -> None:
        await self._session.execute(
            update(SalesMailboxRow).where(SalesMailboxRow.tenant_id == tenant_id).values(**values)
        )

    async def begin_connect(
        self, tenant_id: UUID, *, pending_hash: str, expires: datetime, now: datetime
    ) -> None:
        await self._update(
            tenant_id, pending_hash=pending_hash, pending_expires=expires, updated_at=now
        )

    async def clear_pending(self, tenant_id: UUID) -> None:
        await self._update(tenant_id, pending_hash="", pending_expires=None)

    async def begin_microsoft(
        self,
        tenant_id: UUID,
        *,
        mailbox_type: MailboxType,
        address: str,
        wants_read: bool,
        pending_hash: str,
        expires: datetime,
        now: datetime,
    ) -> None:
        pending = {
            "pending_hash": pending_hash,
            "pending_expires": expires,
            "wants_read": wants_read,
            "updated_at": now,
        }
        fresh = {
            "provider": "microsoft",
            "client_id": "",
            "client_secret_sealed": "",
            "refresh_token_sealed": "",
            "address": address,
            "mailbox_type": mailbox_type,
            "connected_user": "",
            "personal": False,
            "can_read": False,
            "state": "app_saved",
            "connected_at": None,
            "replies_checked_at": None,
        }
        current = await self.get(tenant_id)
        if current is not None and current.provider == "microsoft":
            # Keep the working sign-in until the new one finishes; only what was asked
            # for changes now.
            await self._update(
                tenant_id, mailbox_type=mailbox_type, address=address or current.address, **pending
            )
            return
        values = {**fresh, **pending}
        await self._session.execute(
            insert(SalesMailboxRow)
            .values(tenant_id=tenant_id, **values)
            .on_conflict_do_update(index_elements=[SalesMailboxRow.tenant_id], set_=values)
        )

    async def complete_connect(
        self,
        tenant_id: UUID,
        *,
        refresh_token_sealed: str,
        address: str,
        can_read: bool,
        now: datetime,
        connected_user: str = "",
        personal: bool = False,
        state: MailboxState = "connected",
    ) -> None:
        await self._update(
            tenant_id,
            refresh_token_sealed=await self._seal(
                tenant_id, "refresh_token_sealed", refresh_token_sealed
            ),
            address=address,
            can_read=can_read,
            replies_checked_at=None,
            state=state,
            connected_user=connected_user,
            personal=personal,
            pending_hash="",
            pending_expires=None,
            connected_at=now,
            updated_at=now,
        )

    async def mark_needs_reconnect(self, tenant_id: UUID, *, now: datetime) -> None:
        await self._update(tenant_id, state="needs_reconnect", updated_at=now)

    async def save_refresh(self, tenant_id: UUID, refresh_token_sealed: str) -> None:
        await self._update(
            tenant_id,
            refresh_token_sealed=await self._seal(
                tenant_id, "refresh_token_sealed", refresh_token_sealed
            ),
        )

    async def set_state(self, tenant_id: UUID, state: MailboxState, *, now: datetime) -> None:
        await self._update(tenant_id, state=state, updated_at=now)

    async def set_can_read(self, tenant_id: UUID, value: bool, *, now: datetime) -> None:
        await self._update(tenant_id, can_read=value, updated_at=now)

    async def set_replies_checked(self, tenant_id: UUID, at: datetime) -> None:
        await self._update(tenant_id, replies_checked_at=at)

    async def readable_tenants(self) -> list[UUID]:
        rows = await self._session.scalars(
            select(SalesMailboxRow.tenant_id).where(
                SalesMailboxRow.state == "connected", SalesMailboxRow.can_read.is_(True)
            )
        )
        return list(rows)

    async def delete(self, tenant_id: UUID) -> None:
        await self._session.execute(
            delete(SalesMailboxRow).where(SalesMailboxRow.tenant_id == tenant_id)
        )


def _send(row: SalesSendRow) -> Send:
    return Send(
        id=row.id,
        tenant_id=row.tenant_id,
        lead_id=row.lead_id,
        touch=row.touch,
        to_address=row.to_address,
        subject=row.subject,
        status=cast(SendStatus, row.status),
        is_test=row.is_test,
        provider_message_id=row.provider_message_id,
        error=row.error,
        created_at=row.created_at,
        finished_at=row.finished_at,
        thread_id=row.thread_id,
        template_id=row.template_id,
        header_id=row.header_id,
        campaign_id=row.campaign_id,
        enrolment_id=row.enrolment_id,
        step=row.step,
        rfc_id=row.rfc_id,
        mailbox_id=row.mailbox_id,
        variant=row.variant,
    )


def send_of(row: SalesSendRow) -> Send:
    """A send row as the domain sees it."""
    return _send(row)


def _tries(row: SalesSendTriesRow) -> Tries:
    return Tries(
        tenant_id=row.tenant_id,
        lead_id=row.lead_id,
        touch=row.touch,
        tries=row.tries,
        last_error=row.last_error,
        next_try_at=row.next_try_at,
        stopped=row.stopped,
    )


def _may_try(touch: int, now: datetime | None) -> ColumnElement[bool]:
    """True for a lead Sam still tries for this step: it has not stopped trying, and, when
    `now` is given, the wait after the last failed try is over."""
    held: ColumnElement[bool] = SalesSendTriesRow.stopped.is_(True)
    if now is not None:
        held = or_(held, SalesSendTriesRow.next_try_at > now)
    return ~(
        select(SalesSendTriesRow.lead_id)
        .where(
            SalesSendTriesRow.tenant_id == SalesLeadRow.tenant_id,
            SalesSendTriesRow.lead_id == SalesLeadRow.id,
            SalesSendTriesRow.touch == touch,
            held,
        )
        .exists()
    )


def _not_in_a_campaign() -> ColumnElement[bool]:
    """True for a lead in no campaign at all. Campaigns own their people: the default
    sequence never writes to someone staged, held or running in one. With no campaigns
    this is always true, so organizations that never use them send exactly as before."""
    return ~(
        select(SalesEnrolmentRow.id)
        .where(
            SalesEnrolmentRow.tenant_id == SalesLeadRow.tenant_id,
            SalesEnrolmentRow.lead_id == SalesLeadRow.id,
        )
        .exists()
    )


def _not_blocked() -> ColumnElement[bool]:
    """True unless the lead's organization or email domain is marked do not contact
    (t_0064). With nothing marked this is always true, so sending is as before."""
    org = (
        select(SalesOrgRow.id)
        .where(SalesOrgRow.id == SalesLeadRow.org_id, SalesOrgRow.do_not_contact.is_(True))
        .exists()
    )
    domain = (
        select(SalesDomainBlockRow.domain)
        .where(
            SalesDomainBlockRow.tenant_id == SalesLeadRow.tenant_id,
            SalesDomainBlockRow.domain == func.split_part(SalesLeadRow.email, "@", 2),
        )
        .exists()
    )
    return and_(~org, ~domain)


def _no_real_email(touch: int) -> ColumnElement[bool]:
    """True for a lead that has no real email for this step which is sent or may have gone."""
    return ~(
        select(SalesSendRow.id)
        .where(
            SalesSendRow.tenant_id == SalesLeadRow.tenant_id,
            SalesSendRow.lead_id == SalesLeadRow.id,
            SalesSendRow.touch == touch,
            SalesSendRow.is_test.is_(False),
            SalesSendRow.status != "failed",
        )
        .exists()
    )


class SqlSendStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def begin(self, send: Send) -> bool:
        inserted = (
            await self._session.execute(
                insert(SalesSendRow)
                .values(
                    id=send.id,
                    tenant_id=send.tenant_id,
                    lead_id=send.lead_id,
                    touch=send.touch,
                    to_address=send.to_address,
                    subject=send.subject,
                    status=send.status,
                    is_test=send.is_test,
                    provider_message_id="",
                    error="",
                    created_at=send.created_at,
                    finished_at=None,
                    thread_id="",
                    template_id=send.template_id,
                    header_id=send.header_id,
                    campaign_id=send.campaign_id,
                    enrolment_id=send.enrolment_id,
                    step=send.step,
                    rfc_id=send.rfc_id,
                    mailbox_id=send.mailbox_id,
                    variant=send.variant,
                )
                # The database allows one real first email per lead. A second try inserts
                # nothing and returns no row. `rowcount` cannot be trusted here: this driver
                # reports -1, which reads as "inserted".
                .on_conflict_do_nothing()
                .returning(SalesSendRow.id)
            )
        ).first()
        return inserted is not None

    async def finish(
        self,
        send_id: UUID,
        *,
        status: SendStatus,
        message_id: str,
        error: str,
        now: datetime,
        thread_id: str = "",
    ) -> None:
        await self._session.execute(
            update(SalesSendRow)
            .where(SalesSendRow.id == send_id)
            .values(
                status=status,
                provider_message_id=message_id,
                thread_id=thread_id,
                error=error[:500],
                finished_at=now,
            )
        )

    async def real_between(self, tenant_id: UUID, start: datetime, end: datetime) -> int:
        statement = (
            select(func.count())
            .select_from(SalesSendRow)
            .where(
                SalesSendRow.tenant_id == tenant_id,
                SalesSendRow.is_test.is_(False),
                SalesSendRow.status.in_(("sending", "sent", "unknown")),
                SalesSendRow.created_at >= start,
                SalesSendRow.created_at < end,
            )
        )
        return int(await self._session.scalar(statement) or 0)

    async def real_from(
        self, tenant_id: UUID, start: datetime, end: datetime, mailbox_id: UUID | None
    ) -> int:
        statement = (
            select(func.count())
            .select_from(SalesSendRow)
            .where(
                SalesSendRow.tenant_id == tenant_id,
                SalesSendRow.is_test.is_(False),
                SalesSendRow.status.in_(("sending", "sent", "unknown")),
                SalesSendRow.created_at >= start,
                SalesSendRow.created_at < end,
                SalesSendRow.mailbox_id.is_(None)
                if mailbox_id is None
                else SalesSendRow.mailbox_id == mailbox_id,
            )
        )
        return int(await self._session.scalar(statement) or 0)

    @staticmethod
    def _audience(
        tenant_id: UUID,
        group_id: UUID | None,
        lead_ids: list[UUID] | None,
        now: datetime | None,
    ) -> list[ColumnElement[bool]]:
        found: list[ColumnElement[bool]] = [
            SalesLeadRow.tenant_id == tenant_id,
            SalesLeadRow.status == "active",
            SalesLeadRow.email != "",
            _no_real_email(1),
            _may_try(1, now),
            _not_in_a_campaign(),
            SalesLeadRow.backup_of.is_(None),
            _not_blocked(),
        ]
        if group_id is not None:
            found.append(
                select(SalesGroupMemberRow.lead_id)
                .where(
                    SalesGroupMemberRow.group_id == group_id,
                    SalesGroupMemberRow.lead_id == SalesLeadRow.id,
                )
                .exists()
            )
        if lead_ids is not None:
            found.append(SalesLeadRow.id.in_(lead_ids))
        return found

    async def unsent_leads(
        self,
        tenant_id: UUID,
        *,
        limit: int,
        group_id: UUID | None = None,
        lead_ids: list[UUID] | None = None,
        now: datetime | None = None,
    ) -> list[Lead]:
        rows = await self._session.scalars(
            select(SalesLeadRow)
            .where(*self._audience(tenant_id, group_id, lead_ids, now))
            .order_by(SalesLeadRow.created_at, SalesLeadRow.email)
            .limit(limit)
            .execution_options(populate_existing=True)
        )
        return [_lead(row) for row in rows]

    async def count_unsent(
        self,
        tenant_id: UUID,
        *,
        group_id: UUID | None = None,
        lead_ids: list[UUID] | None = None,
        now: datetime | None = None,
    ) -> int:
        statement = (
            select(func.count())
            .select_from(SalesLeadRow)
            .where(*self._audience(tenant_id, group_id, lead_ids, now))
        )
        return int(await self._session.scalar(statement) or 0)

    @staticmethod
    def _previous_went(touch: int, sent_before: datetime) -> ColumnElement[bool]:
        return (
            select(SalesSendRow.id)
            .where(
                SalesSendRow.tenant_id == SalesLeadRow.tenant_id,
                SalesSendRow.lead_id == SalesLeadRow.id,
                SalesSendRow.touch == touch - 1,
                SalesSendRow.is_test.is_(False),
                SalesSendRow.status == "sent",
                SalesSendRow.created_at <= sent_before,
            )
            .exists()
        )

    def _due(
        self, tenant_id: UUID, touch: int, sent_before: datetime, now: datetime | None
    ) -> list[ColumnElement[bool]]:
        return [
            SalesLeadRow.tenant_id == tenant_id,
            SalesLeadRow.status == "active",
            SalesLeadRow.email != "",
            self._previous_went(touch, sent_before),
            _no_real_email(touch),
            _may_try(touch, now),
            _not_in_a_campaign(),
            _not_blocked(),
        ]

    async def due_follow_ups(
        self,
        tenant_id: UUID,
        touch: int,
        *,
        sent_before: datetime,
        limit: int,
        now: datetime | None = None,
    ) -> list[Lead]:
        rows = await self._session.scalars(
            select(SalesLeadRow)
            .where(*self._due(tenant_id, touch, sent_before, now))
            .order_by(SalesLeadRow.created_at, SalesLeadRow.email)
            .limit(limit)
            .execution_options(populate_existing=True)
        )
        return [_lead(row) for row in rows]

    async def count_due_follow_ups(
        self, tenant_id: UUID, touch: int, *, sent_before: datetime, now: datetime | None = None
    ) -> int:
        statement = (
            select(func.count())
            .select_from(SalesLeadRow)
            .where(*self._due(tenant_id, touch, sent_before, now))
        )
        return int(await self._session.scalar(statement) or 0)

    # Stuck sends

    async def mark_unknown(self, tenant_id: UUID, *, started_before: datetime) -> int:
        marked = await self._session.scalars(
            update(SalesSendRow)
            .where(
                SalesSendRow.tenant_id == tenant_id,
                SalesSendRow.status == "sending",
                SalesSendRow.created_at < started_before,
            )
            .values(status="unknown", checked_at=None)
            .returning(SalesSendRow.id)
        )
        return len(list(marked))

    async def unknown(
        self, tenant_id: UUID, *, checked_before: datetime, limit: int
    ) -> builtins.list[Send]:
        rows = await self._session.scalars(
            select(SalesSendRow)
            .where(
                SalesSendRow.tenant_id == tenant_id,
                SalesSendRow.status == "unknown",
                or_(
                    SalesSendRow.checked_at.is_(None),
                    SalesSendRow.checked_at < checked_before,
                ),
            )
            .order_by(SalesSendRow.created_at, SalesSendRow.id)
            .limit(limit)
            .execution_options(populate_existing=True)
        )
        return [_send(row) for row in rows]

    async def mark_checked(self, send_id: UUID, *, now: datetime) -> None:
        await self._session.execute(
            update(SalesSendRow)
            .where(SalesSendRow.id == send_id, SalesSendRow.status == "unknown")
            .values(checked_at=now)
        )

    async def resolve(
        self,
        send_id: UUID,
        *,
        status: SendStatus,
        message_id: str,
        thread_id: str,
        error: str,
        finished_at: datetime,
    ) -> bool:
        settled = await self._session.scalars(
            update(SalesSendRow)
            .where(SalesSendRow.id == send_id, SalesSendRow.status == "unknown")
            .values(
                status=status,
                provider_message_id=message_id,
                thread_id=thread_id,
                error=error[:500],
                finished_at=finished_at,
            )
            .returning(SalesSendRow.id)
        )
        return settled.first() is not None

    # Failed tries

    async def tries(self, tenant_id: UUID, lead_id: UUID, touch: int) -> Tries | None:
        row = await self._session.scalar(
            select(SalesSendTriesRow)
            .where(
                SalesSendTriesRow.tenant_id == tenant_id,
                SalesSendTriesRow.lead_id == lead_id,
                SalesSendTriesRow.touch == touch,
            )
            .execution_options(populate_existing=True)
        )
        return None if row is None else _tries(row)

    async def save_tries(self, tries: Tries, *, now: datetime) -> None:
        values = {
            "tries": tries.tries,
            "last_error": tries.last_error[:500],
            "next_try_at": tries.next_try_at,
            "stopped": tries.stopped,
            "updated_at": now,
        }
        await self._session.execute(
            insert(SalesSendTriesRow)
            .values(tenant_id=tries.tenant_id, lead_id=tries.lead_id, touch=tries.touch, **values)
            .on_conflict_do_update(
                index_elements=[
                    SalesSendTriesRow.tenant_id,
                    SalesSendTriesRow.lead_id,
                    SalesSendTriesRow.touch,
                ],
                set_=values,
            )
        )

    async def stopped_reasons(
        self, tenant_id: UUID, lead_ids: builtins.list[UUID]
    ) -> dict[UUID, str]:
        if not lead_ids:
            return {}
        rows = await self._session.scalars(
            select(SalesSendTriesRow)
            .where(
                SalesSendTriesRow.tenant_id == tenant_id,
                SalesSendTriesRow.lead_id.in_(lead_ids),
                SalesSendTriesRow.stopped.is_(True),
            )
            .order_by(SalesSendTriesRow.touch)
            .execution_options(populate_existing=True)
        )
        found: dict[UUID, str] = {}
        for row in rows:
            found.setdefault(row.lead_id, _tries(row).reason)
        return found

    async def recent(self, tenant_id: UUID, *, limit: int) -> list[Send]:
        rows = await self._session.scalars(
            select(SalesSendRow)
            .where(SalesSendRow.tenant_id == tenant_id)
            .order_by(SalesSendRow.created_at.desc(), SalesSendRow.id)
            .limit(limit)
            .execution_options(populate_existing=True)
        )
        return [_send(row) for row in rows]

    async def get(self, tenant_id: UUID, send_id: UUID) -> Send | None:
        row = await self._session.scalar(
            select(SalesSendRow)
            .where(SalesSendRow.tenant_id == tenant_id, SalesSendRow.id == send_id)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _send(row)

    async def by_thread(self, tenant_id: UUID, thread_id: str) -> Send | None:
        if not thread_id:
            return None
        row = await self._session.scalar(
            select(SalesSendRow)
            .where(
                SalesSendRow.tenant_id == tenant_id,
                SalesSendRow.thread_id == thread_id,
                SalesSendRow.status == "sent",
                SalesSendRow.lead_id.is_not(None),
            )
            .order_by(SalesSendRow.created_at)
            .limit(1)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _send(row)

    async def has_message(self, tenant_id: UUID, message_id: str) -> bool:
        if not message_id:
            return False
        found = await self._session.scalar(
            select(func.count())
            .select_from(SalesSendRow)
            .where(
                SalesSendRow.tenant_id == tenant_id,
                SalesSendRow.provider_message_id == message_id,
            )
        )
        return bool(found)

    async def first_sent_at(self, tenant_id: UUID) -> datetime | None:
        return await self._session.scalar(
            select(func.min(SalesSendRow.created_at)).where(
                SalesSendRow.tenant_id == tenant_id,
                SalesSendRow.status == "sent",
            )
        )


def _reply(row: SalesReplyRow, lead: SalesLeadRow | None = None) -> Reply:
    name = "" if lead is None else f"{lead.first_name} {lead.last_name}".strip()
    return Reply(
        id=row.id,
        tenant_id=row.tenant_id,
        lead_id=row.lead_id,
        thread_id=row.thread_id,
        message_id=row.message_id,
        from_address=row.from_address,
        subject=row.subject,
        snippet=row.snippet,
        kind=cast(ReplyKind, row.kind),
        received_at=row.received_at,
        created_at=row.created_at,
        lead_email="" if lead is None else lead.email,
        lead_name=name,
        is_test=row.is_test,
        header_id=row.header_id,
        mailbox_id=row.mailbox_id,
    )


class SqlReplyStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, reply: Reply) -> bool:
        inserted = (
            await self._session.execute(
                insert(SalesReplyRow)
                .values(
                    id=reply.id,
                    tenant_id=reply.tenant_id,
                    lead_id=reply.lead_id,
                    thread_id=reply.thread_id,
                    message_id=reply.message_id,
                    from_address=reply.from_address,
                    subject=reply.subject,
                    snippet=reply.snippet,
                    kind=reply.kind,
                    received_at=reply.received_at,
                    created_at=reply.created_at,
                    is_test=reply.is_test,
                    header_id=reply.header_id[:300],
                    mailbox_id=reply.mailbox_id,
                )
                # One row per message, so looking at the inbox twice never counts a reply twice.
                .on_conflict_do_nothing()
                .returning(SalesReplyRow.id)
            )
        ).first()
        return inserted is not None

    async def list(self, tenant_id: UUID, *, kind: str | None, limit: int) -> list[Reply]:
        statement = (
            select(SalesReplyRow, SalesLeadRow)
            .join(SalesLeadRow, SalesLeadRow.id == SalesReplyRow.lead_id)
            .where(SalesReplyRow.tenant_id == tenant_id)
            .order_by(SalesReplyRow.received_at.desc(), SalesReplyRow.id)
            .limit(limit)
            .execution_options(populate_existing=True)
        )
        if kind is not None:
            statement = statement.where(SalesReplyRow.kind == kind)
        return [_reply(row, lead) for row, lead in await self._session.execute(statement)]


_OPEN_HANDOFF = ("new", "accepted", "scheduled")


def _handoff(row: SalesHandoffRow, lead: SalesLeadRow, said: str = "") -> Handoff:
    return Handoff(
        id=row.id,
        tenant_id=row.tenant_id,
        lead_id=row.lead_id,
        reply_id=row.reply_id,
        status=cast(HandoffStatus, row.status),
        meeting_at=row.meeting_at,
        note=row.note,
        created_at=row.created_at,
        updated_at=row.updated_at,
        lead_email=lead.email,
        lead_name=f"{lead.first_name} {lead.last_name}".strip(),
        company=lead.company,
        what_they_said=said,
        reason=row.reason,
        team_replied_at=row.team_replied_at,
        reminded_at=row.reminded_at,
        notified_at=row.notified_at,
        summary=row.summary,
    )


class SqlHandoffStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, handoff: Handoff) -> None:
        await self._session.execute(
            insert(SalesHandoffRow).values(
                id=handoff.id,
                tenant_id=handoff.tenant_id,
                lead_id=handoff.lead_id,
                reply_id=handoff.reply_id,
                status=handoff.status,
                meeting_at=handoff.meeting_at,
                note=handoff.note,
                created_at=handoff.created_at,
                updated_at=handoff.updated_at,
                reason=handoff.reason,
            )
        )

    async def _view(
        self, tenant_id: UUID, *where: ColumnElement[bool], limit: int
    ) -> list[Handoff]:
        rows = await self._session.execute(
            select(SalesHandoffRow, SalesLeadRow, SalesReplyRow.snippet)
            .join(SalesLeadRow, SalesLeadRow.id == SalesHandoffRow.lead_id)
            .outerjoin(SalesReplyRow, SalesReplyRow.id == SalesHandoffRow.reply_id)
            .where(SalesHandoffRow.tenant_id == tenant_id, *where)
            .order_by(SalesHandoffRow.created_at.desc(), SalesHandoffRow.id)
            .limit(limit)
            .execution_options(populate_existing=True)
        )
        return [_handoff(row, lead, said or "") for row, lead, said in rows]

    async def get(self, tenant_id: UUID, handoff_id: UUID) -> Handoff | None:
        found = await self._view(tenant_id, SalesHandoffRow.id == handoff_id, limit=1)
        return found[0] if found else None

    async def list(self, tenant_id: UUID, *, include_returned: bool, limit: int) -> list[Handoff]:
        where: list[ColumnElement[bool]] = []
        if not include_returned:
            where.append(SalesHandoffRow.status != "returned")
        return await self._view(tenant_id, *where, limit=limit)

    async def has_open(self, tenant_id: UUID, lead_id: UUID) -> bool:
        found = await self._session.scalar(
            select(func.count())
            .select_from(SalesHandoffRow)
            .where(
                SalesHandoffRow.tenant_id == tenant_id,
                SalesHandoffRow.lead_id == lead_id,
                SalesHandoffRow.status.in_(_OPEN_HANDOFF),
            )
        )
        return bool(found)

    async def update(
        self,
        tenant_id: UUID,
        handoff_id: UUID,
        *,
        status: HandoffStatus,
        meeting_at: datetime | None,
        now: datetime,
    ) -> None:
        await self._session.execute(
            update(SalesHandoffRow)
            .where(SalesHandoffRow.tenant_id == tenant_id, SalesHandoffRow.id == handoff_id)
            .values(status=status, meeting_at=meeting_at, updated_at=now)
        )

    async def open_for(self, tenant_id: UUID, lead_id: UUID) -> Handoff | None:
        found = await self._view(
            tenant_id,
            SalesHandoffRow.lead_id == lead_id,
            SalesHandoffRow.status.in_(_OPEN_HANDOFF),
            limit=1,
        )
        return found[0] if found else None

    async def waiting(self, tenant_id: UUID, *, created_before: datetime) -> builtins.list[Handoff]:
        return await self._view(
            tenant_id,
            SalesHandoffRow.status == "new",
            SalesHandoffRow.team_replied_at.is_(None),
            SalesHandoffRow.reminded_at.is_(None),
            SalesHandoffRow.created_at <= created_before,
            limit=50,
        )

    async def _set(self, tenant_id: UUID, handoff_id: UUID, **values: object) -> None:
        await self._session.execute(
            update(SalesHandoffRow)
            .where(SalesHandoffRow.tenant_id == tenant_id, SalesHandoffRow.id == handoff_id)
            .values(**values)
        )

    async def set_team_replied(self, tenant_id: UUID, handoff_id: UUID, at: datetime) -> None:
        await self._set(tenant_id, handoff_id, team_replied_at=at)

    async def set_reminded(self, tenant_id: UUID, handoff_id: UUID, at: datetime) -> None:
        await self._set(tenant_id, handoff_id, reminded_at=at)

    async def set_notified(self, tenant_id: UUID, handoff_id: UUID, at: datetime) -> None:
        await self._set(tenant_id, handoff_id, notified_at=at)


class SqlEventStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, event: Event) -> None:
        await self._session.execute(
            insert(SalesEventRow).values(
                id=event.id,
                tenant_id=event.tenant_id,
                send_id=event.send_id,
                lead_id=event.lead_id,
                kind=event.kind,
                url=event.url,
                likely_scanner=event.likely_scanner,
                created_at=event.created_at,
                is_test=event.is_test,
            )
        )


_AUTOMATIC_REPLIES = ("out_of_office", "auto_reply")


class SqlReportStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    @staticmethod
    def _sends(include_test: bool) -> list[ColumnElement[bool]]:
        found: list[ColumnElement[bool]] = [
            SalesSendRow.tenant_id == SalesLeadRow.tenant_id,
            SalesSendRow.lead_id == SalesLeadRow.id,
            SalesSendRow.status == "sent",
        ]
        if not include_test:
            found.append(SalesSendRow.is_test.is_(False))
        return found

    @staticmethod
    def _events(kind: str, include_scanners: bool, include_test: bool) -> Any:
        found: list[ColumnElement[bool]] = [
            SalesEventRow.tenant_id == SalesLeadRow.tenant_id,
            SalesEventRow.lead_id == SalesLeadRow.id,
            SalesEventRow.kind == kind,
        ]
        if not include_scanners:
            found.append(SalesEventRow.likely_scanner.is_(False))
        if not include_test:
            found.append(SalesEventRow.is_test.is_(False))
        return select(func.count()).select_from(SalesEventRow).where(*found).scalar_subquery()

    def _filters(
        self,
        tenant_id: UUID,
        *,
        query: str,
        since: datetime | None,
        until: datetime | None,
        include_test: bool,
    ) -> list[ColumnElement[bool]]:
        last = (
            select(func.max(SalesSendRow.created_at))
            .where(*self._sends(include_test))
            .scalar_subquery()
        )
        filters: list[ColumnElement[bool]] = [
            SalesLeadRow.tenant_id == tenant_id,
            last.is_not(None),
        ]
        if since is not None:
            filters.append(last >= since)
        if until is not None:
            filters.append(last < until)
        if query:
            escaped = query.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            like = f"%{escaped}%"
            filters.append(
                or_(
                    SalesLeadRow.email.like(like, escape="\\"),
                    func.lower(SalesLeadRow.first_name).like(like, escape="\\"),
                    func.lower(SalesLeadRow.last_name).like(like, escape="\\"),
                    func.lower(SalesLeadRow.company).like(like, escape="\\"),
                    func.lower(sql_cast(SalesLeadRow.custom_fields, SqlText)).like(
                        like, escape="\\"
                    ),
                )
            )
        return filters

    async def contacts(
        self,
        tenant_id: UUID,
        *,
        query: str,
        since: datetime | None,
        until: datetime | None,
        include_test: bool,
        include_scanners: bool,
        limit: int,
        offset: int,
    ) -> list[ReportRow]:
        sent = (
            select(func.count()).select_from(SalesSendRow).where(*self._sends(include_test))
        ).scalar_subquery()
        last = (
            select(func.max(SalesSendRow.created_at))
            .where(*self._sends(include_test))
            .scalar_subquery()
        )
        reply = (
            select(SalesReplyRow.kind)
            .where(
                SalesReplyRow.tenant_id == SalesLeadRow.tenant_id,
                SalesReplyRow.lead_id == SalesLeadRow.id,
                SalesReplyRow.kind.not_in(_AUTOMATIC_REPLIES),
                *(() if include_test else (SalesReplyRow.is_test.is_(False),)),
            )
            .order_by(SalesReplyRow.received_at.desc())
            .limit(1)
            .scalar_subquery()
        )
        converted = (
            select(func.count())
            .select_from(SalesHandoffRow)
            .where(
                SalesHandoffRow.tenant_id == SalesLeadRow.tenant_id,
                SalesHandoffRow.lead_id == SalesLeadRow.id,
                SalesHandoffRow.status.in_(("scheduled", "won")),
            )
            .scalar_subquery()
        )
        rows = await self._session.execute(
            select(
                SalesLeadRow.id,
                SalesLeadRow.email,
                SalesLeadRow.first_name,
                SalesLeadRow.last_name,
                SalesLeadRow.company,
                SalesLeadRow.status,
                sent.label("sent"),
                last.label("last"),
                self._events("open", include_scanners, include_test).label("opens"),
                self._events("click", include_scanners, include_test).label("clicks"),
                reply.label("reply"),
                converted.label("converted"),
            )
            .where(
                *self._filters(
                    tenant_id, query=query, since=since, until=until, include_test=include_test
                )
            )
            .order_by(last.desc(), SalesLeadRow.email)
            .limit(limit)
            .offset(offset)
        )
        return [
            ReportRow(
                lead_id=row.id,
                email=row.email,
                name=f"{row.first_name} {row.last_name}".strip(),
                company=row.company,
                status=row.status,
                emails_sent=int(row.sent or 0),
                last_sent_at=row.last,
                opens=int(row.opens or 0),
                clicks=int(row.clicks or 0),
                reply=row.reply or "",
                converted=bool(row.converted),
            )
            for row in rows
        ]

    async def count_contacts(
        self,
        tenant_id: UUID,
        *,
        query: str,
        since: datetime | None,
        until: datetime | None,
        include_test: bool,
    ) -> int:
        statement = (
            select(func.count())
            .select_from(SalesLeadRow)
            .where(
                *self._filters(
                    tenant_id, query=query, since=since, until=until, include_test=include_test
                )
            )
        )
        return int(await self._session.scalar(statement) or 0)

    async def week(
        self, tenant_id: UUID, start: datetime, end: datetime
    ) -> tuple[WeekNumbers, builtins.list[EmailStats], dict[str, int]]:
        async def count(table: Any, *where: ColumnElement[bool]) -> int:
            return int(
                await self._session.scalar(
                    select(func.count())
                    .select_from(table)
                    .where(table.tenant_id == tenant_id, *where)
                )
                or 0
            )

        totals = await self.totals(tenant_id, start, end, include_scanners=False)
        real = (
            SalesSendRow.is_test.is_(False),
            SalesSendRow.status == "sent",
            SalesSendRow.created_at >= start,
            SalesSendRow.created_at < end,
        )
        lead_window = (SalesLeadRow.updated_at >= start, SalesLeadRow.updated_at < end)
        numbers = WeekNumbers(
            sent=totals.sent,
            first_emails=await count(SalesSendRow, *real, SalesSendRow.touch == 1),
            follow_ups=await count(SalesSendRow, *real, SalesSendRow.touch > 1),
            opened=totals.opened,
            clicked=totals.clicked,
            replies=await count(
                SalesReplyRow,
                SalesReplyRow.is_test.is_(False),
                SalesReplyRow.kind.not_in((*_AUTOMATIC_REPLIES, "team")),
                SalesReplyRow.received_at >= start,
                SalesReplyRow.received_at < end,
            ),
            hot=totals.hot,
            failed=totals.failed,
            unsubscribed=await count(
                SalesLeadRow, SalesLeadRow.status == "unsubscribed", *lead_window
            ),
            bounced=await count(SalesLeadRow, SalesLeadRow.status == "bounced", *lead_window),
            new_leads=await count(
                SalesLeadRow, SalesLeadRow.created_at >= start, SalesLeadRow.created_at < end
            ),
            team_replies=await count(
                SalesReplyRow,
                SalesReplyRow.is_test.is_(False),
                SalesReplyRow.kind == "team",
                SalesReplyRow.received_at >= start,
                SalesReplyRow.received_at < end,
            ),
            waiting=await count(
                SalesHandoffRow,
                SalesHandoffRow.status == "new",
                SalesHandoffRow.team_replied_at.is_(None),
            ),
        )
        opened = (
            select(SalesEventRow.id)
            .where(
                SalesEventRow.send_id == SalesSendRow.id,
                SalesEventRow.kind == "open",
                SalesEventRow.likely_scanner.is_(False),
            )
            .exists()
        )
        replied = (
            select(SalesReplyRow.id)
            .where(
                SalesReplyRow.tenant_id == SalesSendRow.tenant_id,
                SalesReplyRow.lead_id == SalesSendRow.lead_id,
                SalesReplyRow.is_test.is_(False),
                SalesReplyRow.kind.not_in((*_AUTOMATIC_REPLIES, "team")),
                SalesReplyRow.received_at >= SalesSendRow.created_at,
            )
            .exists()
        )
        rows = await self._session.execute(
            select(
                SalesTemplateRow.name,
                func.count(),
                func.count().filter(opened),
                func.count().filter(replied),
            )
            .select_from(SalesSendRow)
            .outerjoin(SalesTemplateRow, SalesTemplateRow.id == SalesSendRow.template_id)
            .where(SalesSendRow.tenant_id == tenant_id, *real)
            .group_by(SalesTemplateRow.name)
            .order_by(func.count().desc())
        )
        emails = [
            # Follow-ups are not one of the saved emails, so they have no name.
            EmailStats(
                name=str(name or "Follow-ups"),
                sent=int(sent),
                opened=int(seen),
                replied=int(back),
            )
            for name, sent, seen, back in rows
        ]
        kinds = await self._session.execute(
            select(SalesReplyRow.kind, func.count())
            .where(
                SalesReplyRow.tenant_id == tenant_id,
                SalesReplyRow.is_test.is_(False),
                SalesReplyRow.kind != "team",
                SalesReplyRow.received_at >= start,
                SalesReplyRow.received_at < end,
            )
            .group_by(SalesReplyRow.kind)
        )
        return numbers, emails, {str(kind): int(total) for kind, total in kinds}

    async def totals(
        self,
        tenant_id: UUID,
        start: datetime,
        end: datetime,
        *,
        include_scanners: bool,
        include_test: bool = False,
    ) -> Totals:
        async def count(table: Any, *where: ColumnElement[bool]) -> int:
            return int(
                await self._session.scalar(
                    select(func.count())
                    .select_from(table)
                    .where(table.tenant_id == tenant_id, *where)
                )
                or 0
            )

        def real(table: Any) -> tuple[ColumnElement[bool], ...]:
            return () if include_test else (table.is_test.is_(False),)

        async def visits(kind: str) -> int:
            found: list[ColumnElement[bool]] = [
                SalesEventRow.tenant_id == tenant_id,
                *real(SalesEventRow),
                SalesEventRow.kind == kind,
                SalesEventRow.created_at >= start,
                SalesEventRow.created_at < end,
            ]
            if not include_scanners:
                found.append(SalesEventRow.likely_scanner.is_(False))
            return int(
                await self._session.scalar(
                    select(func.count(func.distinct(SalesEventRow.send_id))).where(*found)
                )
                or 0
            )

        window = (SalesSendRow.created_at >= start, SalesSendRow.created_at < end)
        return Totals(
            sent=await count(
                SalesSendRow,
                *real(SalesSendRow),
                SalesSendRow.status == "sent",
                *window,
            ),
            opened=await visits("open"),
            clicked=await visits("click"),
            replies=await count(
                SalesReplyRow,
                *real(SalesReplyRow),
                SalesReplyRow.kind.not_in(_AUTOMATIC_REPLIES),
                SalesReplyRow.received_at >= start,
                SalesReplyRow.received_at < end,
            ),
            hot=await count(
                SalesHandoffRow,
                SalesHandoffRow.created_at >= start,
                SalesHandoffRow.created_at < end,
            ),
            failed=await count(
                SalesSendRow,
                *real(SalesSendRow),
                SalesSendRow.status == "failed",
                *window,
            ),
        )


def _fact(row: SalesBrainFactRow) -> Fact:
    return Fact(
        id=row.id,
        tenant_id=row.tenant_id,
        kind=cast(FactKind, row.kind),
        text=row.text,
        source_id=row.source_id,
        pinned=row.pinned,
        created_at=row.created_at,
    )


class SqlBrainStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def facts(self, tenant_id: UUID) -> list[Fact]:
        rows = await self._session.scalars(
            select(SalesBrainFactRow)
            .where(SalesBrainFactRow.tenant_id == tenant_id)
            .order_by(SalesBrainFactRow.created_at, SalesBrainFactRow.id)
            .execution_options(populate_existing=True)
        )
        return [_fact(row) for row in rows]

    async def get(self, tenant_id: UUID, fact_id: UUID) -> Fact | None:
        row = await self._session.scalar(
            select(SalesBrainFactRow)
            .where(SalesBrainFactRow.tenant_id == tenant_id, SalesBrainFactRow.id == fact_id)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _fact(row)

    async def add_facts(self, facts: list[Fact]) -> None:
        if not facts:
            return
        await self._session.execute(
            insert(SalesBrainFactRow)
            .values(
                [
                    {
                        "id": fact.id,
                        "tenant_id": fact.tenant_id,
                        "kind": fact.kind,
                        "text": fact.text,
                        "source_id": fact.source_id,
                        "pinned": fact.pinned,
                        "created_at": fact.created_at,
                        "updated_at": fact.created_at,
                    }
                    for fact in facts
                ]
            )
            # The same fact, in any case, is stored once.
            .on_conflict_do_nothing()
        )

    async def update_fact(
        self,
        tenant_id: UUID,
        fact_id: UUID,
        *,
        kind: FactKind,
        text: str,
        pinned: bool,
        now: datetime,
    ) -> None:
        await self._session.execute(
            update(SalesBrainFactRow)
            .where(SalesBrainFactRow.tenant_id == tenant_id, SalesBrainFactRow.id == fact_id)
            .values(kind=kind, text=text, pinned=pinned, updated_at=now)
        )

    async def delete_fact(self, tenant_id: UUID, fact_id: UUID) -> None:
        await self._session.execute(
            delete(SalesBrainFactRow).where(
                SalesBrainFactRow.tenant_id == tenant_id, SalesBrainFactRow.id == fact_id
            )
        )

    async def sources(self, tenant_id: UUID) -> list[Source]:
        rows = await self._session.scalars(
            select(SalesBrainSourceRow)
            .where(SalesBrainSourceRow.tenant_id == tenant_id)
            .order_by(SalesBrainSourceRow.created_at.desc())
            .execution_options(populate_existing=True)
        )
        return [
            Source(
                id=row.id,
                tenant_id=row.tenant_id,
                kind=cast(SourceKind, row.kind),
                label=row.label,
                created_at=row.created_at,
            )
            for row in rows
        ]

    async def add_source(self, source: Source) -> None:
        await self._session.execute(
            insert(SalesBrainSourceRow).values(
                id=source.id,
                tenant_id=source.tenant_id,
                kind=source.kind,
                label=source.label,
                created_at=source.created_at,
            )
        )

    async def delete_source(self, tenant_id: UUID, source_id: UUID) -> None:
        # The facts go with it: the database cascades from the source.
        await self._session.execute(
            delete(SalesBrainSourceRow).where(
                SalesBrainSourceRow.tenant_id == tenant_id, SalesBrainSourceRow.id == source_id
            )
        )


class SqlStyleStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID) -> str:
        found = await self._session.scalar(
            select(SalesStyleRow.rules)
            .where(SalesStyleRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return found or ""

    async def save(self, tenant_id: UUID, rules: str, *, now: datetime) -> None:
        values = {"rules": rules, "updated_at": now}
        await self._session.execute(
            insert(SalesStyleRow)
            .values(tenant_id=tenant_id, **values)
            .on_conflict_do_update(index_elements=[SalesStyleRow.tenant_id], set_=values)
        )


class SqlUsageStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def use(self, tenant_id: UUID, period: str, kind: str, limit: int) -> bool:
        # One statement, so two requests at once cannot both take the last use.
        took = (
            await self._session.execute(
                insert(SalesAiUsageRow)
                .values(tenant_id=tenant_id, period=period, kind=kind, uses=1)
                .on_conflict_do_update(
                    index_elements=[
                        SalesAiUsageRow.tenant_id,
                        SalesAiUsageRow.period,
                        SalesAiUsageRow.kind,
                    ],
                    set_={"uses": SalesAiUsageRow.uses + 1},
                    where=SalesAiUsageRow.uses < limit,
                )
                .returning(SalesAiUsageRow.uses)
            )
        ).first()
        return took is not None

    async def refund(self, tenant_id: UUID, period: str, kind: str) -> None:
        await self._session.execute(
            update(SalesAiUsageRow)
            .where(
                SalesAiUsageRow.tenant_id == tenant_id,
                SalesAiUsageRow.period == period,
                SalesAiUsageRow.kind == kind,
                SalesAiUsageRow.uses > 0,
            )
            .values(uses=SalesAiUsageRow.uses - 1)
        )

    async def count(self, tenant_id: UUID, period: str, kind: str) -> int:
        found = await self._session.scalar(
            select(SalesAiUsageRow.uses)
            .where(
                SalesAiUsageRow.tenant_id == tenant_id,
                SalesAiUsageRow.period == period,
                SalesAiUsageRow.kind == kind,
            )
            .execution_options(populate_existing=True)
        )
        return int(found or 0)


def _crawl(row: SalesBrainCrawlRow) -> Crawl:
    return Crawl(
        id=row.id,
        tenant_id=row.tenant_id,
        url=row.url,
        status=cast(CrawlStatus, row.status),
        pages_found=row.pages_found,
        pages_read=row.pages_read,
        facts_added=row.facts_added,
        error=row.error,
        created_at=row.created_at,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )


# A queued read nobody started within this long is given up on.
_STUCK = timedelta(hours=1)
# A running read that has not said it is alive for this long was cut off (the process
# stopped).
_SILENT = timedelta(minutes=15)


class SqlCrawlStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, crawl: Crawl) -> None:
        await self._session.execute(
            insert(SalesBrainCrawlRow).values(
                id=crawl.id,
                tenant_id=crawl.tenant_id,
                url=crawl.url,
                status=crawl.status,
                pages_found=0,
                pages_read=0,
                facts_added=0,
                error="",
                created_at=crawl.created_at,
            )
        )

    async def get(self, tenant_id: UUID, crawl_id: UUID) -> Crawl | None:
        row = await self._session.scalar(
            select(SalesBrainCrawlRow)
            .where(SalesBrainCrawlRow.tenant_id == tenant_id, SalesBrainCrawlRow.id == crawl_id)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _crawl(row)

    async def active(self, tenant_id: UUID) -> Crawl | None:
        cutoff = utcnow() - _STUCK
        row = await self._session.scalar(
            select(SalesBrainCrawlRow)
            .where(
                SalesBrainCrawlRow.tenant_id == tenant_id,
                or_(
                    and_(
                        SalesBrainCrawlRow.status == "queued",
                        SalesBrainCrawlRow.created_at >= cutoff,
                    ),
                    and_(
                        SalesBrainCrawlRow.status == "running",
                        func.coalesce(
                            SalesBrainCrawlRow.heartbeat_at,
                            SalesBrainCrawlRow.started_at,
                            SalesBrainCrawlRow.created_at,
                        )
                        >= utcnow() - _SILENT,
                    ),
                ),
            )
            .order_by(SalesBrainCrawlRow.created_at.desc())
            .limit(1)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _crawl(row)

    async def claim(self, tenant_id: UUID, crawl_id: UUID, *, now: datetime) -> bool:
        took = (
            await self._session.execute(
                update(SalesBrainCrawlRow)
                .where(
                    SalesBrainCrawlRow.tenant_id == tenant_id,
                    SalesBrainCrawlRow.id == crawl_id,
                    SalesBrainCrawlRow.status == "queued",
                )
                .values(status="running", started_at=now, heartbeat_at=now)
                .returning(SalesBrainCrawlRow.id)
            )
        ).first()
        return took is not None

    async def progress(
        self, tenant_id: UUID, crawl_id: UUID, *, pages_found: int, pages_read: int
    ) -> None:
        await self._session.execute(
            update(SalesBrainCrawlRow)
            .where(SalesBrainCrawlRow.tenant_id == tenant_id, SalesBrainCrawlRow.id == crawl_id)
            .values(pages_found=pages_found, pages_read=pages_read, heartbeat_at=utcnow())
        )

    async def heartbeat(self, tenant_id: UUID, crawl_id: UUID, *, now: datetime) -> None:
        await self._session.execute(
            update(SalesBrainCrawlRow)
            .where(SalesBrainCrawlRow.tenant_id == tenant_id, SalesBrainCrawlRow.id == crawl_id)
            .values(heartbeat_at=now)
        )

    async def finish(
        self,
        tenant_id: UUID,
        crawl_id: UUID,
        *,
        status: str,
        facts_added: int,
        error: str,
        now: datetime,
    ) -> None:
        await self._session.execute(
            update(SalesBrainCrawlRow)
            .where(SalesBrainCrawlRow.tenant_id == tenant_id, SalesBrainCrawlRow.id == crawl_id)
            .values(status=status, facts_added=facts_added, error=error[:300], finished_at=now)
        )

    async def recent(self, tenant_id: UUID, *, limit: int) -> builtins.list[Crawl]:
        rows = await self._session.scalars(
            select(SalesBrainCrawlRow)
            .where(SalesBrainCrawlRow.tenant_id == tenant_id)
            .order_by(SalesBrainCrawlRow.created_at.desc())
            .limit(limit)
            .execution_options(populate_existing=True)
        )
        return [_crawl(row) for row in rows]

    # For the scheduler, as staff.

    async def waiting(self, *, queued_before: datetime) -> builtins.list[tuple[UUID, UUID]]:
        """Reads that were queued but never started, and reads cut off while running."""
        silent = utcnow() - _SILENT
        await self._session.execute(
            update(SalesBrainCrawlRow)
            .where(
                SalesBrainCrawlRow.status == "running",
                func.coalesce(
                    SalesBrainCrawlRow.heartbeat_at,
                    SalesBrainCrawlRow.started_at,
                    SalesBrainCrawlRow.created_at,
                )
                < silent,
            )
            .values(status="failed", error="The read stopped part way. Start it again.")
        )
        rows = await self._session.execute(
            select(SalesBrainCrawlRow.tenant_id, SalesBrainCrawlRow.id).where(
                SalesBrainCrawlRow.status == "queued",
                SalesBrainCrawlRow.created_at <= queued_before,
            )
        )
        return [(tenant_id, crawl_id) for tenant_id, crawl_id in rows]

    async def due_again(self, *, done_before: datetime) -> builtins.list[tuple[UUID, str]]:
        """Organizations whose last finished read is older than this, with its address."""
        latest = (
            select(
                SalesBrainCrawlRow.tenant_id,
                func.max(SalesBrainCrawlRow.created_at).label("latest"),
            )
            .group_by(SalesBrainCrawlRow.tenant_id)
            .subquery()
        )
        rows = await self._session.execute(
            select(SalesBrainCrawlRow.tenant_id, SalesBrainCrawlRow.url)
            .join(
                latest,
                (latest.c.tenant_id == SalesBrainCrawlRow.tenant_id)
                & (latest.c.latest == SalesBrainCrawlRow.created_at),
            )
            .where(
                SalesBrainCrawlRow.status == "done",
                SalesBrainCrawlRow.finished_at < done_before,
            )
        )
        return [(tenant_id, url) for tenant_id, url in rows]


class SqlPageStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def hash_of(self, tenant_id: UUID, url: str) -> str | None:
        return await self._session.scalar(
            select(SalesBrainPageRow.content_hash).where(
                SalesBrainPageRow.tenant_id == tenant_id, SalesBrainPageRow.url == url
            )
        )

    async def clear(self, tenant_id: UUID) -> None:
        await self._session.execute(
            delete(SalesBrainPageRow).where(SalesBrainPageRow.tenant_id == tenant_id)
        )

    async def save(
        self, tenant_id: UUID, url: str, *, digest: str, title: str, now: datetime
    ) -> None:
        values = {"content_hash": digest, "title": title[:200], "read_at": now}
        await self._session.execute(
            insert(SalesBrainPageRow)
            .values(tenant_id=tenant_id, url=url[:1000], **values)
            .on_conflict_do_update(
                index_elements=[SalesBrainPageRow.tenant_id, SalesBrainPageRow.url], set_=values
            )
        )


class SqlProfileStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, tenant_id: UUID) -> Profile | None:
        text = await self._session.scalar(
            select(SalesBusinessProfileRow.profile)
            .where(SalesBusinessProfileRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return None if text is None else profile_from_json(text)

    async def save(
        self, tenant_id: UUID, profile: Profile, *, source_url: str, now: datetime
    ) -> None:
        values = {"profile": profile_json(profile), "source_url": source_url, "updated_at": now}
        await self._session.execute(
            insert(SalesBusinessProfileRow)
            .values(tenant_id=tenant_id, **values)
            .on_conflict_do_update(index_elements=[SalesBusinessProfileRow.tenant_id], set_=values)
        )


def _weekly(row: SalesReportRow) -> WeeklyReport:
    return from_json(
        row.data,
        report_id=row.id,
        tenant_id=row.tenant_id,
        period_start=row.period_start,
        period_end=row.period_end,
        created_at=row.created_at,
        emailed_at=row.emailed_at,
    )


class SqlArchiveStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, report: WeeklyReport, *, now: datetime) -> bool:
        took = (
            await self._session.execute(
                insert(SalesReportRow)
                .values(
                    id=report.id,
                    tenant_id=report.tenant_id,
                    period_start=report.period_start,
                    period_end=report.period_end,
                    data=to_json(report),
                    created_at=now,
                )
                .on_conflict_do_nothing()
                .returning(SalesReportRow.id)
            )
        ).first()
        return took is not None

    async def get(self, tenant_id: UUID, report_id: UUID) -> WeeklyReport | None:
        row = await self._session.scalar(
            select(SalesReportRow)
            .where(SalesReportRow.tenant_id == tenant_id, SalesReportRow.id == report_id)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _weekly(row)

    async def for_week(self, tenant_id: UUID, start: date) -> WeeklyReport | None:
        row = await self._session.scalar(
            select(SalesReportRow)
            .where(SalesReportRow.tenant_id == tenant_id, SalesReportRow.period_start == start)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _weekly(row)

    async def recent(self, tenant_id: UUID, *, limit: int) -> builtins.list[WeeklyReport]:
        rows = await self._session.scalars(
            select(SalesReportRow)
            .where(SalesReportRow.tenant_id == tenant_id)
            .order_by(SalesReportRow.period_start.desc())
            .limit(limit)
            .execution_options(populate_existing=True)
        )
        return [_weekly(row) for row in rows]

    async def mark_emailed(self, tenant_id: UUID, report_id: UUID, at: datetime) -> None:
        await self._session.execute(
            update(SalesReportRow)
            .where(SalesReportRow.tenant_id == tenant_id, SalesReportRow.id == report_id)
            .values(emailed_at=at)
        )
