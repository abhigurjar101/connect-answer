"""Composition root for the intake routes.

The host builds one `IntakeRuntime` per process. It carries what intake needs from outside
itself: a person's role in a tenant, whether the tenant pays for the employee, the outside
systems, and the signer for patient links. So this module imports no other module.
"""

from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from typing import Annotated, cast
from uuid import UUID

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from connect.integrations.ports import DmeSystem, FaxSender
from connect.modules.intake.application.accuracy import AccuracyDesk
from connect.modules.intake.application.authorizations import AuthorizationDesk
from connect.modules.intake.application.board import OrderBoard
from connect.modules.intake.application.board_views import BoardViews
from connect.modules.intake.application.calls import IntakeCalls, VoiceWords, wire_calls
from connect.modules.intake.application.communications import MessageDesk
from connect.modules.intake.application.compliance import ComplianceDesk
from connect.modules.intake.application.configured_checks import ConfiguredChecksDesk
from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.doctor_requests import RequestDesk
from connect.modules.intake.application.endpoint import EndpointDesk
from connect.modules.intake.application.engine import Engine
from connect.modules.intake.application.identity import ListIdentity
from connect.modules.intake.application.lists import CaseIndex
from connect.modules.intake.application.matches import MatchDesk
from connect.modules.intake.application.numbers import Figures, IntakeNumbers
from connect.modules.intake.application.pages import PageTools
from connect.modules.intake.application.patient import (
    LinkTerms,
    PatientDesk,
    expiry_of,
    link_message,
)
from connect.modules.intake.application.ports import (
    Appointments,
    Authorizations,
    BillingBranch,
    CaseStages,
    Catalogue,
    ConfiguredChecks,
    Contacts,
    Deliveries,
    Directory,
    Documents,
    EligibilityChecks,
    EligibilityResults,
    FaxRotation,
    FeeSchedule,
    ListValues,
    Messaging,
    OrderPaperwork,
    Orders,
    OrderSystemSteps,
    Outside,
    PatientPayments,
    PatientProfiles,
    PayerClasses,
    Payers,
    Policies,
    RecipientCheck,
    Rules,
    RxRequirements,
    StockHolds,
    Workers,
    WorkQueue,
)
from connect.modules.intake.application.process_desk import ProcessDesk
from connect.modules.intake.application.qualification_rules import QualificationRules
from connect.modules.intake.application.quality import OpportunityDesk, QualityDesk
from connect.modules.intake.application.queues import QueueDesk
from connect.modules.intake.application.ready import ReadyDesk
from connect.modules.intake.application.referral_ports import FileRemover, TextLayer
from connect.modules.intake.application.referrals import DirectoryReceiptGate, ReferralDesk
from connect.modules.intake.application.splits import SplitDesk
from connect.modules.intake.application.steps import PatientSteps
from connect.modules.intake.infrastructure.accuracy_repository import SqlAccuracy
from connect.modules.intake.infrastructure.board_view_repository import SqlBoardViews
from connect.modules.intake.infrastructure.call_repository import SqlCalls
from connect.modules.intake.infrastructure.learning_repository import SqlLearning
from connect.modules.intake.infrastructure.referral_repository import (
    SqlFlags,
    SqlOptions,
    SqlReceipts,
    SqlRetention,
    wire_referrals,
)
from connect.modules.intake.infrastructure.report_pdf import PillowReportPrinter
from connect.modules.intake.infrastructure.repository import SqlStore
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import granted_level
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import (
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
)
from connect.platform.config.settings import Settings
from connect.platform.messaging.business_events import OutboxBusinessEvents
from connect.platform.messaging.outbox import SqlOutbox
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import INTAKE_PATIENT_IDENTITY, Level
from connect.platform.security.policies import require_tenant_access
from connect.platform.tenancy.context import apply_session_context, role_enforces_rls

# The Intake employee's key in the AI employee list.
EMPLOYEE_KEY = "intake"
NOT_PAID = "Intake is not switched on for your organization yet. Contact Connect Answer."
LINK_PURPOSE = "intake-link"


@dataclass(frozen=True, slots=True)
class IntakeRuntime:
    # A person's role in a tenant ("owner", "admin", "member"), or None.
    member_role: Callable[[AsyncSession, UUID, UUID], Awaitable[str | None]]
    # Whether the tenant is paying for the AI employee with this key. Billing owns that.
    has_employee: Callable[[AsyncSession, UUID, str], Awaitable[bool]]
    # The systems outside Connect Answer. One that is missing is "not connected".
    outside: Outside
    # A client's own values for Intake's dropdown lists, on the tenant's session. The
    # shared `reference` module keeps them.
    lists: Callable[[AsyncSession], ListValues]
    # The doctors and facilities, on the tenant's session. The shared `directory` module
    # keeps them.
    directory: Callable[[AsyncSession], Directory]
    # The payers, on the tenant's session. The shared `coverage` module keeps them.
    payers: Callable[[AsyncSession], Payers]
    # The patients and their medical part, on the tenant's session. The shared `contacts`
    # module keeps them.
    contacts: Callable[[AsyncSession], Contacts]
    profiles: Callable[[AsyncSession], PatientProfiles]
    # A patient's policies, the eligibility results of the cases and the authorizations of
    # the orders, on the tenant's session. The shared `coverage` module keeps them.
    policies: Callable[[AsyncSession], Policies]
    eligibility: Callable[[AsyncSession], EligibilityResults]
    authorizations: Callable[[AsyncSession], Authorizations]
    # A fax's file and its page versions, on the tenant's session. The shared `documents`
    # module keeps them.
    documents: Callable[[AsyncSession], Documents]
    # The orders, their items and their medical part, on the tenant's session. The shared
    # `orders` module keeps them.
    orders: Callable[[AsyncSession], Orders]
    # The "Needs you" items, notes and mailbox seen marks, on the tenant's session. The
    # shared `workqueue` module keeps them.
    workqueue: Callable[[AsyncSession], WorkQueue]
    # The message wording, the record of messages and the one way a text or email to a
    # patient leaves, on the tenant's session. The shared `messaging` module keeps them.
    messaging: Callable[[AsyncSession], Messaging]
    # The qualification rule sets, on the tenant's session. The shared `rules` module keeps
    # them.
    rules: Callable[[AsyncSession], Rules]
    # The organization's default branch for billing, on the tenant's session. The
    # `tenants` module keeps it. None uses only Intake's own billing provider setting.
    billing: Callable[[AsyncSession], BillingBranch] | None = None
    # Checks the signature on a patient link. None when the server has no secret key.
    verify_link: Callable[[str, str], bool] | None = None
    # The paperwork of Intake's orders, on the tenant's session. The shared `orders`
    # module keeps it. None records nothing.
    paperwork: Callable[[AsyncSession], OrderPaperwork] | None = None
    # Each case stage change, mirrored in the shared `workflows` runtime, on the tenant's
    # session. None mirrors nothing.
    stages: Callable[[AsyncSession], CaseStages] | None = None
    # The setup times, on the tenant's session. The shared `scheduling` module keeps them.
    # None keeps none.
    appointments: Callable[[AsyncSession], Appointments] | None = None
    # The fee schedule, on the tenant's session. The shared `billing` module's pricing
    # keeps it. None: not connected.
    fees: Callable[[AsyncSession], FeeSchedule] | None = None
    # Each case's payment link, on the tenant's session. The shared `billing` module keeps
    # it. None: not connected.
    payment_requests: Callable[[AsyncSession], PatientPayments] | None = None
    # Eligibility checks kept by `coverage`, on the tenant's session. None: the
    # `EligibilityCheck` in `outside`, as before.
    eligibility_checks: Callable[[AsyncSession], EligibilityChecks] | None = None
    # The members who may work intake orders, for the board's assignee picker, on the
    # tenant's session. None: only "take" and "put back" are checked, as before.
    workers: Callable[[AsyncSession], Workers] | None = None
    # Intake's numbers and usage, added up by the tenant's database, on its session.
    # None: the numbers report and usage say they are not set up.
    figures: Callable[[AsyncSession], Figures] | None = None
    # Intake's lists (board, work list, Live, My work, Needs you, the report's open orders
    # and the Numbers tiles) read and counted by the tenant's database, on its session.
    # None: every order is read whole from the store, as before.
    index: Callable[[AsyncSession], CaseIndex] | None = None
    # The client's item catalogue (inventory items), for matching order lines, on the
    # tenant's session. None: lines show as not matched.
    catalogue: Callable[[AsyncSession], Catalogue] | None = None
    # An order's stock, kept by `inventory` through `orders`, held at the schedule step,
    # on the tenant's session. None: no stock is held.
    stock: Callable[[AsyncSession], StockHolds] | None = None
    # A patient's delivered orders, kept by `orders`, for Medicare's supplier call rule on
    # Voice AI patient calls, on the tenant's session. None: nothing delivered is known.
    deliveries: Callable[[AsyncSession], Deliveries] | None = None
    # The client's outgoing fax when it chose a fax vendor (eFax, Faxage), on the
    # tenant's session. None, or an answer of None: the outgoing fax in `outside`.
    fax_for: Callable[[AsyncSession, UUID], Awaitable[FaxSender | None]] | None = None
    # Whether the client's order system (Bonafide) is switched on (Connections → Logins),
    # on the tenant's session. An answer of False: no order system for this client, so an
    # order is entered by a person. None: `outside.dme` as it is.
    order_system_on: Callable[[AsyncSession, UUID], Awaitable[bool]] | None = None
    # The organization's own default voice scripts (Messaging's Voice scripts) for Voice
    # AI patient calls, on the tenant's session. None: the built-in words are said.
    voice_words: Callable[[AsyncSession], VoiceWords] | None = None
    # Automatic assignment of new faxes by shift, kept by `workqueue`, on the tenant's
    # session (3 December 2026). None: a new fax waits for someone to take it.
    rotation: Callable[[AsyncSession], FaxRotation] | None = None
    # The organization's recipient check before patient data leaves, kept by `messaging`, on
    # the tenant's session. None: the fax number floor as before.
    recipients: Callable[[AsyncSession], RecipientCheck] | None = None
    # A PDF's own text layer (the documents module's), read instead of the page pictures
    # when the organization switched that on and it is reliable. None: never used.
    text_layer: TextLayer | None = None
    # The payer's approved prescription rules (`rules`, wave 3), read only when the
    # organization's switch is on. None: the fixed prescription checklist.
    rx_requirements: Callable[[AsyncSession], RxRequirements] | None = None
    # GF1: the payer's class with its plan's (`coverage`), on the tenant's session. None:
    # the payer's own class from the payer list, without its plan's.
    payer_classes: Callable[[AsyncSession], PayerClasses] | None = None
    # GF11: the organization's configured order, payer and custom checks (`orders`,
    # `rules`), run read only by the Configured checks stage, on the tenant's session.
    # None: the stage checks nothing and the preview is not offered.
    configured_checks: Callable[[AsyncSession], ConfiguredChecks] | None = None
    # GF15: the client's order system's patient and document steps (GF16's operations in
    # `integrations`), on the tenant's session, for the connector Intake was given. None: a
    # hand-over of the patient (and documents) only asks a person.
    order_system: Callable[[AsyncSession, DmeSystem | None], OrderSystemSteps] | None = None


def get_intake_runtime(request: Request) -> IntakeRuntime:
    runtime = getattr(request.app.state, "intake", None)
    if not isinstance(runtime, IntakeRuntime):
        raise ServiceUnavailableError("the Intake employee is not configured")
    return runtime


@dataclass(frozen=True, slots=True)
class ClientIntake:
    tenant_id: UUID
    actor: Actor
    desk: IntakeDesk
    # Whether the organization is paying for the employee. Without it, look only.
    paid: bool
    # Pictures of fax pages, and fixing a fax before it is worked.
    pages: PageTools
    # Message wording, the messages on an order, sending later, the order status form.
    messages: MessageDesk
    # The patient's steps on the secure link, as staff see them on the order.
    steps: PatientSteps | None = None
    # The compliance monitor.
    compliance: ComplianceDesk | None = None
    # An order's prior authorizations, their log, calls and packets.
    auths: AuthorizationDesk | None = None
    # The client's own processes: list, plain words, checking and trying a draft.
    processes: ProcessDesk | None = None
    # Medicare's LCDs beside the qualification rules, and the drafted base rule sets.
    qualification: QualificationRules | None = None
    # The order board: filters, search, progress and who an order can be assigned to.
    board: OrderBoard | None = None
    # The numbers report for a period, and usage by day.
    numbers: IntakeNumbers | None = None
    # Reviewing how a fax was split: patients, documents, pages.
    splits: SplitDesk | None = None
    # Matches and decisions, the item catalogue and the document filing map.
    matches: MatchDesk | None = None
    # The request to the doctor on an order, and the outbox of every order.
    requests: RequestDesk | None = None
    # Accuracy, learning from corrections, audits and the Shadow comparison.
    quality: QualityDesk | None = None
    # Sales opportunities from the documented diagnoses.
    opportunities: OpportunityDesk | None = None
    # Voice AI calls to patients and payers, and their settings.
    calls: IntakeCalls | None = None
    # People's queues, filing on an existing order, match and item details.
    queues: QueueDesk | None = None
    # The case header, the indexing draft, the clean order check and the message preview.
    ready: ReadyDesk | None = None
    # Whether the work list and the board may show patients' full names, and the audit
    # entry when they do (W6). Without it, initials.
    identity: ListIdentity | None = None
    # The board's saved views: mine and the team's shared ones (on the server, 1 Dec 2026).
    views: BoardViews | None = None
    # The accuracy switches with their preview, an order's accuracy panel, and
    # cancelling the remaining attempts (master prompt v4, workstream 7).
    accuracy: AccuracyDesk | None = None
    # GF11: the Configured checks stage's switch and its preview.
    configured: ConfiguredChecksDesk | None = None
    # GF15: where the AI stops, the hand-over scope and the person's task after it.
    endpoint: EndpointDesk | None = None
    # The referral and document options, fax flags, receipt confirmations, documents not
    # needed, retention, the eligibility report and per-payer applicability (wave 3).
    referrals: ReferralDesk | None = None


class GrantedIdentity:
    """Full patient identity on a list (W6): `intake.patient_identity` at read, alone, by the
    same rules as a route's check (decision of 1 December 2026, P29). Working orders
    (`intake.orders` write) no longer shows names by itself, so a deny on the person or
    their role hides names even from someone who works orders."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def allowed(self, user_id: UUID) -> bool:
        return await granted_level(self._session, user_id, INTAKE_PATIENT_IDENTITY) >= Level.READ


def intake_store(session: AsyncSession, runtime: IntakeRuntime) -> SqlStore:
    """Intake's own tables on the tenant's session, with its cases' eligibility results
    kept by `coverage`, its faxes' files by `documents`, its orders by `orders`, its
    items and notes by `workqueue`, its wording and messages by `messaging` and its rule
    sets by `rules`."""
    return SqlStore(
        session,
        runtime.eligibility(session),
        runtime.documents(session),
        runtime.orders(session),
        runtime.workqueue(session),
        runtime.messaging(session),
        runtime.rules(session),
        runtime.stages(session) if runtime.stages is not None else None,
        appointments=runtime.appointments(session) if runtime.appointments is not None else None,
        fees=runtime.fees(session) if runtime.fees is not None else None,
        payments=(
            runtime.payment_requests(session) if runtime.payment_requests is not None else None
        ),
    )


def build_desks(
    session: AsyncSession,
    runtime: IntakeRuntime,
    link: LinkTerms | None = None,
    *,
    fax: FaxSender | None = None,
    order_system: bool = True,
    commit: Callable[[], Awaitable[None]] | None = None,
) -> tuple[IntakeDesk, PatientDesk, Engine]:
    """With `commit` (a request that owns its session) the engine ends the transaction
    before each slow outside call on the reading path; without it the caller's
    transaction is left whole."""
    store = intake_store(session, runtime)
    outside = replace(runtime.outside, fax=fax) if fax is not None else runtime.outside
    if not order_system:
        # Bonafide switched off for this client: the handover goes to a person.
        outside = replace(outside, dme=None)
    engine = Engine(
        store,
        outside,
        lists=runtime.lists(session),
        directory=runtime.directory(session),
        payers=runtime.payers(session),
        contacts=runtime.contacts(session),
        profiles=runtime.profiles(session),
        policies=runtime.policies(session),
        authorizations=runtime.authorizations(session),
        messaging=runtime.messaging(session),
        billing=runtime.billing(session) if runtime.billing else None,
        paperwork=runtime.paperwork(session) if runtime.paperwork else None,
        checks=runtime.eligibility_checks(session) if runtime.eligibility_checks else None,
        learning=SqlLearning(session),
    )
    # Voice AI calls, on the engine so its items offer them.
    wire_calls(
        engine,
        store,
        SqlCalls(session),
        outside,
        contacts=runtime.contacts(session),
        deliveries=runtime.deliveries(session) if runtime.deliveries is not None else None,
        words=runtime.voice_words(session) if runtime.voice_words is not None else None,
    )
    # Stock for an order's lines, held at the schedule step with the item catalogue.
    engine.stock = runtime.stock(session) if runtime.stock is not None else None
    engine.catalogue = runtime.catalogue(session) if runtime.catalogue is not None else None
    engine.rotation = runtime.rotation(session) if runtime.rotation is not None else None
    # The organization's accuracy switches (t_0088); no row: today's behavior.
    engine.accuracy = SqlAccuracy(session)
    # The referral and document options (t_0101); no row: every option off.
    wire_referrals(engine, session, rules=runtime.rules(session), text_layer=runtime.text_layer)
    # Connect Intelligence's events, on the tenant's outbox in the same transaction.
    engine.events = OutboxBusinessEvents(SqlOutbox(session))
    # The recipient check (off for every organization until switched on).
    engine.recipients = runtime.recipients(session) if runtime.recipients is not None else None
    # The payer's approved prescription rules, when the organization's switch is on.
    engine.rx_requirements = (
        runtime.rx_requirements(session) if runtime.rx_requirements is not None else None
    )
    # GF1: the payer's class with its plan's, read by the client's rules and its process.
    engine.payer_classes = (
        runtime.payer_classes(session) if runtime.payer_classes is not None else None
    )
    # GF11: the configured checks the Configured checks stage runs (off by default).
    engine.configured_checks = (
        runtime.configured_checks(session) if runtime.configured_checks is not None else None
    )
    # GF15: the order system's patient and document steps, for a partial hand-over.
    engine.order_system = (
        runtime.order_system(session, outside.dme) if runtime.order_system is not None else None
    )
    # No transaction is held open across the document reader or the model (15 s limit).
    engine.commit = commit
    return (
        IntakeDesk(
            store,
            engine,
            files=outside.files,
            workers=runtime.workers(session) if runtime.workers is not None else None,
            audit=SqlAuditLog(session),
            index=runtime.index(session) if runtime.index is not None else None,
        ),
        PatientDesk(store, engine, commit=session.commit, outside=outside, link=link),
        engine,
    )


async def get_client_intake(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[IntakeRuntime, Depends(get_intake_runtime)],
) -> AsyncIterator[ClientIntake]:
    """For a tenant's own people. Organization type is not checked: any business that
    takes in orders on paper can hire the Intake employee."""
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to use Intake")
    require_tenant_access(principal, tenant_id)
    databases = get_databases(settings)
    control = databases.control_plane()
    try:
        if not await role_enforces_rls(control):
            raise ServiceUnavailableError("database role bypasses row-level security")
        await apply_session_context(
            control, principal_kind="client", tenant_id=tenant_id, tenant_ids=principal.tenant_ids
        )
        role = await runtime.member_role(control, tenant_id, principal.user_id)
        paid = await runtime.has_employee(control, tenant_id, EMPLOYEE_KEY)
        await control.rollback()
    finally:
        await control.close()
    if role is None:
        raise PermissionDeniedError("tenant access denied")
    async with databases.tenant(tenant_id) as session:
        try:
            fax = await runtime.fax_for(session, tenant_id) if runtime.fax_for else None
            order_system = (
                await runtime.order_system_on(session, tenant_id)
                if runtime.order_system_on is not None and runtime.outside.dme is not None
                else True
            )
            desk, _patients, engine = build_desks(
                session, runtime, fax=fax, order_system=order_system, commit=session.commit
            )
            yield ClientIntake(
                tenant_id=tenant_id,
                actor=Actor(user_id=principal.user_id, administrator=role in ("owner", "admin")),
                desk=desk,
                paid=paid,
                pages=PageTools(intake_store(session, runtime), engine, runtime.outside),
                messages=MessageDesk(intake_store(session, runtime), engine),
                steps=PatientSteps(intake_store(session, runtime), engine, runtime.outside),
                ready=ReadyDesk(intake_store(session, runtime), engine),
                compliance=ComplianceDesk(intake_store(session, runtime), engine, runtime.outside),
                auths=AuthorizationDesk(intake_store(session, runtime), engine),
                processes=ProcessDesk(
                    intake_store(session, runtime), engine, rules=runtime.rules(session)
                ),
                qualification=QualificationRules(
                    intake_store(session, runtime), runtime.rules(session)
                ),
                numbers=IntakeNumbers(
                    intake_store(session, runtime),
                    runtime.figures(session) if runtime.figures is not None else None,
                    index=runtime.index(session) if runtime.index is not None else None,
                ),
                board=OrderBoard(
                    intake_store(session, runtime),
                    engine,
                    workers=runtime.workers(session) if runtime.workers is not None else None,
                    index=runtime.index(session) if runtime.index is not None else None,
                ),
                requests=RequestDesk(intake_store(session, runtime), engine),
                splits=SplitDesk(
                    intake_store(session, runtime), engine, audit=SqlAuditLog(session)
                ),
                matches=MatchDesk(
                    intake_store(session, runtime),
                    engine.matches,
                    directory=engine.directory,
                    catalogue=runtime.catalogue(session) if runtime.catalogue else None,
                    audit=SqlAuditLog(session),
                ),
                quality=(
                    quality := QualityDesk(
                        intake_store(session, runtime),
                        SqlLearning(session),
                        files=runtime.outside.files,
                        rules=runtime.rules(session),
                    )
                ),
                opportunities=OpportunityDesk(
                    intake_store(session, runtime), SqlLearning(session), engine, quality
                ),
                calls=engine.calls if isinstance(engine.calls, IntakeCalls) else None,
                queues=QueueDesk(
                    intake_store(session, runtime),
                    engine,
                    desk,
                    workers=runtime.workers(session) if runtime.workers is not None else None,
                    matches=MatchDesk(
                        intake_store(session, runtime),
                        engine.matches,
                        directory=engine.directory,
                        catalogue=runtime.catalogue(session) if runtime.catalogue else None,
                        audit=SqlAuditLog(session),
                    ),
                    audit=SqlAuditLog(session),
                ),
                identity=ListIdentity(GrantedIdentity(session), SqlAuditLog(session), tenant_id),
                views=BoardViews(SqlBoardViews(session)),
                referrals=ReferralDesk(
                    intake_store(session, runtime),
                    engine,
                    SqlOptions(session),
                    flags=SqlFlags(session),
                    receipts=SqlReceipts(session),
                    retention=SqlRetention(session),
                    files=cast(FileRemover, runtime.outside.files)
                    if hasattr(runtime.outside.files, "delete")
                    else None,
                    gate=DirectoryReceiptGate(engine.directory),
                    fax=fax or runtime.outside.fax,
                    printer=PillowReportPrinter(),
                    audit=SqlAuditLog(session),
                ),
                accuracy=AccuracyDesk(
                    intake_store(session, runtime),
                    engine,
                    SqlAccuracy(session),
                    audit=SqlAuditLog(session),
                ),
                configured=ConfiguredChecksDesk(
                    intake_store(session, runtime), engine, audit=SqlAuditLog(session)
                ),
                endpoint=EndpointDesk(intake_store(session, runtime), audit=SqlAuditLog(session)),
            )
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def get_paid_intake(client: Annotated[ClientIntake, Depends(get_client_intake)]) -> ClientIntake:
    """For every route that does something. Looking needs no payment; acting does."""
    if not client.paid:
        raise PermissionDeniedError(NOT_PAID)
    return client


@asynccontextmanager
async def tenant_session(settings: Settings, tenant_id: UUID) -> AsyncGenerator[AsyncSession]:
    """A session for one organization where nobody is signed in: a patient link, or the
    background pass. The caller has already established which organization it is."""
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise


def verify_patient_link(
    tenant_id: UUID,
    case_id: UUID,
    purpose: str,
    s: str,
    runtime: Annotated[IntakeRuntime, Depends(get_intake_runtime)],
    e: int | None = None,
) -> LinkTerms:
    """For a patient who followed a link. The signature is the only way in: without a
    valid one the answer is the same as for a link that never existed. Every patient
    route depends on this, so a test that puts its own desk in place still checks it.

    `e` is when the link stops working. The signature covers it, so it cannot be moved.
    A link from before links carried it has no `e`. Whether the time has passed is
    decided with the order, by the patient desk, so an expired link can say so."""
    terms = expiry_of(e)
    if (
        terms is None
        or runtime.verify_link is None
        or not runtime.verify_link(link_message(tenant_id, case_id, purpose, e), s)
    ):
        raise NotFoundError("this link is not valid")
    return terms


async def get_patient_desk(
    tenant_id: UUID,
    link: Annotated[LinkTerms, Depends(verify_patient_link)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[IntakeRuntime, Depends(get_intake_runtime)],
) -> AsyncIterator[PatientDesk]:
    """The patient desk, once the link is verified."""
    async with tenant_session(settings, tenant_id) as session:
        order_system = (
            await runtime.order_system_on(session, tenant_id)
            if runtime.order_system_on is not None and runtime.outside.dme is not None
            else True
        )
        _desk, patients, _engine = build_desks(session, runtime, link, order_system=order_system)
        yield patients
