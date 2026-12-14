"""The background pass that keeps intake orders moving.

Every few minutes the scheduler gives each organization that pays for the Intake employee
one pass: orders whose wait has run out are picked up again (a reminder to send, a status
to check, a follow-up), and authorizations about to run out are flagged. Every outside
write has a key, so two schedulers running at once cannot send the same thing twice.

Each order step, message, fax and compliance request is committed on its own. One that
fails is rolled back alone and logged with its id and the error type; the rest of the pass
goes on, and at its end the organization counts as failed for that pass (`ItemsFailed`),
so the scheduler records the run as partial or failed. Without that, one failure would
take back the record of sends already made, and the next pass would send them again:
Twilio does not honour our key, and an email to a fax service has none.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import cast
from uuid import UUID

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.billing.payments import has_employee
from connect.composition.checks.delivery import IntakeDeliveredOrders
from connect.composition.contacts.wiring import contact_service, profile_service
from connect.composition.coverage.eligibility import IntakeEligibility, intake_eligibility
from connect.composition.coverage.wiring import (
    CoveragePayerClasses,
    authorization_service,
    payer_service,
    policy_service,
)
from connect.composition.directory.wiring import directory_service
from connect.composition.intake.browser import portal_logins, site_switches
from connect.composition.intake.catalogue import InventoryCatalogue
from connect.composition.intake.connections import FaxVendors, build_order_feed
from connect.composition.intake.stock import IntakeDeliveries, IntakeStock
from connect.composition.intake.wiring import (
    app_fax_inbox,
    build_outside,
    fax_inbox,
    intake_lists,
    intake_paperwork,
    intake_payments,
    intake_store,
    keep_rotated,
    keeps_files,
)
from connect.composition.integrations.admin import mailbox_service
from connect.composition.messaging.library import library_service
from connect.composition.messaging.recipients import IntakeRecipients
from connect.composition.messaging.wiring import messaging_services
from connect.composition.portal.referral import referral_handover
from connect.composition.rules.wiring import rule_service
from connect.composition.tenants.branches import DefaultBillingBranch
from connect.composition.workqueue.rotations import IntakeFaxRotation
from connect.integrations.documents.text import PdfTextLayer
from connect.integrations.ports import FaxInbox, MailboxAuthError, OutsideSystemError
from connect.modules.intake.api.dependencies import EMPLOYEE_KEY
from connect.modules.intake.application.calls import wire_calls
from connect.modules.intake.application.collector import FaxCollector
from connect.modules.intake.application.compliance import ComplianceDesk
from connect.modules.intake.application.engine import Checkpoint, Engine
from connect.modules.intake.application.order_feed import OrderPuller
from connect.modules.intake.application.ports import OrderFeed, Outside, Store
from connect.modules.intake.application.referral_ports import FileRemover
from connect.modules.intake.application.referrals import ReferralDesk
from connect.modules.intake.application.stock import release_closed
from connect.modules.intake.domain.workflow import Settings as IntakeSettings
from connect.modules.intake.infrastructure.accuracy_repository import SqlAccuracy
from connect.modules.intake.infrastructure.call_repository import SqlCalls
from connect.modules.intake.infrastructure.connections_repository import SqlConnections
from connect.modules.intake.infrastructure.learning_repository import SqlLearning
from connect.modules.intake.infrastructure.referral_repository import (
    SqlOptions,
    SqlRetention,
    wire_referrals,
)
from connect.modules.messaging.application.service import MessagingService
from connect.platform.common.errors import ServiceUnavailableError
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.jobs import ItemsFailed, TenantPass, each_tenant
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import Databases, get_databases
from connect.platform.tenancy.context import apply_session_context, require_rls

log = structlog.get_logger()

LIST_FILL = 500
"""Orders saved before their list columns (t_0061) filled on one pass."""


async def _intake_tenants(databases: Databases) -> list[UUID]:
    """Active organizations paying for the Intake employee. When the list cannot be read
    the error goes to the scheduler, which records the run as failed: an empty list would
    pass for "nobody to do"."""
    session = databases.control_plane()
    try:
        await require_rls(session)
        await apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        active = (
            (await session.execute(text("SELECT id FROM tenants WHERE status = 'active'")))
            .scalars()
            .all()
        )
        paying = [
            tenant_id
            for tenant_id in active
            if await has_employee(session, tenant_id, EMPLOYEE_KEY)
        ]
        return paying
    finally:
        await session.rollback()
        await session.close()


async def _fax_mailbox(
    session: AsyncSession, settings: Settings, tenant_id: UUID, chosen: IntakeSettings
) -> tuple[str, str, str]:
    """The mailbox faxes arrive in: the one named in Intake's Settings, else the fax
    mailbox switched on on the Mailboxes screen (read by the platform's app). Empty when
    there is none."""
    if chosen.fax_mailbox.strip():
        return chosen.fax_mailbox, chosen.fax_folder, chosen.fax_source
    found = await mailbox_service(session, settings).enabled_for(tenant_id, "fax")
    if found is None:
        return "", "", "app"
    return found.address, found.folder, "app"


async def _read_intake_mail(
    session: AsyncSession,
    settings: Settings,
    tenant_id: UUID,
    store: Store,
    engine: Engine,
    checkpoint: Checkpoint,
    *,
    open_inbox: Callable[[Settings, UUID, str, str], FaxInbox | None] = app_fax_inbox,
) -> int:
    """Read the organization's switched-on intake mailbox, keeping its place on the
    mailbox. Nothing when none is switched on or the platform's app may not read it."""
    mailboxes = mailbox_service(session, settings)
    found = await mailboxes.enabled_for(tenant_id, "intake")
    if found is None or found.switched_on_at is None:
        return 0
    inbox = open_inbox(settings, tenant_id, found.address, found.folder)
    if inbox is None:
        return 0
    try:
        taken, newest = await FaxCollector(store, engine).collect_mailbox(
            tenant_id,
            inbox,
            start=found.switched_on_at,
            since=found.read_through,
            checkpoint=checkpoint,
        )
        if newest is not None:
            await mailboxes.mark_read(tenant_id, found.id, newest)
        await checkpoint.keep()
        return taken.received
    except (MailboxAuthError, ServiceUnavailableError, OutsideSystemError) as error:
        checkpoint.failures.append(error)
        await checkpoint.undo()
        log.warning("intake.intake_mail_unread", error=type(error).__name__)
        return 0


def _checkpoint(session: AsyncSession) -> Checkpoint:
    """Each unit of the pass is its own transaction: `keep` commits it, `undo` rolls back
    only what was done since the last commit. A commit, not a savepoint: a unit that sent
    something must stay kept even when a later unit fails, so the send is never repeated."""
    return Checkpoint(keep=session.commit, undo=session.rollback)


async def advance_intake(settings: Settings) -> TenantPass:
    """Give every Intake employee one pass. Counts how many orders were picked up."""
    databases = get_databases(settings)
    outside = build_outside(settings)
    messaging = messaging_services(settings)
    checks = intake_eligibility(settings)
    feed = build_order_feed(settings)

    async def one(tenant_id: UUID) -> int:
        async with databases.tenant(tenant_id, role="worker") as session:
            try:
                total = await _one_pass(
                    session, settings, outside, messaging, tenant_id, checks, feed
                )
                await session.commit()
            except ItemsFailed:
                # The pass went to the end; what it did is kept, and the organization
                # counts as failed for the units that were not done.
                await session.commit()
                raise
            except Exception:
                await session.rollback()
                raise
        return total

    # One organization's trouble must not stop the others.
    return await each_tenant(await _intake_tenants(databases), one, event="intake.pass_failed")


async def _one_pass(
    session: AsyncSession,
    settings: Settings,
    outside: Outside,
    messaging: Callable[[AsyncSession], MessagingService],
    tenant_id: UUID,
    checks: Callable[[AsyncSession], IntakeEligibility] | None = None,
    feed: OrderFeed | None = None,
) -> int:
    store = intake_store(session, outside.files, payments=intake_payments(settings))
    # The client's fax route: a vendor (eFax, Faxage) sends and receives its faxes.
    # The client's website switches (Connections → Logins), each settled once: a client
    # from before them keeps on what it already had working. Bonafide off: no order
    # system for this client, so an order is entered by a person.
    connections = await site_switches(session, portal_logins(settings)).settle(tenant_id)
    if outside.dme is not None and not connections.bonafide_on:
        outside = replace(outside, dme=None)
    vendors = FaxVendors(settings)
    sender = vendors.sender(tenant_id, connections)
    if sender is not None:
        outside = replace(outside, fax=sender)
    engine = Engine(
        store,
        outside,
        lists=intake_lists(session),
        directory=directory_service(session),
        payers=payer_service(session),
        contacts=contact_service(session),
        profiles=profile_service(session),
        policies=policy_service(session),
        authorizations=authorization_service(session),
        messaging=messaging(session),
        billing=DefaultBillingBranch(session),
        paperwork=intake_paperwork(session),
        checks=checks(session) if checks is not None else None,
        learning=SqlLearning(session),
    )
    # Stock is held for an order's lines at the schedule step.
    stock = IntakeStock(session)
    engine.stock = stock
    engine.catalogue = InventoryCatalogue(session)
    # New faxes from the mailboxes go to the next person on shift while assignment runs.
    engine.rotation = IntakeFaxRotation(session)
    # When an order was delivered, for the delivery follow-up (off until switched on).
    engine.deliveries = IntakeDeliveredOrders(session)
    # The organization's accuracy switches (t_0088); no row: today's behavior.
    engine.accuracy = SqlAccuracy(session)
    # The recipient check before patient data leaves (off until switched on).
    engine.recipients = IntakeRecipients(session)
    # The referral and document options (t_0101); no row: every option off.
    wire_referrals(engine, session, rules=rule_service(session), text_layer=PdfTextLayer())
    # The payer's approved prescription rules (wave 3), when the organization's switch is on.
    from connect.composition.checks.lists import IntakeRxRequirements

    engine.rx_requirements = IntakeRxRequirements(session)
    # GF1: the payer's class with its plan's, read by the client's rules and its process.
    engine.payer_classes = CoveragePayerClasses(session)
    # GF11: the configured checks the Configured checks stage runs (off by default).
    from connect.composition.intake.configured_checks import IntakeConfiguredChecks

    engine.configured_checks = IntakeConfiguredChecks(session)
    # GF15: the order system's patient and document steps, for a partial hand-over.
    from connect.composition.intake.order_system import intake_order_system

    engine.order_system = intake_order_system(session, outside.dme)
    # No transaction is held open across the document reader or the model: the worker
    # role's idle limit is 60 s, and a long fax takes longer to read.
    engine.commit = session.commit
    # Voice AI calls: the engine queues one by itself only at Automatic.
    calls = wire_calls(
        engine,
        store,
        SqlCalls(session),
        outside,
        contacts=contact_service(session),
        deliveries=IntakeDeliveries(session),
        # The organization's own default voice scripts, when it has them.
        words=library_service(session),
    )
    checkpoint = _checkpoint(session)
    total = 0
    agent = await store.agent(tenant_id)
    # Faxes are read only from the mailbox the client named, and only where they can be
    # kept. A mailbox that cannot be read never stops the orders from moving.
    vendor_inbox = vendors.inbox(tenant_id, connections) if keeps_files(outside) else None
    if agent is not None and vendor_inbox is not None:
        try:
            taken = await FaxCollector(store, engine).collect(
                tenant_id, vendor_inbox, checkpoint=checkpoint, vendor=connections
            )
            total += taken.received
            await checkpoint.keep()
        except OutsideSystemError as error:
            checkpoint.failures.append(error)
            await checkpoint.undo()
            log.warning("intake.fax_vendor_unread", error=type(error).__name__)
    elif (
        agent is not None
        and not connections.vendor
        and (fax_from := await _fax_mailbox(session, settings, tenant_id, agent.settings))[0]
        and keeps_files(outside)
    ):
        try:
            inbox = await fax_inbox(
                session, settings, tenant_id, fax_from[0], fax_from[1], source=fax_from[2]
            )
            if inbox is not None:
                try:
                    taken = await FaxCollector(store, engine).collect(
                        tenant_id, inbox, checkpoint=checkpoint
                    )
                    total += taken.received
                finally:
                    await keep_rotated(session, settings, tenant_id, inbox)
                    # The new refresh token and the mailbox cursor are kept at once.
                    await checkpoint.keep()
        except (MailboxAuthError, ServiceUnavailableError, OutsideSystemError) as error:
            checkpoint.failures.append(error)
            await checkpoint.undo()
            log.warning("intake.inbox_unread", error=type(error).__name__)
        except Exception as error:
            checkpoint.failures.append(error)
            await checkpoint.undo()
            log.warning("intake.inbox_failed", error=type(error).__name__)
    # Intake mail (referrals and the like): the mailbox switched on for it on the
    # Mailboxes screen, read through the same Graph mail port. It never stops the pass.
    if agent is not None and keeps_files(outside):
        total += await _read_intake_mail(session, settings, tenant_id, store, engine, checkpoint)
    # Orders from Parachute, when the client switched it on. A feed that cannot answer
    # is kept as the last pull's problem and never stops the pass.
    if agent is not None and feed is not None and connections.parachute_on and keeps_files(outside):
        pulled = await OrderPuller(store, engine, SqlConnections(session)).pull(
            tenant_id, feed, checkpoint=checkpoint
        )
        total += pulled.taken
        await checkpoint.keep()
    # Registrations sent through the referral portal become referral packets, like a fax.
    if agent is not None and keeps_files(outside):
        total += await referral_handover(session, engine, store, outside).hand_over(
            tenant_id, checkpoint
        )
        await checkpoint.keep()
    total += await engine.run_due(tenant_id, checkpoint=checkpoint)
    # Delivery reports `messaging` recorded on Intake's messages: a failed or unknown
    # delivery goes to a person before the next attempt (when delivery review is on).
    await engine.delivery_reports(tenant_id, checkpoint=checkpoint)
    await checkpoint.keep()
    # Stock held for an order whose case was closed is given back.
    await release_closed(store, stock, tenant_id, now=utcnow())
    await checkpoint.keep()
    # Calls whose time has come are placed; finished ones are read and checked.
    if outside.voice is not None:
        await calls.collect(tenant_id, checkpoint=checkpoint)
    # The client's own process: a step over its time limit is said once, and rules that
    # fire after waiting in a step are carried out. Each order is its own unit. On the
    # built-in process, only when the organization switched its step times on.
    await engine.time_limits(tenant_id, checkpoint=checkpoint)
    # Only when the organization switched the delay notice on: a patient whose order has
    # waited at one step for its days is told once, through the one sending path.
    await engine.delay_notices(tenant_id, checkpoint=checkpoint)
    # Only when the organization switched the delivery follow-up on: a patient whose order
    # was delivered its days ago is asked once how it is going.
    await engine.delivery_follow_ups(tenant_id, checkpoint=checkpoint)
    await engine.monitor(tenant_id)
    await checkpoint.keep()
    # The retention job: only while the organization switched it on, with its own
    # periods. It deletes fax files and finished orders' read values, and is audited.
    try:
        await ReferralDesk(
            store,
            engine,
            SqlOptions(session),
            retention=SqlRetention(session),
            files=cast(FileRemover, outside.files) if hasattr(outside.files, "delete") else None,
            audit=SqlAuditLog(session),
        ).run_retention(tenant_id)
        await checkpoint.keep()
    except Exception as error:
        checkpoint.failures.append(error)
        await checkpoint.undo()
        log.warning("intake.retention_failed", error=type(error).__name__)
    # Only when the client switched on automatic compliance requests.
    await ComplianceDesk(store, engine, outside).auto(tenant_id, checkpoint=checkpoint)
    # Orders saved before their list columns were kept (t_0061) get them, a few hundred a
    # pass, so the lists stop opening them. Only those columns are written.
    try:
        await store.fill_list_columns(tenant_id, limit=LIST_FILL)
        await checkpoint.keep()
    except Exception as error:
        checkpoint.failures.append(error)
        await checkpoint.undo()
        log.warning("intake.list_columns_failed", error=type(error).__name__)
    if checkpoint.failures:
        # Everything else was done and kept. The mailbox that was not read and the units
        # that were taken back are tried again on the next pass; until then the
        # organization counts as failed, so the run does not pass for a clean one.
        raise ItemsFailed(handled=total, failed=len(checkpoint.failures)) from (
            checkpoint.failures[0]
        )
    return total
