"""Recurring jobs, on the platform-owned job store (blueprint 02 §2.4, decision D24)."""

import asyncio
from collections.abc import Awaitable, Callable
from datetime import timedelta
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.ai.wiring import running_usage_meter
from connect.composition.billing.payments import build_payments
from connect.composition.billing.wiring import (
    card_services,
    claim_service,
    edi_services,
    fee_service,
    payment_services,
    remittance_services,
    statement_services,
    work_services,
)
from connect.composition.chat.wiring import chat_services
from connect.composition.compliance.wiring import compliance_services
from connect.composition.contacts.retention import retention_service
from connect.composition.contacts.wiring import contact_record_service
from connect.composition.crm.wiring import crm_service
from connect.composition.importing.wiring import purge_expired_imports_for_tenant
from connect.composition.integrations.admin import (
    check_mailboxes,
    prune_call_log,
    read_lead_mail,
    running_call_log,
)
from connect.composition.integrations.wiring import integration_services
from connect.composition.inventory.wiring import inventory_service
from connect.composition.knowledge.wiring import check_knowledge_sources
from connect.composition.messaging.wiring import messaging_services
from connect.composition.orders.order_types import order_type_services
from connect.composition.orders.wiring import paperwork_service, shipment_services
from connect.composition.resupply.wiring import resupply_services
from connect.composition.scheduling.routes import route_service
from connect.composition.scheduling.wiring import scheduling_with
from connect.composition.workflows.wiring import stage_messages, workflow_service
from connect.composition.workqueue.wiring import workqueue_service
from connect.hosts.scheduler.alerts import (
    AI_USAGE_RULES,
    SIGN_IN_RULE,
    ai_usage_findings,
    run_alert_checks,
    sign_in_findings,
)
from connect.hosts.scheduler.billing import run_charges
from connect.hosts.scheduler.eligibility import (
    recheck_eligibility,
    refresh_eligibility_payers,
    run_eligibility_checks,
)
from connect.hosts.scheduler.exclusions import screen_provider_exclusions
from connect.hosts.scheduler.hcpcs import refresh_hcpcs_codes
from connect.hosts.scheduler.icd import refresh_icd10_codes
from connect.hosts.scheduler.intake import advance_intake
from connect.hosts.scheduler.lcd import refresh_medicare_lcds
from connect.hosts.scheduler.outreach import (
    read_replies,
    run_crawls,
    send_outreach,
    send_summaries,
    write_weekly_reports,
)
from connect.hosts.scheduler.quality import sample_intake_audits, summarise_intake_quality
from connect.modules.identity.infrastructure.retention import (
    purge_ended_sessions,
    unverified_signups,
)
from connect.modules.tenants.infrastructure.retention import remove_unverified_organizations
from connect.modules.workflows.domain.workflows import Due
from connect.platform.common.errors import ConnectError
from connect.platform.common.time import utc_cutoff, utcnow
from connect.platform.config.settings import Settings, load_settings
from connect.platform.jobs import ItemsFailed, Job, JobScheduler, Misfire, TenantPass, each_tenant
from connect.platform.messaging.relay import purge_published
from connect.platform.observability.logging import configure_logging
from connect.platform.persistence.databases import Databases, get_databases, shared_engine
from connect.platform.persistence.engine import get_sessionmaker
from connect.platform.tenancy.context import apply_session_context, require_rls

log = structlog.get_logger()

_SESSION_RETENTION_DAYS = 30


async def purge_outbox(settings: Settings) -> int:
    """Remove outbox events published longer ago than the retention. An error is not
    caught here: the scheduler records the run as failed and it runs at its next slot."""
    session = get_sessionmaker(settings)()
    try:
        await require_rls(session)
        await apply_session_context(
            session,
            principal_kind="staff",
            tenant_id=None,
            tenant_ids=frozenset(),
        )
        removed = await purge_published(
            session,
            older_than=utc_cutoff(now=utcnow(), days=settings.outbox_retention_days),
        )
        await session.commit()
        log.info("outbox.purged", removed=removed)
        return removed
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()


async def _tenants_with_databases(settings: Settings) -> list[UUID]:
    session = get_sessionmaker(settings)()
    try:
        await apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        found = await session.scalars(text("SELECT id FROM tenants WHERE status = 'active'"))
        return list(found)
    finally:
        await session.rollback()
        await session.close()


async def _per_tenant(
    settings: Settings,
    work: Callable[[AsyncSession, UUID], Awaitable[int]],
    *,
    event: str,
    require_serving: bool = True,
    **fields: object,
) -> TenantPass:
    """Run `work` in each active organization's own database, as the worker, one
    transaction each: committed when it returns, rolled back when it raises. One
    organization failing is logged as `event` and counted, and the rest go on; the
    scheduler records the run as partly or wholly failed from the pass."""
    databases = get_databases(settings)

    async def one(tenant_id: UUID) -> int:
        async with databases.tenant(
            tenant_id, role="worker", require_serving=require_serving
        ) as session:
            try:
                handled = await work(session, tenant_id)
                await session.commit()
            except Exception:
                await session.rollback()
                raise
        return handled

    return await each_tenant(await _tenants_with_databases(settings), one, event=event, **fields)


async def check_all_mailboxes(settings: Settings) -> TenantPass:
    """Check each organization's mailboxes that are switched on, and keep how it went."""

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        return await check_mailboxes(session, settings, tenant_id)

    return await _per_tenant(settings, work, event="integrations.mailbox_check_failed")


async def read_all_lead_mail(settings: Settings) -> TenantPass:
    """Read each organization's switched-on lead mailbox: each new email is a "Needs you"
    item for a person."""

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        return await read_lead_mail(session, settings, tenant_id)

    return await _per_tenant(settings, work, event="integrations.lead_mail_failed")


async def purge_sessions(settings: Settings) -> TenantPass:
    """Delete sessions that ended more than `_SESSION_RETENTION_DAYS` ago, in each
    organization's own database (D30). One organization failing does not stop the rest."""
    cutoff = utc_cutoff(now=utcnow(), days=_SESSION_RETENTION_DAYS)

    async def work(session: AsyncSession, _tenant_id: UUID) -> int:
        return await purge_ended_sessions(session, ended_before=cutoff)

    outcome = await _per_tenant(
        settings, work, event="sessions.purge_failed", require_serving=False
    )
    log.info("sessions.purged", removed=outcome.handled)
    return outcome


async def send_due_messages(settings: Settings) -> TenantPass:
    """Send the messages messaging held for the quiet hours, in each organization's own
    database, once their time has come. Only those whose words messaging kept: a module
    that writes its messages again itself (Intake) sends its own in its pass. One
    organization failing does not stop the rest. Counts how many were tried."""
    messaging = messaging_services(settings)

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        return await messaging(session).send_due(tenant_id)

    return await _per_tenant(settings, work, event="messaging.send_due_failed")


async def send_chat_notices(settings: Settings) -> TenantPass:
    """In each organization's own database, one email per chat message to each person it
    asks for (direct, tagged, or everyone tagged) who has not read it after the
    organization's wait. The email never carries the message. Counts the emails."""
    services = chat_services(settings)

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        return await services(session).send_notices(tenant_id)

    return await _per_tenant(settings, work, event="chat.notices_failed")


async def watch_paperwork(settings: Settings) -> TenantPass:
    """In each organization's own database, keep as expired each signed paper past its last
    day, and raise a "Needs you" item once for each paper that expires within 30 days. One
    organization failing does not stop the rest. Counts how many papers changed."""

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        return await paperwork_service(session).watch(tenant_id)

    return await _per_tenant(settings, work, event="orders.paperwork_watch_failed")


async def watch_appointments(settings: Settings) -> TenantPass:
    """In each organization's own database, send each appointment reminder that is due
    (through messaging, which asks consent and keeps the quiet hours) and raise a "Needs
    you" item once for each appointment not confirmed close to its time; add next year's
    date of each yearly holiday; forget each technician position older than twelve hours.
    One organization failing does not stop the rest. Counts how many were handled."""
    messaging = messaging_services(settings)

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        handled = await scheduling_with(session, messaging(session)).watch(tenant_id)
        return handled + await route_service(session).forget_positions(tenant_id)

    return await _per_tenant(settings, work, event="scheduling.watch_failed")


async def watch_stock(settings: Settings) -> TenantPass:
    """In each organization's own database, raise a "Needs you" item once for each item at
    or below its reorder point, and once for each lot expiring soon with stock on hand. One
    organization failing does not stop the rest. Counts how many were raised."""

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        return await inventory_service(session).watch(tenant_id)

    return await _per_tenant(settings, work, event="inventory.watch_failed")


async def raise_rental_charges(settings: Settings) -> TenantPass:
    """In each organization's own database, charge every rental month due by today (to
    the cap or the rental's end) and put each new insurance charge on a draft claim, by
    billing's one claim path. One organization failing does not stop the rest. Counts
    how many charges were made."""

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        return await claim_service(session).raise_rental_charges(tenant_id)

    return await _per_tenant(settings, work, event="billing.rentals_failed")


async def raise_late_fees(settings: Settings) -> TenantPass:
    """In each organization's own database that turned late fees on, a late fee on each
    open patient invoice past due by its days, once per period. One organization failing
    does not stop the rest. Counts how many fees were made."""

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        return await fee_service(session).raise_late_fees(tenant_id)

    return await _per_tenant(settings, work, event="billing.late_fees_failed")


async def _clearinghouse_pass(settings: Settings, name: str) -> TenantPass:
    """One clearinghouse job in each organization's own database: `send` the claims
    released for sending (first releasing clean claims where an organization chose that),
    take the `acknowledgements`, or `fetch` and post remittances. With no clearinghouse
    connected nothing happens. One organization failing does not stop the rest. Counts
    how many were handled."""
    services = remittance_services(settings)
    edi = edi_services(settings)

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        service = services(session)
        if not service.connected:
            return 0
        if name == "send":
            await edi(session).release_clean(tenant_id)
            return await service.send_released(tenant_id)
        if name == "acknowledgements":
            return await service.take_acknowledgements(tenant_id)
        return await service.fetch(tenant_id)

    return await _per_tenant(settings, work, event="billing.clearinghouse_failed", job=name)


async def _edi_pass(settings: Settings, name: str) -> TenantPass:
    """One claim-file job in each organization's own database: `responses` keeps and reads
    the response files its clearinghouse holds (999, 277, 835); `status` asks payers about
    claims with no answer (276), only where the organization turned that on."""
    services = edi_services(settings)

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        service = services(session)
        if name == "responses":
            return await service.fetch_responses(tenant_id)
        return await service.request_statuses(tenant_id)

    return await _per_tenant(settings, work, event="billing.edi_failed", job=name)


async def raise_plan_instalments(settings: Settings) -> TenantPass:
    """In each organization's own database, mark each payment plan instalment due by
    today as due, once, with a "Needs you" item to ask the patient for it. One
    organization failing does not stop the rest. Counts how many were raised."""
    services = payment_services(settings)

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        return await services(session).raise_due_instalments(tenant_id)

    return await _per_tenant(settings, work, event="billing.plans_failed")


async def release_span_holds(settings: Settings) -> TenantPass:
    """In each organization's own database, release each claim's span-date hold whose day
    has come, so the claim can be sent. Counts how many were released."""
    services = work_services(settings)

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        return await services(session).release_span_holds(tenant_id)

    return await _per_tenant(settings, work, event="billing.span_holds_failed")


async def run_statement_cycles(settings: Settings) -> TenantPass:
    """In each organization's own database, prepare each active statement cycle's run on
    its day, once. Nothing is sent: a person sends the run. Counts the runs prepared."""
    services = statement_services(settings)

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        return await services(session).run_due_cycles(tenant_id)

    return await _per_tenant(settings, work, event="billing.statement_cycles_failed")


async def send_balance_reminders(settings: Settings) -> TenantPass:
    """In each organization's own database where a person turned reminders on, send each
    open statement's balance reminder on its day, once, through messaging (which asks
    the patient's consent). Counts the reminders sent."""
    services = statement_services(settings)

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        return await services(session).send_reminders(tenant_id)

    return await _per_tenant(settings, work, event="billing.reminders_failed")


async def charge_saved_cards(settings: Settings) -> TenantPass:
    """In each organization's own database, charge the saved cards' charges that are due:
    plan payments, a charge after setup once the order is delivered, and rental months,
    each with its own key, tried again on the small policy and then a person's. Nothing in
    Shadow, and nothing without a provider that keeps cards. One organization failing does
    not stop the rest. Counts the tries."""
    services = card_services(settings)

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        return await services(session).run_due(tenant_id)

    return await _per_tenant(settings, work, event="billing.card_charges_failed")


async def run_resupply(settings: Settings) -> TenantPass:
    """In each organization's own database, stop each enrolment whose equipment came back
    or whose rental ended, open a cycle for each enrolment with items due and ask the
    contact (through messaging, which asks consent and keeps the quiet hours), ask again
    when the gap has passed, and raise a "Needs you" item after the last ask. One
    organization failing does not stop the rest. Counts how many cycles were handled."""
    services = resupply_services(settings)

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        return await services(session).run(tenant_id)

    return await _per_tenant(settings, work, event="resupply.run_failed")


async def _compliance_pass(settings: Settings, name: str) -> TenantPass:
    """In each organization's own database, `fetch` each live device's usage from the
    device maker's system (nothing when none is connected), or `evaluate` each live device
    against its usage pattern, raising "Needs you" items and coaching messages; `upkeep`
    is the nightly pass (evaluate, follow-ups due, long-term checks, makers' reports due,
    reports waiting to be read); `read` reads the reports whose next try is due. One
    organization failing does not stop the rest. Counts how many were handled."""
    services = compliance_services(settings)

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        service = services(session)
        if name == "fetch":
            if not service.connected:
                return 0
            fetched = await service.fetch(tenant_id)
            return fetched + await service.evaluate_all(tenant_id)
        if name == "upkeep":
            return await service.upkeep(tenant_id)
        if name == "read":
            return await service.read_queued(tenant_id)
        return await service.evaluate_all(tenant_id)

    return await _per_tenant(settings, work, event="compliance.pass_failed", job=name)


async def send_birthday_greetings(settings: Settings) -> TenantPass:
    """In each organization's own database that turned birthday greetings on, greet each
    person whose birthday is today, once a year, by text or email and only with their
    consent. One organization failing does not stop the rest. Counts the greetings."""

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        return await contact_record_service(session, settings).send_birthdays(tenant_id)

    return await _per_tenant(settings, work, event="contacts.birthdays_failed")


async def find_quiet_accounts(settings: Settings) -> TenantPass:
    """In each organization's own database, raise a "Needs you" item for each CRM account
    that used to send orders and has gone quiet. One organization failing does not stop
    the rest. Counts how many were raised."""

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        return await crm_service(session).find_quiet(tenant_id)

    return await _per_tenant(settings, work, event="crm.quiet_failed")


async def review_record_retention(settings: Settings) -> TenantPass:
    """In each organization's own database, mark the patient records past the
    organization's retention for a person to approve (a "Needs you" item). Off for every
    organization until switched on: then this does nothing. Nothing is ever deleted. Counts
    the records marked."""

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        return await retention_service(session).run(tenant_id)

    return await _per_tenant(settings, work, event="contacts.retention_failed")


async def _partner_feeds(settings: Settings, name: str) -> TenantPass:
    """In each organization's own database: `receive` asks each active connection for
    what is new, keeps each message once and maps and applies it (anything unclear goes to
    a person); `send` sends each queued message whose try is due, trying again later when
    the outside system does not answer. One organization failing does not stop the rest.
    Counts how many messages were new or sent."""
    services = integration_services(settings)

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        service = services(session)
        if name == "receive":
            return await service.receive(tenant_id)
        return await service.send_due(tenant_id)

    return await _per_tenant(settings, work, event="integrations.feed_failed", job=name)


async def track_shipments(settings: Settings) -> TenantPass:
    """In each organization's own database, ask the carrier or the partner where each
    shipment on its way is (once an hour each, until it fails three times in a row), and
    mark the order delivered when it is. One organization failing does not stop the rest.
    Counts how many moved."""
    shipments = shipment_services(settings)

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        return await shipments(session).refresh_due(tenant_id)

    return await _per_tenant(settings, work, event="orders.tracking_failed")


async def _timer_problem(
    databases: Databases, tenant_id: UUID, item: Due, error: ConnectError
) -> None:
    """A refused timed move, kept as a problem of its run so the running-workflow viewer
    shows it. Keeping it never stops the pass."""
    try:
        async with databases.tenant(tenant_id, role="worker") as session:
            await stage_messages(session).record_problem(
                tenant_id,
                item.instance_id,
                "timer_refused",
                f"The move to {item.to_stage} after its timer was refused: {error.message}",
            )
            await session.commit()
    except Exception:
        log.warning(
            "workflows.problem_not_kept",
            tenant_id=str(tenant_id),
            instance_id=str(item.instance_id),
        )


async def run_order_auto_moves(settings: Settings) -> TenantPass:
    """In each organization's own database, move each order whose type has an automatic
    move set up once every check it names passes, through the order's own move (as a
    timer). One organization failing does not stop the rest. Counts how many moved."""
    types = order_type_services(settings)

    async def work(session: AsyncSession, tenant_id: UUID) -> int:
        return (await types(session).run_auto_moves(tenant_id)).moved

    return await _per_tenant(settings, work, event="orders.auto_moves_failed")


async def run_timed_moves(settings: Settings) -> TenantPass:
    """In each organization's own database, make every timed move that is due ("after N
    hours or days in this stage, move to X") through the same move as a person's, as a
    timer. Each move is its own transaction: a refused one (a check failed, frozen
    meanwhile: the record's own rules said no) is logged and tried again on the next run,
    and a record that moved meanwhile is skipped. Frozen records are never due. One
    organization or one move failing does not stop the rest. An organization whose due
    moves could not be listed counts as failed, and so does one where a move failed for
    any other reason (after the rest were made, which are kept). Counts how many moved."""
    databases = get_databases(settings)

    async def one(tenant_id: UUID) -> int:
        async with databases.tenant(tenant_id, role="worker") as session:
            try:
                due = await workflow_service(session).due(tenant_id)
                await session.commit()
            except Exception:
                await session.rollback()
                raise
        moved = 0
        failed: list[Exception] = []
        for item in due:
            try:
                async with databases.tenant(tenant_id, role="worker") as session:
                    try:
                        if await workflow_service(session).run_due(tenant_id, item):
                            moved += 1
                        await session.commit()
                    except Exception:
                        await session.rollback()
                        raise
            except ConnectError as error:
                log.info(
                    "workflows.timed_move_refused",
                    tenant_id=str(tenant_id),
                    instance_id=str(item.instance_id),
                    code=error.code,
                )
                await _timer_problem(databases, tenant_id, item, error)
            except Exception as error:
                failed.append(error)
                log.exception(
                    "workflows.timed_move_failed",
                    tenant_id=str(tenant_id),
                    instance_id=str(item.instance_id),
                )
        if failed:
            raise ItemsFailed(handled=moved, failed=len(failed)) from failed[0]
        return moved

    return await each_tenant(
        await _tenants_with_databases(settings), one, event="workflows.due_failed"
    )


async def purge_expired_imports(settings: Settings) -> TenantPass:
    """Purge raw staged import payloads and blobs past their 30-day retention window."""
    databases = get_databases(settings)

    async def one(tenant_id: UUID) -> int:
        async with databases.tenant(tenant_id, role="worker") as session:
            try:
                removed = await purge_expired_imports_for_tenant(session, tenant_id, settings)
                await session.commit()
                return removed
            except Exception:
                await session.rollback()
                raise

    return await each_tenant(
        await _tenants_with_databases(settings), one, event="importing.purge_failed"
    )


async def purge_unverified_signups(settings: Settings) -> int:
    """Remove sign-ups that were never verified, with the organization they opened (D34).
    Neither has a database yet. An error is not caught here: the run is recorded as failed
    and runs at its next slot."""
    session = get_sessionmaker(settings)()
    try:
        await require_rls(session)
        await apply_session_context(
            session,
            principal_kind="staff",
            tenant_id=None,
            tenant_ids=frozenset(),
        )
        stale = await unverified_signups(
            session,
            created_before=utc_cutoff(now=utcnow(), days=settings.unverified_signup_days),
        )
        removed = await remove_unverified_organizations(session, stale)
        await session.commit()
        log.info("signups.purged", organizations=removed)
        return removed
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()


async def check_alerts(settings: Settings) -> TenantPass:
    """Look for things that are broken and keep the staff alerts in step. The sign-in
    check runs in each organization's own database: one that fails is counted (the run is
    then partial) and the sign-in alerts are left as they are this round, so a database
    that is down never resolves its organization's alerts. The control-plane checks are
    one piece of work: when they fail, the run is recorded as failed and nothing is
    reconciled. Counts how many alerts opened."""
    now = utcnow()
    tenant_findings, organizations = await sign_in_findings(
        get_databases(settings), await _tenants_with_databases(settings), now=now
    )
    unchecked = {SIGN_IN_RULE} if organizations.failed else set[str]()
    try:
        tenant_findings.extend(await ai_usage_findings(get_databases(settings), now=now))
    except Exception:
        # The AI usage alerts stay as they are this round.
        log.exception("alerts.ai_usage_check_failed")
        unchecked |= set(AI_USAGE_RULES)
    session = get_sessionmaker(settings)()
    try:
        outcome = await run_alert_checks(
            session,
            now=now,
            tenant_findings=tenant_findings,
            unchecked=frozenset(unchecked),
        )
        await session.commit()
        log.info("alerts.checked", opened=outcome.opened, resolved=outcome.resolved)
        organizations.handled = outcome.opened
        return organizations
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()


async def expire_needs_you_items(settings: Settings) -> TenantPass:
    """In each organization, the "Needs you" items whose time to act has passed are raised
    to urgent, withdrawn or kept, as the module that raised them asked. Never approved or
    rejected: a person decides those. Counts how many lapsed."""

    async def one(session: AsyncSession, tenant_id: UUID) -> int:
        return await workqueue_service(session).expire_lapsed(tenant_id)

    return await _per_tenant(settings, one, event="workqueue.expiry_failed")


async def remind_due_tasks(settings: Settings) -> TenantPass:
    """In each organization that keeps reminders on, remind each assignee once of a task
    due soon and once when it is overdue, in the app (and by email when the organization
    chose it and a sender is set up)."""
    from connect.composition.workqueue.wiring import staff_notifier, workqueue_organizer

    notifier = staff_notifier(settings)

    async def one(session: AsyncSession, tenant_id: UUID) -> int:
        return await workqueue_organizer(session, notifier=notifier).send_reminders(tenant_id)

    return await _per_tenant(settings, one, event="workqueue.reminders_failed")


async def archive_change_trail(settings: Settings) -> TenantPass:
    """Once a day, in each organization that set a keep-days, move older change-trail rows
    to the archive. The hash-chained audit log is never moved."""
    from connect.modules.tenants.application.audit_trail import AuditTrail
    from connect.modules.tenants.infrastructure.audit_trail_repository import (
        SqlAuditTrailStore,
    )

    async def one(session: AsyncSession, tenant_id: UUID) -> int:
        return await AuditTrail(SqlAuditTrailStore(session)).archive(tenant_id)

    return await _per_tenant(settings, one, event="tenants.trail_archive_failed")


async def clear_loader_batches(settings: Settings) -> TenantPass:
    """Once a day, in each organization, delete the rows of staged loader batches past
    their keep-until date. The counts stay; records already loaded stay."""
    from connect.composition.loader.wiring import staging_with

    async def one(session: AsyncSession, tenant_id: UUID) -> int:
        return await staging_with(session, tenant_id, settings).clear_expired(tenant_id)

    return await _per_tenant(settings, one, event="loader.batch_clear_failed")


async def run_loader_batches(settings: Settings) -> TenantPass:
    """In each organization with staged loader batches waiting to be checked, loaded or
    reconciled, start running them beside the scheduler (a large file takes a while).
    Staff queue a job and ask for a run of this one at once; every few minutes it also
    picks up anything left waiting, and marks a job that went quiet as failed."""
    from connect.composition.loader.wiring import loader_jobs_waiting, start_loader_jobs

    async def one(session: AsyncSession, tenant_id: UUID) -> int:
        waiting = await loader_jobs_waiting(session, tenant_id)
        if waiting:
            start_loader_jobs(settings, tenant_id)
        return waiting

    return await _per_tenant(settings, one, event="loader.batch_jobs_failed")


async def keep_report_trends(settings: Settings) -> TenantPass:
    """Once a day, each organization's counter reports kept as trend points (bucket names
    and counts only)."""
    from connect.composition.reporting.wiring import reporting_service, reporting_trends

    async def one(session: AsyncSession, tenant_id: UUID) -> int:
        return await reporting_trends(session, reporting_service(session)).keep_today(tenant_id)

    return await _per_tenant(settings, one, event="reporting.trends_failed")


async def run_scheduled_checks(settings: Settings) -> TenantPass:
    """Once a day, each organization's approved custom checks that run daily (and on a
    Monday those that run weekly), judged on the open orders they fit and kept as check
    runs (wave 3). Reads only: no order moves; a failure that asks to escalate is a "Needs
    you" item, raised once."""
    from connect.composition.checks.runs import run_service
    from connect.platform.common.time import utcnow as now

    async def one(session: AsyncSession, tenant_id: UUID) -> int:
        return await run_service(session).scheduled(tenant_id, now().date())

    return await _per_tenant(settings, one, event="rules.scheduled_checks_failed")


async def charge_subscriptions(settings: Settings) -> int:
    """Charge every subscription that is due. Returns how many were paid. Each charge is
    kept as it goes, and one the provider did not answer is marked uncertain on its
    invoice (`Charger`); anything else that stops the run is not caught here, so the run
    is recorded as failed and runs at its next slot."""
    payments = build_payments(settings)
    if not payments.configured:
        log.info("billing.charges_skipped", reason="payments not configured")
        return 0
    session = get_sessionmaker(settings)()
    try:
        await require_rls(session)
        run = await run_charges(session, payments=payments, now=utcnow())
        await session.commit()
        log.info(
            "billing.charged",
            paid=run.paid,
            failed=run.failed,
            uncertain=run.uncertain,
            skipped=run.skipped,
        )
        return run.paid
    except Exception:
        await session.rollback()
        raise
    finally:
        await session.close()


def scheduled_jobs(settings: Settings) -> list[Job]:
    """Every recurring job, by code. The store (platform database) keeps when each runs
    next; a missed slot is skipped, never fired in a burst after an outage (misfire SKIP)."""

    def job(code: str, module: str, every: timedelta, run: Callable[[], Awaitable[object]]) -> Job:
        return Job(code=code, module=module, every=every, run=run, misfire=Misfire.SKIP)

    return [
        job("check-alerts", "alerts", timedelta(minutes=5), lambda: check_alerts(settings)),
        job(
            "charge-subscriptions",
            "plans",
            timedelta(hours=1),
            lambda: charge_subscriptions(settings),
        ),
        job("send-outreach", "outreach", timedelta(minutes=5), lambda: send_outreach(settings)),
        job("read-replies", "outreach", timedelta(minutes=5), lambda: read_replies(settings)),
        job("send-summaries", "outreach", timedelta(minutes=30), lambda: send_summaries(settings)),
        job("run-crawls", "outreach", timedelta(minutes=5), lambda: run_crawls(settings)),
        job("advance-intake", "intake", timedelta(minutes=5), lambda: advance_intake(settings)),
        job(
            "refresh-medicare-lcds",
            "intake",
            timedelta(days=7),
            lambda: refresh_medicare_lcds(settings),
        ),
        job(
            "refresh-hcpcs-codes",
            "reference",
            timedelta(days=7),
            lambda: refresh_hcpcs_codes(settings),
        ),
        job(
            "refresh-icd10-codes",
            "reference",
            timedelta(days=7),
            lambda: refresh_icd10_codes(settings),
        ),
        job(
            "check-knowledge-sources",
            "knowledge",
            timedelta(days=1),
            lambda: check_knowledge_sources(settings),
        ),
        job(
            "screen-provider-exclusions",
            "directory",
            timedelta(days=30),
            lambda: screen_provider_exclusions(settings),
        ),
        job(
            "sample-intake-audits",
            "intake",
            timedelta(days=1),
            lambda: sample_intake_audits(settings),
        ),
        job(
            "summarise-intake-quality",
            "intake",
            timedelta(days=7),
            lambda: summarise_intake_quality(settings),
        ),
        job(
            "run-eligibility-checks",
            "coverage",
            timedelta(minutes=1),
            lambda: run_eligibility_checks(settings),
        ),
        job(
            "recheck-eligibility",
            "coverage",
            timedelta(hours=6),
            lambda: recheck_eligibility(settings),
        ),
        job(
            "refresh-eligibility-payers",
            "coverage",
            timedelta(hours=6),
            lambda: refresh_eligibility_payers(settings),
        ),
        job(
            "watch-paperwork",
            "orders",
            timedelta(hours=6),
            lambda: watch_paperwork(settings),
        ),
        job(
            "run-timed-moves",
            "workflows",
            timedelta(minutes=15),
            lambda: run_timed_moves(settings),
        ),
        job(
            "watch-appointments",
            "scheduling",
            timedelta(minutes=15),
            lambda: watch_appointments(settings),
        ),
        job("watch-stock", "inventory", timedelta(hours=6), lambda: watch_stock(settings)),
        job("track-shipments", "orders", timedelta(minutes=30), lambda: track_shipments(settings)),
        job(
            "run-order-auto-moves",
            "orders",
            timedelta(minutes=15),
            lambda: run_order_auto_moves(settings),
        ),
        job(
            "raise-rental-charges",
            "billing",
            timedelta(hours=6),
            lambda: raise_rental_charges(settings),
        ),
        job(
            "raise-late-fees",
            "billing",
            timedelta(hours=12),
            lambda: raise_late_fees(settings),
        ),
        job(
            "submit-claims",
            "billing",
            timedelta(minutes=15),
            lambda: _clearinghouse_pass(settings, "send"),
        ),
        job(
            "poll-claim-status",
            "billing",
            timedelta(minutes=15),
            lambda: _clearinghouse_pass(settings, "acknowledgements"),
        ),
        job(
            "fetch-remittances",
            "billing",
            timedelta(minutes=15),
            lambda: _clearinghouse_pass(settings, "fetch"),
        ),
        job(
            "fetch-response-files",
            "billing",
            timedelta(minutes=15),
            lambda: _edi_pass(settings, "responses"),
        ),
        job(
            "request-claim-status",
            "billing",
            timedelta(hours=24),
            lambda: _edi_pass(settings, "status"),
        ),
        job(
            "raise-plan-instalments",
            "billing",
            timedelta(hours=6),
            lambda: raise_plan_instalments(settings),
        ),
        job(
            "charge-saved-cards",
            "billing",
            timedelta(hours=6),
            lambda: charge_saved_cards(settings),
        ),
        job(
            "release-span-holds",
            "billing",
            timedelta(hours=6),
            lambda: release_span_holds(settings),
        ),
        job(
            "run-statement-cycles",
            "billing",
            timedelta(hours=6),
            lambda: run_statement_cycles(settings),
        ),
        job(
            "send-balance-reminders",
            "billing",
            timedelta(hours=6),
            lambda: send_balance_reminders(settings),
        ),
        job("run-resupply", "resupply", timedelta(hours=6), lambda: run_resupply(settings)),
        job(
            "fetch-usage",
            "compliance",
            timedelta(hours=24),
            lambda: _compliance_pass(settings, "fetch"),
        ),
        job(
            "evaluate-compliance",
            "compliance",
            timedelta(hours=6),
            lambda: _compliance_pass(settings, "evaluate"),
        ),
        job(
            "compliance-upkeep",
            "compliance",
            timedelta(hours=24),
            lambda: _compliance_pass(settings, "upkeep"),
        ),
        job(
            "read-compliance-reports",
            "compliance",
            timedelta(minutes=30),
            lambda: _compliance_pass(settings, "read"),
        ),
        job(
            "receive-partner-feeds",
            "integrations",
            timedelta(minutes=10),
            lambda: _partner_feeds(settings, "receive"),
        ),
        job(
            "send-partner-feeds",
            "integrations",
            timedelta(minutes=5),
            lambda: _partner_feeds(settings, "send"),
        ),
        job(
            "check-mailboxes",
            "integrations",
            timedelta(hours=1),
            lambda: check_all_mailboxes(settings),
        ),
        job(
            "read-lead-mail",
            "integrations",
            timedelta(minutes=5),
            lambda: read_all_lead_mail(settings),
        ),
        job(
            "prune-integration-log",
            "integrations",
            timedelta(hours=24),
            lambda: prune_call_log(settings),
        ),
        job(
            "find-quiet-accounts", "crm", timedelta(hours=24), lambda: find_quiet_accounts(settings)
        ),
        job(
            "send-birthday-greetings",
            "contacts",
            timedelta(hours=24),
            lambda: send_birthday_greetings(settings),
        ),
        job(
            "review-record-retention",
            "contacts",
            timedelta(hours=24),
            lambda: review_record_retention(settings),
        ),
        job(
            "send-due-messages",
            "messaging",
            timedelta(minutes=5),
            lambda: send_due_messages(settings),
        ),
        job(
            "send-chat-notices",
            "chat",
            timedelta(minutes=5),
            lambda: send_chat_notices(settings),
        ),
        job(
            "weekly-reports",
            "outreach",
            timedelta(minutes=30),
            lambda: write_weekly_reports(settings),
        ),
        job(
            "expire-needs-you-items",
            "workqueue",
            timedelta(minutes=5),
            lambda: expire_needs_you_items(settings),
        ),
        job(
            "remind-due-tasks",
            "workqueue",
            timedelta(minutes=15),
            lambda: remind_due_tasks(settings),
        ),
        job(
            "archive-change-trail",
            "tenants",
            timedelta(hours=24),
            lambda: archive_change_trail(settings),
        ),
        job(
            "keep-report-trends",
            "reporting",
            timedelta(hours=24),
            lambda: keep_report_trends(settings),
        ),
        job(
            "run-scheduled-checks",
            "rules",
            timedelta(hours=24),
            lambda: run_scheduled_checks(settings),
        ),
        job(
            "clear-loader-batches",
            "loader",
            timedelta(hours=24),
            lambda: clear_loader_batches(settings),
        ),
        job(
            "run-loader-batches",
            "loader",
            timedelta(minutes=5),
            lambda: run_loader_batches(settings),
        ),
        job("purge-outbox", "messaging", timedelta(hours=24), lambda: purge_outbox(settings)),
        job("purge-sessions", "identity", timedelta(hours=24), lambda: purge_sessions(settings)),
        job(
            "purge-expired-imports",
            "importing",
            timedelta(hours=24),
            lambda: purge_expired_imports(settings),
        ),
        job(
            "purge-unverified-signups",
            "identity",
            timedelta(hours=24),
            lambda: purge_unverified_signups(settings),
        ),
    ]


def build_scheduler(settings: Settings) -> JobScheduler:
    """The platform-owned scheduler (blueprint 02 §2.4): schedules in the platform database,
    one leader at a time, every run recorded. Jobs run one after another, so a long pass
    never overlaps the next."""
    return JobScheduler(shared_engine(settings.platform_database_url), scheduled_jobs(settings))


async def run(settings: Settings) -> None:
    from connect.hosts.continuous_worker.main import shared_databases_ready
    from connect.platform.observability.health_server import start_health_server

    start_health_server(settings.health_port, lambda: shared_databases_ready(settings))
    async with running_usage_meter(settings), running_call_log(settings):
        await build_scheduler(settings).run_forever()


def main() -> None:
    settings = load_settings()
    configure_logging(settings)
    asyncio.run(run(settings))
