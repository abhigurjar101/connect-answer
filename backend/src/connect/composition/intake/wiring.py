"""What the Intake employee is given by the hosts: file storage, patient links and the
systems outside Connect Answer.

No outside system is connected yet. Each one needs an account and an agreement with the
client first (the document reader, eligibility, text messages, outgoing fax, the client's
order system). Until then a step that needs one becomes a "Needs you" item. On a
developer's machine, simulators stand in so the whole workflow can be seen with synthetic
faxes. Texts and emails to patients leave only through `messaging` (see
`composition/messaging/wiring.py`), which holds the provider.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import date, datetime
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.ai.wiring import azure_model
from connect.composition.billing.payments import has_employee, member_role_for
from connect.composition.billing.wiring import (
    IntakeFees,
    build_payment_provider,
    card_services,
    payment_services,
)
from connect.composition.contacts.wiring import contact_service, profile_service
from connect.composition.coverage.eligibility import intake_eligibility
from connect.composition.coverage.wiring import (
    CoveragePayerClasses,
    authorization_service,
    eligibility_service,
    payer_service,
    policy_service,
)
from connect.composition.directory.wiring import directory_service
from connect.composition.documents.wiring import NoFiles, document_service, object_store
from connect.composition.intake.browser import build_process_agents, build_same_similar
from connect.composition.intake.catalogue import InventoryCatalogue
from connect.composition.intake.connections import fax_sender_for, order_system_on
from connect.composition.intake.figures import intake_figures
from connect.composition.intake.index import intake_index
from connect.composition.intake.stock import IntakeDeliveries, IntakeStock
from connect.composition.intake.workers import IntakeWorkers
from connect.composition.messaging.email import build_email_sender
from connect.composition.messaging.library import library_service
from connect.composition.messaging.mail import build_microsoft_mail
from connect.composition.messaging.recipients import IntakeRecipients
from connect.composition.messaging.wiring import messaging_service, messaging_services
from connect.composition.orders.wiring import order_service, paperwork_service
from connect.composition.reference.wiring import hcpcs_reference, owner_lists
from connect.composition.rules.wiring import rule_service
from connect.composition.scheduling.wiring import intake_appointments
from connect.composition.tenants.branches import DefaultBillingBranch
from connect.composition.workflows.wiring import IntakeCaseStages
from connect.composition.workqueue.rotations import IntakeFaxRotation
from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.availity.configurations import (
    DEFAULT_CONFIGURATIONS_URL,
    AvailityConfigurations,
)
from connect.integrations.availity.connection import AvailityConnection
from connect.integrations.availity.service_reviews import (
    DEFAULT_SERVICE_REVIEWS_URL,
    AvailityServiceReviews,
)
from connect.integrations.dme.bonafide import BonafideBrowser
from connect.integrations.dme.fake_emr import try_it_emr
from connect.integrations.dme.logins import SecretStoreLogins
from connect.integrations.documents.azure import AzureDocumentReader
from connect.integrations.documents.pages import DocumentPages
from connect.integrations.documents.text import PdfTextLayer
from connect.integrations.eligibility.availity import AvailityEligibility
from connect.integrations.email.graph_mailbox import GraphAppFaxMailbox
from connect.integrations.email.microsoft import MicrosoftMailClient
from connect.integrations.npi.nppes import build_nppes
from connect.integrations.npi.order_referring import build_order_referring
from connect.integrations.ports import (
    AuthorizationRequest,
    AuthorizationStatus,
    DmeSystem,
    FaxAttachment,
    FaxInbox,
    FaxMail,
    LanguageModel,
    NotConnected,
    OutboundVoice,
    PriorAuthorization,
)
from connect.integrations.telephony.vapi.client import VapiOutboundVoice
from connect.modules.billing.application.card_on_file import ArrangementView, CardOnFileService
from connect.modules.billing.application.payments import PatientAccountService
from connect.modules.billing.domain.card_on_file import AgreementIn
from connect.modules.billing.domain.payments import INTAKE_CASE, PaymentRequest
from connect.modules.coverage.domain.lists import OWNER as COVERAGE_LISTS
from connect.modules.directory.domain.lists import OWNER as DIRECTORY_LISTS
from connect.modules.documents.domain.lists import OWNER as DOCUMENTS_LISTS
from connect.modules.intake.api.dependencies import LINK_PURPOSE, IntakeRuntime
from connect.modules.intake.application.patient import link_message
from connect.modules.intake.application.ports import (
    CallReader,
    ConfiguredChecks,
    Files,
    OrderSystemSteps,
    Outside,
    RxRequirements,
)
from connect.modules.intake.domain.card_payments import (
    ArrangedCharge,
    CardArrangement,
    CardStart,
)
from connect.modules.intake.domain.lists import OWNER as INTAKE_LISTS
from connect.modules.intake.domain.setup import Payment
from connect.modules.intake.infrastructure.call_extractor import ModelCallExtractor
from connect.modules.intake.infrastructure.call_simulator import (
    RuleCallExtractor,
    SimulatedVoice,
)
from connect.modules.intake.infrastructure.form_pdf import PillowFormPrinter
from connect.modules.intake.infrastructure.model_reader import ModelFieldReader, PageImageReader
from connect.modules.intake.infrastructure.model_sorter import ModelPageSorter
from connect.modules.intake.infrastructure.repository import SqlStore
from connect.modules.intake.infrastructure.simulators import (
    KeywordSorter,
    LabelReader,
    Outbox,
    SimulatedAuthorization,
    SimulatedDme,
    SimulatedEligibility,
    TextWords,
)
from connect.modules.orders.application.paperwork import PaperworkService
from connect.modules.orders.domain.lists import OWNER as ORDERS_LISTS
from connect.modules.orders.domain.paperwork import requested_how_of
from connect.modules.outreach.infrastructure.repository import SqlMailboxStore
from connect.modules.workqueue.domain.lists import OWNER as WORKQUEUE_LISTS
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import Databases, build_secret_store
from connect.platform.security.secrets import SecretBox, build_secret_box

log = structlog.get_logger(__name__)


def keeps_files(outside: Outside) -> bool:
    """Whether faxes can be kept here. Without file storage no fax email is read: each
    one would only fail."""
    return not isinstance(outside.files, NoFiles)


def _links(settings: Settings, box: SecretBox | None) -> Callable[[UUID, UUID, str, datetime], str]:
    def link(tenant_id: UUID, case_id: UUID, purpose: str, expires: datetime) -> str:
        if box is None:
            raise NotConnected("Patient links need the server's secret key")
        ends = int(expires.timestamp())
        signature = box.sign(LINK_PURPOSE, link_message(tenant_id, case_id, purpose, ends))
        base = settings.web_base_url.rstrip("/")
        return f"{base}/p/intake/{tenant_id}/{case_id}/{purpose}?s={signature}&e={ends}"

    return link


class AuthorizationRoutes:
    """`PriorAuthorization` by the payer's route: each route goes to the system connected
    for it, and any other to the fallback (the simulator on a developer's machine). A route
    with neither is "not connected", which the engine turns into a task for a person."""

    def __init__(
        self,
        by_route: dict[str, PriorAuthorization],
        fallback: PriorAuthorization | None = None,
    ) -> None:
        self._by_route = by_route
        self._fallback = fallback

    def _for(self, route: str) -> PriorAuthorization:
        found = self._by_route.get(route) or self._fallback
        if found is None:
            raise NotConnected(f"Prior authorization by {route or 'this route'} is not connected")
        return found

    def submit(self, request: AuthorizationRequest) -> AuthorizationStatus:
        return self._for(request.route).submit(request)

    def status(self, *, route: str, reference: str) -> AuthorizationStatus:
        return self._for(route).status(route=route, reference=reference)


def build_authorization(
    settings: Settings, connection: AvailityConnection
) -> PriorAuthorization | None:
    """Availity's service reviews for payers on the `availity` route once the plan has
    them; the simulator for the rest on a developer's machine; elsewhere nothing more. Each
    payer's rules come from Availity's Configurations API, through the same connection."""
    local = settings.env == "local"
    coverages = settings.availity_coverages_url.strip().rstrip("/")
    beside = f"{coverages.rsplit('/', 1)[0]}/configurations" if coverages else ""
    configurations = AvailityConfigurations(
        connection=connection,
        configurations_url=settings.availity_configurations_url
        or beside
        or DEFAULT_CONFIGURATIONS_URL,
    )
    reviews = AvailityServiceReviews(
        connection=connection,
        service_reviews_url=settings.availity_service_reviews_url or DEFAULT_SERVICE_REVIEWS_URL,
        configurations=configurations,
        enabled=settings.availity_service_reviews_enabled,
        mock_scenario=settings.availity_service_reviews_mock_scenario,
    )
    by_route: dict[str, PriorAuthorization] = {"availity": reviews} if reviews.configured else {}
    fallback: PriorAuthorization | None = SimulatedAuthorization() if local else None
    if not by_route and fallback is None:
        return None
    return AuthorizationRoutes(by_route, fallback)


def build_dme(settings: Settings) -> DmeSystem | None:
    """The client's own order system. Bonafide through the browser worker when it is
    switched on and its address is set (each client's login comes from the secret store);
    the simulator on a developer's machine; elsewhere nothing, which the engine turns into
    a task for a person."""
    if settings.intake_bonafide_enabled and settings.intake_bonafide_base_url.strip():
        return BonafideBrowser(
            base_url=settings.intake_bonafide_base_url.strip(),
            logins=SecretStoreLogins(build_secret_store(settings), "bonafide"),
            step_timeout_s=settings.intake_bonafide_step_timeout_seconds,
            total_timeout_s=settings.intake_bonafide_total_timeout_seconds,
            headless=settings.intake_bonafide_headless,
        )
    if settings.env == "local" and settings.intake_dme_try_it:
        return try_it_emr()
    return SimulatedDme() if settings.env == "local" else None


def build_voice(settings: Settings) -> OutboundVoice | None:
    """Intake's Voice AI calls. Vapi when its key, the Intake assistant and the phone number
    are set; the simulator on a developer's machine (it places no call); elsewhere none, and
    no call is offered."""
    vapi = VapiOutboundVoice(
        api_key=settings.vapi_api_key,
        assistant_id=settings.vapi_intake_assistant_id,
        phone_number_id=settings.vapi_phone_number_id,
    )
    if vapi.configured:
        return vapi
    return SimulatedVoice() if settings.env == "local" else None


def build_call_reader(settings: Settings, model: LanguageModel | None) -> CallReader | None:
    """Reads finished calls: the model in our own Azure subscription; on a developer's
    machine without it, fixed patterns for the simulator's scripted calls."""
    if model is not None:
        return ModelCallExtractor(model)
    return RuleCallExtractor() if settings.env == "local" else None


def build_outside(settings: Settings) -> Outside:
    """The outside systems for this environment.

    A system whose details are set is the real one. On a developer's machine the rest are
    simulators; anywhere else the rest are missing, which the engine turns into a task for
    a person.
    """
    box = build_secret_box(settings.secret_key)
    local = settings.env == "local"
    # On a developer's machine doctor requests go to the simulated fax outbox, not by
    # email, unless live sends are switched on: real faxes may be read there.
    email = None if settings.sends_held else build_email_sender(settings)
    rules_reader = LabelReader()
    outbox = Outbox()

    reader = AzureDocumentReader(
        endpoint=settings.intake_document_reader_endpoint,
        headers=lambda: {"Ocp-Apim-Subscription-Key": settings.intake_document_reader_key},
        barcodes=settings.intake_document_reader_barcodes,
    )
    real_words = reader.configured and bool(settings.intake_document_reader_key)
    # Patient data goes only to the model inside our own Azure subscription.
    model = azure_model(settings, employee="intake", feature="documents")
    # One Availity sign-in for coverage checks and service reviews.
    connection = AvailityConnection(
        token_url=settings.availity_token_url,
        client_id=settings.availity_client_id,
        client_secret=settings.availity_client_secret,
    )
    availity = AvailityEligibility(
        token_url=settings.availity_token_url,
        coverages_url=settings.availity_coverages_url,
        client_id=settings.availity_client_id,
        client_secret=settings.availity_client_secret,
        mock_scenario=settings.availity_mock_scenario,
        connection=connection,
    )
    files: Files = object_store(settings)
    # Page pictures and page edits need no account, so they work everywhere.
    pages = DocumentPages()
    by_model = real_words and model is not None
    return Outside(
        files=files,
        link=_links(settings, box),
        words=reader if real_words else TextWords() if local else None,
        # With the document reader and the model, the model sorts and splits the pages and
        # keywords cross-check it; code checks both and sends doubts to a person. Without
        # the model, keywords sort, and a fax they cannot place goes to a person.
        sorter=ModelPageSorter(model)
        if (by_model and model is not None)
        else KeywordSorter()
        if (real_words or local)
        else None,
        check_sorter=KeywordSorter() if (by_model and model is not None) else None,
        first=ModelFieldReader(model)
        if (by_model and model is not None)
        else rules_reader
        if (real_words or local)
        else None,
        # With the document reader and the model, the second reading looks at pictures of
        # the pages and never sees the words. Otherwise it is fixed rules on the words. A
        # field only one reading finds still goes to a person either way.
        second=PageImageReader(model, pages)
        if (by_model and model is not None)
        else rules_reader
        if (real_words or local)
        else None,
        second_reads_words=real_words and not by_model,
        pages=pages,
        editor=pages,
        eligibility=availity if availity.configured else SimulatedEligibility() if local else None,
        same_similar=build_same_similar(settings),
        authorization=build_authorization(settings, connection),
        # The order status form is drawn with Pillow, so it needs no account.
        forms=PillowFormPrinter(),
        email_files=email,
        fax=outbox if local else None,
        dme=build_dme(settings),
        # No payment provider is chosen yet. Without one the office takes payment at setup.
        # On a developer's machine the shared local fake, which billing verifies too.
        payments=build_payment_provider(settings),
        email=email,
        voice=build_voice(settings),
        call_reader=build_call_reader(settings, model),
        # Public data about the ordering practitioner; both off until their setting is set.
        enrollment=build_order_referring(settings.intake_pecos_order_referring_source),
        npi_registry=build_nppes(settings.intake_nppes_url),
        # A process block's browser agent; None while browser agents are switched off.
        process_agents=build_process_agents(settings),
    )


class IntakePayments:
    """Intake's `PatientPayments` port: each case's payment link, kept by billing as a
    payment request on the case. Billing records a payment only from the provider's own
    verified answer."""

    def __init__(
        self, account: PatientAccountService, cards: CardOnFileService | None = None
    ) -> None:
        self._account = account
        self._cards = cards

    # ---- the saved card (CardPayments) -------------------------------------------------

    def ready(self) -> bool:
        return self._cards is not None and self._cards.ready

    async def arrangement(self, tenant_id: UUID, case_id: UUID) -> CardArrangement | None:
        if self._cards is None:
            return None
        found = await self._cards.arrangement_of(tenant_id, INTAKE_CASE, case_id)
        return _arrangement(found) if found is not None else None

    async def start(self, start: CardStart) -> CardArrangement:
        if self._cards is None:
            raise ValidationError("Saving a card is not set up. The office takes payment at setup.")
        made = await self._cards.start(
            start.tenant_id,
            contact_id=start.contact_id,
            record_type=INTAKE_CASE,
            record_id=start.case_id,
            order_id=start.order_id,
            choice=start.choice,
            keep_card=start.keep_card,
            total_cents=start.total_cents,
            count=start.count,
            rental_month_cents=start.rental_month_cents,
            agreements=[
                AgreementIn(a.kind, a.text, a.version, a.name, a.ip, a.user_agent)
                for a in start.accepted
            ],
            description=start.description,
            return_url=start.return_url,
        )
        return _arrangement(made)

    async def settle(self, tenant_id: UUID, case_id: UUID) -> CardArrangement | None:
        if self._cards is None:
            return None
        found = await self._cards.settle(tenant_id, INTAKE_CASE, case_id)
        return _arrangement(found) if found is not None else None

    async def stop(self, tenant_id: UUID, case_id: UUID) -> CardArrangement:
        if self._cards is None:
            raise ValidationError("there are no card charges to stop; call the office")
        return _arrangement(await self._cards.stop_by_patient(tenant_id, INTAKE_CASE, case_id))

    async def of_case(self, tenant_id: UUID, case_id: UUID) -> Payment | None:
        found = await self._account.intake_request(tenant_id, case_id)
        if found is None:
            return None
        return Payment(
            id=found.id,
            tenant_id=found.tenant_id,
            case_id=found.record_id,
            amount_cents=found.amount_cents,
            status=found.status,
            created_at=found.created_at,
            updated_at=found.updated_at,
            session_id=found.session_id,
            url=found.url,
            contact_id=found.contact_id,
        )

    async def save(self, payment: Payment) -> None:
        await self._account.save_intake_request(
            PaymentRequest(
                id=payment.id,
                tenant_id=payment.tenant_id,
                record_type=INTAKE_CASE,
                record_id=payment.case_id,
                amount_cents=payment.amount_cents,
                status=payment.status,
                created_at=payment.created_at,
                updated_at=payment.updated_at,
                session_id=payment.session_id,
                url=payment.url,
                description="Intake",
            ),
            contact_id=payment.contact_id,
        )


def _arrangement(view: ArrangementView) -> CardArrangement:
    a, card = view.arrangement, view.card
    return CardArrangement(
        choice=a.choice,
        status=a.status,
        keep_card=a.keep_card,
        url=a.url,
        charges=tuple(
            ArrangedCharge(c.kind, c.number, c.amount_cents, c.due_on, c.status)
            for c in view.charges
        ),
        brand=card.brand if card else "",
        last4=card.last4 if card else "",
        expiry=card.expiry if card else "",
        rental_month_cents=a.rental_month_cents,
        rental_status=a.rental_status,
        rental_next_on=a.rental_next_on,
        stop_reason=a.stop_reason,
    )


def intake_payments(settings: Settings) -> Callable[[AsyncSession], IntakePayments]:
    """Intake's payment links on a tenant's session, with this environment's provider, and
    the card on file when the provider keeps cards."""
    accounts = payment_services(settings)
    cards = card_services(settings)

    def build(session: AsyncSession) -> IntakePayments:
        return IntakePayments(accounts(session), cards(session))

    return build


def intake_store(
    session: AsyncSession,
    files: Files | None = None,
    *,
    payments: Callable[[AsyncSession], IntakePayments] | None = None,
) -> SqlStore:
    """Intake's own tables on a tenant's session, with its cases' eligibility results kept
    by `coverage`, its faxes' files kept as documents by `documents`, its orders kept
    by `orders`, its items, notes and mailbox marks kept by `workqueue`, and its message
    wording and record of messages kept by `messaging` (which sends nothing from here:
    the engine is given messaging with the provider), its rule sets kept by `rules`,
    each case stage change mirrored in `workflows`, its setup times kept by
    `scheduling`, its fee schedule kept by `billing`'s pricing, and CMS's HCPCS codes
    kept by `reference`."""
    return SqlStore(
        session,
        eligibility_service(session),
        document_service(session, files or NoFiles()),
        order_service(session),
        workqueue_service(session),
        messaging_service(session),
        rule_service(session),
        IntakeCaseStages(session),
        appointments=intake_appointments(session),
        fees=IntakeFees(session),
        payments=payments(session) if payments is not None else None,
        hcpcs=hcpcs_reference(session),
    )


intake_lists = owner_lists(
    INTAKE_LISTS, DIRECTORY_LISTS, COVERAGE_LISTS, DOCUMENTS_LISTS, ORDERS_LISTS, WORKQUEUE_LISTS
)
"""Intake's lists, and the directory's, coverage's, documents' and orders' its screens
show."""


PAPER_KINDS: dict[str, str] = {"prescription": "RX", "cmn": "CMN"}
"""Intake's document kinds that are paperwork of an order, and their paperwork kind."""


class IntakePaperwork:
    """Intake's requests to the doctor and the papers that came back, recorded on the
    order's paperwork in `orders`. A document kind that is not paperwork is left out. A
    paper the orders rules refuse (asked again past the limit, a signed date outside the
    window) is left as it was and logged by kind and order: Intake's work goes on."""

    def __init__(self, paperwork: PaperworkService) -> None:
        self._paperwork = paperwork

    async def asked(
        self,
        tenant_id: UUID,
        order_id: UUID,
        document: str,
        *,
        how: str,
        next_on: date,
        limit: int,
    ) -> None:
        kind = PAPER_KINDS.get(document)
        if kind is None:
            return
        try:
            await self._paperwork.record_asked(
                tenant_id,
                order_id,
                kind,
                how=requested_how_of(how),
                by_module="intake",
                reask_limit=limit,
                next_reask_on=next_on,
            )
        except (ValidationError, ConflictError, NotFoundError) as error:
            log.info(
                "intake.paperwork_not_recorded", kind=kind, order_id=str(order_id), why=str(error)
            )

    async def came_back(
        self,
        tenant_id: UUID,
        order_id: UUID,
        document: str,
        *,
        document_id: UUID,
        signed_on: str,
    ) -> None:
        kind = PAPER_KINDS.get(document)
        if kind is None:
            return
        try:
            day = date.fromisoformat(signed_on) if signed_on else None
        except ValueError:
            day = None
        try:
            await self._paperwork.record_received(
                tenant_id,
                order_id,
                kind,
                document_id=document_id,
                signed_on=day,
                by_module="intake",
            )
        except (ValidationError, ConflictError, NotFoundError) as error:
            log.info(
                "intake.paperwork_not_recorded", kind=kind, order_id=str(order_id), why=str(error)
            )


def intake_paperwork(session: AsyncSession) -> IntakePaperwork:
    """Intake's port to the order paperwork on a tenant's session."""
    return IntakePaperwork(paperwork_service(session))


def _rx_requirements(session: AsyncSession) -> RxRequirements:
    # Imported here: `hosts.list_checks` imports the orders and rules hosts.
    from connect.composition.checks.lists import IntakeRxRequirements

    return IntakeRxRequirements(session)


def _configured_checks(session: AsyncSession) -> ConfiguredChecks:
    # Imported here: it reaches the orders and rules hosts when it runs.
    from connect.composition.intake.configured_checks import IntakeConfiguredChecks

    return IntakeConfiguredChecks(session)


def _order_system(session: AsyncSession, system: DmeSystem | None) -> OrderSystemSteps:
    # Imported here: it reaches the integrations and work queue hosts.
    from connect.composition.intake.order_system import intake_order_system

    return intake_order_system(session, system)


def build_intake_runtime(settings: Settings, databases: Databases) -> IntakeRuntime:
    box = build_secret_box(settings.secret_key)
    outside = build_outside(settings)
    return IntakeRuntime(
        member_role=member_role_for(databases),
        has_employee=has_employee,
        outside=outside,
        lists=intake_lists,
        directory=directory_service,
        payers=payer_service,
        contacts=contact_service,
        profiles=profile_service,
        policies=policy_service,
        eligibility=eligibility_service,
        authorizations=authorization_service,
        documents=lambda session: document_service(session, outside.files),
        orders=order_service,
        workqueue=workqueue_service,
        messaging=messaging_services(settings),
        rules=rule_service,
        paperwork=intake_paperwork,
        stages=IntakeCaseStages,
        appointments=intake_appointments,
        fees=IntakeFees,
        payment_requests=intake_payments(settings),
        eligibility_checks=intake_eligibility(settings),
        billing=DefaultBillingBranch,
        workers=IntakeWorkers,
        figures=intake_figures,
        index=intake_index,
        catalogue=InventoryCatalogue,
        stock=IntakeStock,
        deliveries=IntakeDeliveries,
        rotation=IntakeFaxRotation,
        recipients=IntakeRecipients,
        rx_requirements=_rx_requirements,
        payer_classes=CoveragePayerClasses,
        configured_checks=_configured_checks,
        order_system=_order_system,
        fax_for=lambda session, tenant_id: fax_sender_for(settings, session, tenant_id),
        order_system_on=lambda session, tenant_id: order_system_on(settings, session, tenant_id),
        voice_words=lambda session: library_service(session),
        text_layer=PdfTextLayer(),
        verify_link=(lambda message, signature: box.verify(LINK_PURPOSE, message, signature))
        if box is not None
        else None,
    )


class MicrosoftFaxInbox:
    """The organization's connected Microsoft mailbox, read for faxes."""

    def __init__(
        self, client: MicrosoftMailClient, refresh_token: str, mailbox: str, folder: str = ""
    ) -> None:
        self._client = client
        self._refresh_token = refresh_token
        self._mailbox = mailbox
        self._folder = folder
        # Microsoft hands out a new refresh token now and then; the old one expires.
        self.rotated: list[str] = []

    def fetch(self, *, after: datetime, limit: int) -> Sequence[FaxMail]:
        return self._client.attachments_since(
            refresh_token=self._refresh_token,
            after=after,
            limit=limit,
            mailbox=self._mailbox,
            folder=self._folder,
            rotated=self.rotated.append,
        )

    def files(self, mail: FaxMail) -> Sequence[FaxAttachment]:
        return self._client.fax_files(
            refresh_token=self._refresh_token,
            mailbox=self._mailbox,
            message=mail.ref,
            rotated=self.rotated.append,
        )


def app_fax_inbox(
    settings: Settings, tenant_id: UUID, fax_mailbox: str, fax_folder: str = ""
) -> GraphAppFaxMailbox | None:
    """The fax mailbox read with our own Entra app, or None when the app is not set up or
    may not read this mailbox for this organization (`intake_fax_app_mailboxes`)."""
    if not settings.fax_app_may_read(str(tenant_id), fax_mailbox):
        return None
    inbox = GraphAppFaxMailbox(
        tenant_id=settings.graph_tenant_id,
        client_id=settings.graph_client_id,
        client_secret=settings.graph_client_secret,
        mailbox=fax_mailbox.strip(),
        folder=fax_folder.strip(),
        lookback_days=settings.intake_fax_lookback_days,
    )
    return inbox if inbox.configured else None


async def fax_inbox(
    session: AsyncSession,
    settings: Settings,
    tenant_id: UUID,
    fax_mailbox: str,
    fax_folder: str = "",
    *,
    source: str = "connected",
) -> FaxInbox | None:
    """The mailbox to read faxes from, or None when the client named no fax mailbox in
    Intake's Settings, or it cannot be read the way they chose.

    `connected`: the connection made on Sam's Mailbox page; `fax_mailbox` names the
    mailbox the faxes arrive in, which that person can open. The connected person's own
    inbox is never read in its place. `app`: our own Entra app, only for a mailbox our
    staff allowed for this organization. With `fax_folder` only that folder is read."""
    if not fax_mailbox.strip():
        return None
    if source == "app":
        return app_fax_inbox(settings, tenant_id, fax_mailbox, fax_folder)
    box = build_secret_box(settings.secret_key)
    client = build_microsoft_mail(settings)
    if box is None or not client.configured:
        return None
    stored = await SqlMailboxStore(session).get(tenant_id)
    if (
        stored is None
        or stored.provider != "microsoft"
        or stored.state != "connected"
        or not stored.can_read
        or not stored.refresh_token_sealed
    ):
        return None
    return MicrosoftFaxInbox(
        client,
        box.decrypt(stored.refresh_token_sealed),
        fax_mailbox.strip(),
        fax_folder.strip(),
    )


async def keep_rotated(
    session: AsyncSession, settings: Settings, tenant_id: UUID, inbox: FaxInbox
) -> None:
    """Keep the new refresh token of a connected mailbox. The app needs none."""
    box = build_secret_box(settings.secret_key)
    if isinstance(inbox, MicrosoftFaxInbox) and inbox.rotated and box is not None:
        await SqlMailboxStore(session).save_refresh(tenant_id, box.encrypt(inbox.rotated[-1]))
