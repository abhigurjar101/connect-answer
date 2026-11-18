"""The background pass that lets Sam send by itself.

Every few minutes the scheduler asks which organizations have switched Sam on, and gives
each one a pass. A pass does nothing unless it is inside the sending hours, under the daily
limit and nothing is blocking. Two schedulers running at once cannot send the same email
twice: the database allows one real email per lead for each step.
"""

from __future__ import annotations

from uuid import UUID

import structlog
from sqlalchemy.orm import Session

from connect.hosts.ai import build_writer
from connect.hosts.mail import build_microsoft_mail
from connect.hosts.payments import has_employee
from connect.integrations.email.google import GoogleMailClient
from connect.modules.outreach.api.dependencies import EMPLOYEE_KEY
from connect.modules.outreach.application.hot import HotLeads
from connect.modules.outreach.application.replies import ReplyDesk
from connect.modules.outreach.application.report import SummaryDesk
from connect.modules.outreach.application.sender import SendDesk
from connect.modules.outreach.infrastructure.notifier import OutboxNotifier
from connect.modules.outreach.infrastructure.repository import (
    SqlAgentStore,
    SqlFollowUpStore,
    SqlGroupStore,
    SqlHandoffStore,
    SqlLeadStore,
    SqlMailboxStore,
    SqlReplyStore,
    SqlReportStore,
    SqlSendStore,
    SqlTemplateStore,
)
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.persistence.engine import get_sessionmaker
from connect.platform.security.secrets import build_secret_box
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls

log = structlog.get_logger()


def _paying(session: Session, tenant_id: object) -> bool:
    """Whether the organization is paying for Sam. Billing owns the answer."""
    return has_employee(session, tenant_id, EMPLOYEE_KEY)  # type: ignore[arg-type]


def _as_tenant(session: Session, tenant_id: object) -> None:
    apply_session_context(
        session,
        principal_kind="client",
        tenant_id=tenant_id,  # type: ignore[arg-type]
        tenant_ids=frozenset({tenant_id}),  # type: ignore[arg-type]
    )


def send_outreach(settings: Settings) -> int:
    """Give every running Sam one pass. Returns how many emails went out."""
    secrets = build_secret_box(settings.secret_key if settings.api_public_url_usable else "")
    if secrets is None:
        return 0
    google = GoogleMailClient()
    microsoft = build_microsoft_mail(settings)
    sessions = get_sessionmaker(settings)
    lister = sessions()
    try:
        if not role_enforces_rls(lister):
            log.error("scheduler.rls_bypass")
            lister.rollback()
            return 0
        apply_session_context(
            lister, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        tenants = SqlAgentStore(lister).running_tenants()
        lister.commit()
    except Exception:
        lister.rollback()
        log.exception("outreach.list_failed")
        return 0
    finally:
        lister.close()

    total = 0
    for tenant_id in tenants:
        session = sessions()
        try:
            _as_tenant(session, tenant_id)
            if not _paying(session, tenant_id):
                continue

            def checkpoint(session: Session = session, tenant_id: object = tenant_id) -> None:
                session.commit()
                _as_tenant(session, tenant_id)

            desk = SendDesk(
                agents=SqlAgentStore(session),
                sends=SqlSendStore(session),
                templates=SqlTemplateStore(session),
                mailboxes=SqlMailboxStore(session),
                follow_ups=SqlFollowUpStore(session),
                groups=SqlGroupStore(session),
                google=google,
                microsoft=microsoft,
                secrets=secrets,
                api_public_url=settings.api_public_url,
                checkpoint=checkpoint,
            )
            result = desk.run_automatic(tenant_id)
            session.commit()
            if result is not None:
                total += result.sent
        except Exception:
            # One organization's trouble must not stop the others.
            session.rollback()
            log.exception("outreach.pass_failed", tenant_id=str(tenant_id))
        finally:
            session.close()
    return total


def read_replies(settings: Settings) -> int:
    """Look at every connected mailbox for replies to Sam's emails. A reply stops that
    lead's follow-ups and, if it sounds interested, lands in Hot leads. Returns how many
    new replies were found."""
    secrets = build_secret_box(settings.secret_key if settings.api_public_url_usable else "")
    if secrets is None:
        return 0
    google = GoogleMailClient()
    microsoft = build_microsoft_mail(settings)
    sessions = get_sessionmaker(settings)
    lister = sessions()
    try:
        if not role_enforces_rls(lister):
            log.error("scheduler.rls_bypass")
            lister.rollback()
            return 0
        apply_session_context(
            lister, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        tenants = SqlMailboxStore(lister).readable_tenants()
        lister.commit()
    except Exception:
        lister.rollback()
        log.exception("outreach.readable_failed")
        return 0
    finally:
        lister.close()

    total = 0
    for tenant_id in tenants:
        session = sessions()
        try:
            _as_tenant(session, tenant_id)
            if not _paying(session, tenant_id):
                continue

            def checkpoint(session: Session = session, tenant_id: object = tenant_id) -> None:
                session.commit()
                _as_tenant(session, tenant_id)

            sends = SqlSendStore(session)
            agents = SqlAgentStore(session)
            leads = SqlLeadStore(session)
            handoffs = SqlHandoffStore(session)
            desk = ReplyDesk(
                agents=agents,
                leads=leads,
                sends=sends,
                mailboxes=SqlMailboxStore(session),
                replies=SqlReplyStore(session),
                handoffs=handoffs,
                google=google,
                microsoft=microsoft,
                secrets=secrets,
                checkpoint=checkpoint,
                hot=HotLeads(
                    agents=agents,
                    leads=leads,
                    handoffs=handoffs,
                    notifier=OutboxNotifier(session),
                    app_url=settings.web_base_url,
                ),
            )
            total += desk.check(tenant_id).found
            session.commit()
        except Exception:
            # One organization's trouble must not stop the others.
            session.rollback()
            log.exception("outreach.replies_failed", tenant_id=str(tenant_id))
        finally:
            session.close()
    return total


def send_summaries(settings: Settings) -> int:
    """Send the summary email to each organization that asked for one, once it is due.
    Returns how many went out."""
    secrets = build_secret_box(settings.secret_key if settings.api_public_url_usable else "")
    if secrets is None:
        return 0
    google = GoogleMailClient()
    microsoft = build_microsoft_mail(settings)
    sessions = get_sessionmaker(settings)
    lister = sessions()
    try:
        if not role_enforces_rls(lister):
            log.error("scheduler.rls_bypass")
            lister.rollback()
            return 0
        apply_session_context(
            lister, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        tenants = SqlAgentStore(lister).summary_tenants()
        lister.commit()
    except Exception:
        lister.rollback()
        log.exception("outreach.summary_list_failed")
        return 0
    finally:
        lister.close()

    total = 0
    for tenant_id in tenants:
        session = sessions()
        try:
            _as_tenant(session, tenant_id)
            if not _paying(session, tenant_id):
                continue

            def checkpoint(session: Session = session, tenant_id: object = tenant_id) -> None:
                session.commit()
                _as_tenant(session, tenant_id)

            desk = SummaryDesk(
                agents=SqlAgentStore(session),
                reports=SqlReportStore(session),
                mailboxes=SqlMailboxStore(session),
                google=google,
                microsoft=microsoft,
                secrets=secrets,
                checkpoint=checkpoint,
            )
            total += 1 if desk.send(tenant_id, only_if_due=True) else 0
            session.commit()
        except Exception:
            session.rollback()
            log.exception("outreach.summary_failed", tenant_id=str(tenant_id))
        finally:
            session.close()
    return total


def run_crawls(settings: Settings) -> int:
    """Start website reads that never started, and queue a fresh read of each site once a
    month so the Brain keeps up. Returns how many reads ran."""
    from datetime import timedelta

    from connect.integrations.web.pages import SafePageReader
    from connect.modules.outreach.application.crawler import CrawlDesk
    from connect.modules.outreach.domain.crawl import RECRAWL_DAYS
    from connect.modules.outreach.infrastructure.repository import (
        SqlBrainStore,
        SqlCrawlStore,
        SqlPageStore,
        SqlProfileStore,
        SqlUsageStore,
    )

    sessions = get_sessionmaker(settings)
    lister = sessions()
    now = utcnow()
    try:
        if not role_enforces_rls(lister):
            log.error("scheduler.rls_bypass")
            lister.rollback()
            return 0
        apply_session_context(
            lister, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        store = SqlCrawlStore(lister)
        waiting = store.waiting(queued_before=now - timedelta(minutes=2))
        again = store.due_again(done_before=now - timedelta(days=RECRAWL_DAYS))
        lister.commit()
    except Exception:
        lister.rollback()
        log.exception("outreach.crawl_list_failed")
        return 0
    finally:
        lister.close()

    writer = build_writer(settings)
    pages = SafePageReader()
    ran = 0
    jobs: list[tuple[UUID, UUID | None, str]] = [(tenant, crawl, "") for tenant, crawl in waiting]
    jobs += [(tenant, None, url) for tenant, url in again]
    for tenant_id, crawl_id, url in jobs:
        session = sessions()
        try:
            _as_tenant(session, tenant_id)
            if not _paying(session, tenant_id):
                continue

            def checkpoint(session: Session = session, tenant_id: object = tenant_id) -> None:
                session.commit()
                _as_tenant(session, tenant_id)

            desk = CrawlDesk(
                agents=SqlAgentStore(session),
                brain=SqlBrainStore(session),
                crawls=SqlCrawlStore(session),
                seen=SqlPageStore(session),
                profiles=SqlProfileStore(session),
                usage=SqlUsageStore(session),
                writer=writer,
                pages=pages,
                checkpoint=checkpoint,
            )
            if crawl_id is None:
                crawl_id = desk.queue(tenant_id, url).id
                checkpoint()
            desk.run(tenant_id, crawl_id)
            session.commit()
            ran += 1
        except Exception:
            session.rollback()
            log.exception("outreach.crawl_failed", tenant_id=str(tenant_id))
        finally:
            session.close()
    return ran


def write_weekly_reports(settings: Settings) -> int:
    """On Monday from 8 in the morning, local time, keep last week's report for every
    organization and email it to those who asked. Returns how many were emailed."""
    from zoneinfo import ZoneInfo

    from connect.modules.outreach.application.report import WeeklyDesk
    from connect.modules.outreach.infrastructure.repository import (
        SqlArchiveStore,
        SqlReportStore,
    )

    sessions = get_sessionmaker(settings)
    lister = sessions()
    try:
        if not role_enforces_rls(lister):
            log.error("scheduler.rls_bypass")
            lister.rollback()
            return 0
        apply_session_context(
            lister, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        tenants = SqlAgentStore(lister).report_tenants()
        lister.commit()
    except Exception:
        lister.rollback()
        log.exception("outreach.weekly_list_failed")
        return 0
    finally:
        lister.close()

    now = utcnow()
    emailed = 0
    for tenant_id in tenants:
        session = sessions()
        try:
            _as_tenant(session, tenant_id)
            if not _paying(session, tenant_id):
                continue
            agent = SqlAgentStore(session).get(tenant_id)
            if agent is None:
                continue
            local = now.astimezone(ZoneInfo(agent.settings.time_zone))
            if local.weekday() == 0 and local.hour < 8:
                continue

            def checkpoint(session: Session = session, tenant_id: object = tenant_id) -> None:
                session.commit()
                _as_tenant(session, tenant_id)

            report = WeeklyDesk(
                agents=SqlAgentStore(session),
                reports=SqlReportStore(session),
                archive=SqlArchiveStore(session),
                handoffs=SqlHandoffStore(session),
                notifier=OutboxNotifier(session),
                writer=build_writer(settings),
                app_url=settings.web_base_url,
                checkpoint=checkpoint,
            ).write_last_week(tenant_id)
            session.commit()
            if report is not None and report.emailed_at is not None:
                emailed += 1
        except Exception:
            session.rollback()
            log.exception("outreach.weekly_failed", tenant_id=str(tenant_id))
        finally:
            session.close()
    return emailed
