"""The background pass that lets Sam send by itself.

Every few minutes the scheduler asks which organizations have switched Sam on, and gives
each one a pass. A pass does nothing unless it is inside the sending hours, under the daily
limit and nothing is blocking. Two schedulers running at once cannot send the same email
twice: the database allows one real email per lead for each step.
"""

from __future__ import annotations

from contextlib import ExitStack
from uuid import UUID

import structlog
from sqlalchemy import text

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
from connect.platform.persistence.databases import Databases, get_databases
from connect.platform.security.secrets import build_secret_box
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls

log = structlog.get_logger()


def _sam_tenants(databases: Databases) -> list[UUID]:
    """Active organizations paying for Sam. Billing, in the control plane, owns the
    answer; each job then looks in the organization's own database (ADR-002)."""
    session = databases.control_plane()
    try:
        if not role_enforces_rls(session):
            log.error("scheduler.rls_bypass")
            return []
        apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        active = (
            session.execute(text("SELECT id FROM tenants WHERE status = 'active'")).scalars().all()
        )
        paying = [
            tenant_id for tenant_id in active if has_employee(session, tenant_id, EMPLOYEE_KEY)
        ]
        session.rollback()
        return paying
    except Exception:
        session.rollback()
        log.exception("outreach.list_failed")
        return []
    finally:
        session.close()


def send_outreach(settings: Settings) -> int:
    """Give every running Sam one pass. Returns how many emails went out."""
    secrets = build_secret_box(settings.secret_key if settings.api_public_url_usable else "")
    if secrets is None:
        return 0
    google = GoogleMailClient()
    microsoft = build_microsoft_mail(settings)
    databases = get_databases(settings)
    tenants = _sam_tenants(databases)

    total = 0
    for tenant_id in tenants:
        stack = ExitStack()
        try:
            session = stack.enter_context(databases.tenant(tenant_id, role="worker"))
            if tenant_id not in SqlAgentStore(session).running_tenants():
                continue

            checkpoint = session.commit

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
            log.exception("outreach.pass_failed", tenant_id=str(tenant_id))
        finally:
            stack.close()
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
    databases = get_databases(settings)
    tenants = _sam_tenants(databases)

    total = 0
    for tenant_id in tenants:
        stack = ExitStack()
        try:
            session = stack.enter_context(databases.tenant(tenant_id, role="worker"))
            if tenant_id not in SqlMailboxStore(session).readable_tenants():
                continue

            checkpoint = session.commit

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
            log.exception("outreach.replies_failed", tenant_id=str(tenant_id))
        finally:
            stack.close()
    return total


def send_summaries(settings: Settings) -> int:
    """Send the summary email to each organization that asked for one, once it is due.
    Returns how many went out."""
    secrets = build_secret_box(settings.secret_key if settings.api_public_url_usable else "")
    if secrets is None:
        return 0
    google = GoogleMailClient()
    microsoft = build_microsoft_mail(settings)
    databases = get_databases(settings)
    tenants = _sam_tenants(databases)

    total = 0
    for tenant_id in tenants:
        stack = ExitStack()
        try:
            session = stack.enter_context(databases.tenant(tenant_id, role="worker"))
            if tenant_id not in SqlAgentStore(session).summary_tenants():
                continue

            checkpoint = session.commit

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
            log.exception("outreach.summary_failed", tenant_id=str(tenant_id))
        finally:
            stack.close()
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

    databases = get_databases(settings)
    now = utcnow()
    tenants = _sam_tenants(databases)

    writer = build_writer(settings)
    pages = SafePageReader()
    ran = 0
    for tenant_id in tenants:
        stack = ExitStack()
        try:
            session = stack.enter_context(databases.tenant(tenant_id, role="worker"))
            store = SqlCrawlStore(session)
            jobs: list[tuple[UUID | None, str]] = [
                (crawl, "")
                for _tenant, crawl in store.waiting(queued_before=now - timedelta(minutes=2))
            ]
            jobs += [
                (None, url)
                for _tenant, url in store.due_again(done_before=now - timedelta(days=RECRAWL_DAYS))
            ]
            checkpoint = session.commit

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
            for crawl_id, url in jobs:
                started = crawl_id if crawl_id is not None else desk.queue(tenant_id, url).id
                checkpoint()
                desk.run(tenant_id, started)
                session.commit()
                ran += 1
        except Exception:
            log.exception("outreach.crawl_failed", tenant_id=str(tenant_id))
        finally:
            stack.close()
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

    databases = get_databases(settings)
    tenants = _sam_tenants(databases)

    now = utcnow()
    emailed = 0
    for tenant_id in tenants:
        stack = ExitStack()
        try:
            session = stack.enter_context(databases.tenant(tenant_id, role="worker"))
            if tenant_id not in SqlAgentStore(session).report_tenants():
                continue
            agent = SqlAgentStore(session).get(tenant_id)
            if agent is None:
                continue
            local = now.astimezone(ZoneInfo(agent.settings.time_zone))
            if local.weekday() == 0 and local.hour < 8:
                continue

            checkpoint = session.commit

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
            log.exception("outreach.weekly_failed", tenant_id=str(tenant_id))
        finally:
            stack.close()
    return emailed
