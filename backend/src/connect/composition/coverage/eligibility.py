"""Eligibility checks in coverage, and the wiring from their ports to the modules around.

Coverage imports no other module. Here, on the tenant's session: a person's name, birth date
and gender are asked of `contacts`; the provider NPI and name of `tenants` (the branch named,
else the default branch for billing); "Needs you" items are raised and settled in
`workqueue`; the patient's share of an order is estimated by `billing`'s pricing; and what
re-checks follow comes from `scheduling` (deliveries and appointments), `billing` (active
rentals) and `resupply` (active enrolments).

The provider is the `EligibilitySource` port: Availity when its settings are given;
otherwise, on a developer's machine (`CONNECT_ENV=local`), the local stand-in with synthetic
answers; anywhere else none, and a check answers "not connected". Every provider call takes
one from the platform's call budget first. The payer catalogue and the budget are in the
platform database.

Eligibility is switched on per organization by staff (the `eligibility` service, beside
the AI employees). Intake being switched on lets Intake use it too; the routes and the
standalone re-checks need Eligibility itself.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID, uuid4

import structlog
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.billing.payments import has_employee
from connect.composition.billing.wiring import BillingShareRules, pricing_service
from connect.composition.contacts.wiring import contact_service
from connect.composition.orders.wiring import order_service
from connect.composition.rules.wiring import rule_service
from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.eligibility.availity_extend import AvailityExtendSource
from connect.integrations.eligibility.availity_source import AvailitySource
from connect.integrations.eligibility.digidms import DigidmsSource
from connect.integrations.eligibility.fake import FakeEligibilitySource
from connect.integrations.ports import EligibilityAnswer, EligibilitySource, NotConnected
from connect.modules.billing.domain.pricing import (
    ShareEstimate,
    ShareRule,
    line_shares,
    patient_share,
    share_inputs,
)
from connect.modules.coverage.api.dependencies import EligibilityRuntime
from connect.modules.coverage.application.check_ports import (
    LineShare,
    Ongoing,
    PayerCatalogue,
    PersonIdentity,
    Provider,
    SavedNote,
    ShareSummary,
    Visit,
)
from connect.modules.coverage.application.checks import INTAKE_CASE, CheckAsk, EligibilityChecks
from connect.modules.coverage.domain.checks import Check, MemberAsk, what_to_check
from connect.modules.coverage.domain.facts import facts_of
from connect.modules.coverage.domain.rejections import rejection_words
from connect.modules.coverage.domain.verdict import (
    EstimateAnswer,
    EstimateAsk,
    EstimateLineAnswer,
    OrderLine,
    mode_of,
)
from connect.modules.coverage.domain.verification_note import NOTE_KIND
from connect.modules.coverage.infrastructure.checks import SqlCheckStore
from connect.modules.coverage.infrastructure.platform_stores import (
    PlatformCallBudget,
    SqlPayerCatalogue,
)
from connect.modules.coverage.infrastructure.records import SqlPolicyStore, SqlResultStore
from connect.modules.coverage.infrastructure.repository import SqlPayerStore
from connect.modules.identity.infrastructure.people import SqlPeopleDirectory
from connect.modules.intake.application.ports import EligibilityAsk as IntakeEligibilityAsk
from connect.modules.intake.application.ports import (
    EligibilityOutcome as IntakeEligibilityOutcome,
)
from connect.modules.intake.domain.case import Activity
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.modules.workqueue.domain.work import Note as WorkNote
from connect.platform.common.errors import (
    ConflictError,
    IntegrationNotConfigured,
    NotFoundError,
    ValidationError,
)
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import Databases, get_databases
from connect.platform.tenancy.context import apply_session_context, require_rls

log = structlog.get_logger(__name__)

FEATURE = "eligibility"
INTAKE = "intake"
OWNER = "coverage"
CHECK_RECORD = "coverage_eligibility_check"
RAISED_BY = "eligibility_checker"
NOBODY = UUID(int=0)
"""Who saved a note the AI employee saved by itself."""


def build_budget(settings: Settings, databases: Databases) -> PlatformCallBudget:
    return PlatformCallBudget(
        databases.platform,
        per_second=settings.availity_calls_per_second,
        per_day=settings.availity_calls_per_day,
    )


def build_eligibility_source(settings: Settings, databases: Databases) -> EligibilitySource | None:
    """Availity when it is set up; the local stand-in on a developer's machine; else none."""
    budget = build_budget(settings, databases)
    if settings.availity_api.strip().casefold() == "extend":
        extend = AvailityExtendSource(
            token_url=settings.availity_extend_token_url,
            base_url=settings.availity_extend_base_url,
            client_id=settings.availity_extend_client_id or settings.availity_client_id,
            client_secret=settings.availity_extend_client_secret or settings.availity_client_secret,
            budget=budget,
        )
        if extend.configured:
            return extend
        # Extend was chosen but is not set up: the older adapter is not used in its place.
        log.warning("eligibility.availity_extend_not_configured")
        return _without_availity(settings, budget)
    availity = AvailitySource(
        token_url=settings.availity_token_url,
        coverages_url=settings.availity_coverages_url,
        client_id=settings.availity_client_id,
        client_secret=settings.availity_client_secret,
        configurations_url=settings.availity_configurations_url,
        payer_list_url=settings.availity_payer_list_url,
        mock_scenario=settings.availity_mock_scenario,
        one_per_service_type=settings.availity_one_per_service_type,
        budget=budget,
    )
    if availity.configured:
        return availity
    return _without_availity(settings, budget)


def _without_availity(settings: Settings, budget: PlatformCallBudget) -> EligibilitySource | None:
    """Digidms when it is set up; the local stand-in on a developer's machine; else none."""
    digidms = DigidmsSource(
        token_url=settings.digidms_token_url,
        check_url=settings.digidms_check_url,
        username=settings.digidms_username,
        password=settings.digidms_password,
        budget=budget,
    )
    if digidms.configured:
        return digidms
    if settings.env == "local":
        return FakeEligibilitySource(budget)
    return None


class CoverageNeedsYou:
    """Coverage's "Needs you" items, in `workqueue`. Coverage settles its own."""

    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def raise_item(
        self,
        tenant_id: UUID,
        check_id: UUID,
        *,
        kind: str,
        summary: str,
        details: dict[str, object] | object,
        severity: str = "normal",
    ) -> UUID:
        item_id = uuid4()
        await self._work.raise_item(
            WorkItem(
                id=item_id,
                tenant_id=tenant_id,
                kind=kind,
                record_type=CHECK_RECORD,
                record_id=check_id,
                summary=summary[:500],
                raised_by=RAISED_BY,
                raised_by_module=OWNER,
                opened_at=utcnow(),
                severity="high" if severity == "high" else "normal",
                details=details,
                source="coverage",
            )
        )
        return item_id

    async def settle(self, tenant_id: UUID, item_id: UUID, *, resolved: bool, words: str) -> None:
        from dataclasses import replace

        found = await self._work.get_item(tenant_id, item_id)
        if found is None or found.state != "open":
            return
        await self._work.update_item(
            replace(
                found,
                state="resolved" if resolved else "withdrawn",
                closed_at=utcnow(),
                resolution=words,
            )
        )


class ContactIdentity:
    """A contact's name, birth date and gender, asked of `contacts`. Whom an order is for, asked
    of `orders`."""

    def __init__(self, session: AsyncSession) -> None:
        self._contacts = contact_service(session)
        self._orders = order_service(session)

    async def order_contact(self, tenant_id: UUID, order_id: UUID) -> UUID | None:
        found = await self._orders.get(tenant_id, order_id)
        return found.contact_id if found is not None and found.tenant_id == tenant_id else None

    async def identity(self, tenant_id: UUID, contact_id: UUID) -> PersonIdentity | None:
        found = await self._contacts.get(tenant_id, contact_id)
        if found is None:
            return None
        return PersonIdentity(
            first_name=found.first_name,
            last_name=found.last_name,
            birth_date=found.dob,
            gender=found.gender,
        )


class BranchProvider:
    """The branch's billing NPI and name, asked of `tenants`."""

    def __init__(self, session: AsyncSession) -> None:
        from connect.modules.tenants.infrastructure.setup_repository import SqlBranchStore

        self._branches = SqlBranchStore(session)

    async def billing(self, tenant_id: UUID, branch_id: UUID | None) -> Provider | None:
        found = (
            await self._branches.get(tenant_id, branch_id)
            if branch_id is not None
            else await self._branches.default_billing(tenant_id)
        )
        if found is None or found.tenant_id != tenant_id or not found.npi:
            return None
        return Provider(npi=found.npi, name=found.name, tax_id=found.tax_id)


def _summary(estimate: ShareEstimate) -> ShareSummary:
    return ShareSummary(
        estimate_id=estimate.id,
        patient_cents=estimate.result.patient_cents,
        payer_cents=estimate.result.payer_cents,
        rule_version=estimate.rule.rule_version,
        lines=tuple(
            LineShare(
                code=line.code,
                allowed_cents=line.allowed_cents,
                deductible_cents=line.deductible_cents,
                coinsurance_cents=line.coinsurance_cents,
                copay_cents=line.copay_cents,
                patient_cents=line.patient_cents,
                payer_cents=line.payer_cents,
            )
            for line in estimate.line_shares
        ),
    )


class BillingShares:
    """The patient's share of an order, by `billing`'s share estimate."""

    def __init__(self, session: AsyncSession) -> None:
        self._pricing = pricing_service(session)

    async def estimate(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID,
        order_id: UUID,
        result_id: UUID,
        policy_id: UUID | None,
    ) -> ShareSummary:
        found = await self._pricing.estimate_share(
            tenant_id,
            None,
            contact_id=contact_id,
            order_id=order_id,
            eligibility_result_id=result_id,
            policy_id=policy_id,
            by_module=OWNER,
        )
        if found.result.unknown:
            # Billing's `deductible_unknown` switch: no figure, never zero.
            raise ValidationError(found.result.unknown)
        return _summary(found)

    async def get(self, tenant_id: UUID, estimate_id: UUID) -> ShareSummary | None:
        from connect.platform.common.errors import NotFoundError

        try:
            found = await self._pricing.estimate(tenant_id, estimate_id)
        except NotFoundError:
            return None
        # An unknown share (billing's `deductible_unknown` switch) has no figure to give.
        return None if found.result.unknown else _summary(found)


class BillingOrderLines:
    """An order's items with the allowed amount from `billing`'s fee schedule, and whether
    each is bought or rented."""

    def __init__(self, session: AsyncSession) -> None:
        self._pricing = pricing_service(session)

    async def lines(self, tenant_id: UUID, order_id: UUID) -> list[OrderLine]:
        try:
            _order, _payer, priced = await self._pricing.quote_order(tenant_id, order_id)
        except (NotFoundError, ValidationError) as error:
            log.info("eligibility.order_lines_unpriced", error=type(error).__name__)
            return []
        return [
            OrderLine(
                key=str(p.item.id),
                code=p.item.code,
                mode=mode_of(p.item.price_type),
                quantity=p.item.quantity,
                allowed_cents=p.quote.allowed_total_cents,
            )
            for p in priced
        ]


class BillingLineEstimator:
    """The patient's estimate per line by the payer's approved `patient_share` rule set,
    with `billing`'s own arithmetic: the deductible left is used up line by line, each
    line's co-insurance and co-payment are its own, the out-of-pocket left caps the lines
    in turn. Nothing is stored."""

    def __init__(self, session: AsyncSession) -> None:
        self._rules = BillingShareRules(rule_service(session))

    async def estimate(
        self, tenant_id: UUID, payer_id: str, day: date, ask: EstimateAsk
    ) -> EstimateAnswer:
        rule = await self._rules.rule(tenant_id, payer_id, day) or ShareRule()
        deductible_left = ask.deductible_remaining_cents
        cap_left = ask.out_of_pocket_remaining_cents
        found: list[EstimateLineAnswer] = []
        for line in ask.lines:
            inputs = share_inputs(
                line.allowed_cents,
                deductible_remaining_cents=(deductible_left or 0) if line.deductible_applies else 0,
                coinsurance_percent=line.coinsurance_percent,
                copay_cents=line.copay_cents,
                out_of_pocket_remaining_cents=cap_left,
            )
            total = patient_share(inputs, rule)
            (share,) = line_shares([(line.code, line.allowed_cents)], inputs, rule, total)
            if line.deductible_applies and deductible_left is not None:
                deductible_left = max(0, deductible_left - share.deductible_cents)
            if cap_left is not None:
                cap_left = max(0, cap_left - share.patient_cents)
            found.append(
                EstimateLineAnswer(
                    key=line.key,
                    allowed_cents=share.allowed_cents,
                    deductible_cents=share.deductible_cents,
                    coinsurance_cents=share.coinsurance_cents,
                    copay_cents=share.copay_cents,
                    patient_cents=share.patient_cents,
                    payer_cents=share.payer_cents,
                )
            )
        return EstimateAnswer(rule_version=rule.rule_version, lines=tuple(found))


class ContactFixes:
    """A correction a person accepted, made to the contact in `contacts`."""

    def __init__(self, session: AsyncSession) -> None:
        self._contacts = contact_service(session)

    async def correct(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, field: str, value: str
    ) -> None:
        from dataclasses import replace

        found = await self._contacts.get(tenant_id, contact_id)
        if found is None:
            raise NotFoundError("that person is not in your contacts")
        names = {"first_name": "first_name", "last_name": "last_name", "birth_date": "dob"}
        if field not in names:
            raise ValidationError("that correction is not one for a contact")
        await self._contacts.change(
            tenant_id, by, contact_id, replace(found, **{names[field]: value})
        )


class UpcomingFromModules:
    """Deliveries and appointments (`scheduling`), active rentals (`billing`) and active
    resupply enrolments (`resupply`)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def visits(self, tenant_id: UUID, start: date, end: date) -> list[Visit]:
        from connect.modules.scheduling.infrastructure.repository import SqlSchedulingStore

        found, _total = await SqlSchedulingStore(self._session).appointments(
            tenant_id,
            starts=datetime.combine(start, time(0), tzinfo=UTC),
            ends=datetime.combine(end + timedelta(days=1), time(0), tzinfo=UTC),
            statuses=("requested", "booked", "confirmed", "en_route"),
            resource_id=None,
            branch_id=None,
            record_type=None,
            record_id=None,
            order_id=None,
            contact_id=None,
            limit=500,
            offset=0,
        )
        return [
            Visit(
                contact_id=a.contact_id,
                day=a.starts_at.date(),
                kind="delivery" if a.mode == "delivery" else "appointment",
                order_id=a.order_id,
            )
            for a in found
            if a.contact_id is not None
        ]

    async def rentals(self, tenant_id: UUID) -> list[Ongoing]:
        from connect.modules.billing.infrastructure.claims_repository import SqlClaimStore

        found, _total = await SqlClaimStore(self._session).rentals(
            tenant_id, order_id=None, status="active", limit=500, offset=0
        )
        return [Ongoing(contact_id=r.contact_id, order_id=r.order_id) for r in found]

    async def enrolments(self, tenant_id: UUID) -> list[Ongoing]:
        from connect.modules.resupply.infrastructure.repository import SqlResupplyStore

        found = await SqlResupplyStore(self._session).active_enrolments(tenant_id)
        return [Ongoing(contact_id=e.contact_id, order_id=e.order_id) for e in found]


class NotesOnRecords:
    """Coverage's verification notes, kept as notes in `workqueue` (the text sealed) on the
    record a check was made for: an Intake case or an order. A note saved on an Intake case
    also puts a line on the case's activity, with no patient detail."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._work = workqueue_service(session)

    async def save(
        self, tenant_id: UUID, *, record_type: str, record_id: UUID, text: str, by: UUID | None
    ) -> SavedNote:
        now = utcnow()
        note_id = uuid4()
        who = by or NOBODY
        await self._work.record_note(
            WorkNote(
                id=note_id,
                tenant_id=tenant_id,
                record_type=record_type,
                record_id=record_id,
                kind=NOTE_KIND,
                reason="",
                severity="",
                text=text,
                created_by=who,
                created_at=now,
                state="closed",
                closed_at=now,
                closed_by=who,
                source=OWNER,
            )
        )
        if record_type == INTAKE_CASE:
            # Imported here: `hosts.intake` imports this module.
            from connect.composition.intake.wiring import intake_store

            await intake_store(self._session).add_activity(
                Activity(
                    id=uuid4(),
                    tenant_id=tenant_id,
                    case_id=record_id,
                    at=now,
                    sub="eligibility_checker",
                    kind="done",
                    text="Insurance verification note saved to the order by a person.",
                )
            )
        return SavedNote(note_id=note_id, at=now, by=by, text=text)

    async def saved(
        self, tenant_id: UUID, *, record_type: str, record_id: UUID, marker: str
    ) -> SavedNote | None:
        found = await self._work.module_notes(
            tenant_id, record_type=record_type, record_id=record_id
        )
        for note in found:
            if note.kind == NOTE_KIND and marker in note.text:
                by = None if note.created_by == NOBODY else note.created_by
                return SavedNote(note_id=note.id, at=note.created_at, by=by, text=note.text)
        return None


class AccountNames:
    """A team member's name (or address, when no name is kept), from the accounts."""

    def __init__(self, session: AsyncSession) -> None:
        self._people = SqlPeopleDirectory(session)

    async def name(self, tenant_id: UUID, user_id: UUID) -> str:
        found = (await self._people.describe([user_id])).get(user_id)
        if found is None:
            return ""
        return found.full_name or found.email


def eligibility_checks_with(
    session: AsyncSession,
    source: EligibilitySource | None,
    catalogue: PayerCatalogue | None,
    *,
    now: Callable[[], datetime] = utcnow,
) -> EligibilityChecks:
    """The eligibility checks on a tenant's session, with this process's provider."""
    return EligibilityChecks(
        SqlCheckStore(session),
        SqlPayerStore(session),
        SqlPolicyStore(session),
        SqlResultStore(session),
        source=source,
        catalogue=catalogue,
        queue=CoverageNeedsYou(session),
        shares=BillingShares(session),
        people=ContactIdentity(session),
        provider=BranchProvider(session),
        upcoming=UpcomingFromModules(session),
        lines=BillingOrderLines(session),
        estimator=BillingLineEstimator(session),
        corrections=ContactFixes(session),
        notes=NotesOnRecords(session),
        names=AccountNames(session),
        now=now,
    )


def eligibility_services(settings: Settings) -> Callable[[AsyncSession], EligibilityChecks]:
    databases = get_databases(settings)
    source = build_eligibility_source(settings, databases)
    catalogue = SqlPayerCatalogue(databases.platform)

    def build(session: AsyncSession) -> EligibilityChecks:
        return eligibility_checks_with(session, source, catalogue)

    return build


async def switched_on(databases: Databases, tenant_id: UUID) -> bool:
    """Whether the organization may use eligibility: Eligibility or Intake is switched on."""
    session = databases.control_plane()
    try:
        await require_rls(session)
        await apply_session_context(
            session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
        )
        return await has_employee(session, tenant_id, FEATURE) or await has_employee(
            session, tenant_id, INTAKE
        )
    finally:
        await session.rollback()
        await session.close()


async def switched_tenants(databases: Databases, *, intake_too: bool) -> list[UUID]:
    """The active organizations with Eligibility switched on (and with Intake, when asked)."""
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
        found: list[UUID] = []
        for tenant_id in active:
            if await has_employee(session, tenant_id, FEATURE) or (
                intake_too and await has_employee(session, tenant_id, INTAKE)
            ):
                found.append(tenant_id)
        return found
    finally:
        await session.rollback()
        await session.close()


def build_eligibility_runtime(settings: Settings) -> EligibilityRuntime:
    databases = get_databases(settings)
    services = eligibility_services(settings)

    async def usable(tenant_id: UUID) -> bool:
        return await switched_on(databases, tenant_id)

    return EligibilityRuntime(checks=services, switched_on=usable)


# ---- Intake's port --------------------------------------------------------------------------


class IntakeEligibility:
    """Intake's `EligibilityChecks` port: a check in coverage for Intake's case (reason
    `intake`), sent at once with a few looks. Coverage raises no "Needs you" item for it:
    Intake raises its own. The answer is given back in the shape Intake already reads."""

    def __init__(self, checks: EligibilityChecks) -> None:
        self._checks = checks

    async def check(self, tenant_id: UUID, ask: IntakeEligibilityAsk) -> IntakeEligibilityOutcome:
        try:
            asked = await self._checks.check_now(
                tenant_id,
                None,
                CheckAsk(
                    payer_id=ask.payer_id,
                    contact_id=ask.contact_id,
                    member=MemberAsk(
                        member_id=ask.member_id,
                        first_name=ask.first_name,
                        last_name=ask.last_name,
                        birth_date=ask.birth_date,
                    ),
                    provider_npi=ask.provider_npi,
                    asked_for_type=INTAKE_CASE,
                    asked_for_id=ask.case_id,
                ),
                reason="intake",
                raise_items=False,
            )
        except IntegrationNotConfigured as error:
            raise NotConnected(error.message) from error
        except (ValidationError, NotFoundError, ConflictError) as error:
            return IntakeEligibilityOutcome("failed", detail=error.message)
        return outcome_of(asked.check)

    async def verification_note(self, tenant_id: UUID, check_id: UUID) -> str:
        """The verification note coverage writes from the check, by code."""
        try:
            return (await self._checks.verification_note(tenant_id, check_id)).text
        except NotFoundError:
            return ""


def outcome_of(check: Check) -> IntakeEligibilityOutcome:
    if check.state in ("queued", "in_progress", "payer_error"):
        return IntakeEligibilityOutcome(
            "pending", check_id=check.id, detail="The payer has not answered yet."
        )
    if check.state in ("waiting_for_details", "needs_person"):
        return IntakeEligibilityOutcome(
            "needs_person",
            check_id=check.id,
            detail=check.note or "A person checks the coverage another way.",
        )
    if check.state == "rejected":
        by_payer = check.note.startswith("The payer")
        if by_payer:
            return IntakeEligibilityOutcome("not_found", check_id=check.id, detail=check.note)
        # Refused as sent (the provider, or a request error from the payer): a person is told
        # why, with the payer's code and plain words, never the patient's details.
        words = rejection_words(check.problems)
        return IntakeEligibilityOutcome(
            "rejected",
            check_id=check.id,
            detail=f"The eligibility request was rejected: {words}."
            if words
            else "The eligibility request was rejected.",
        )
    if check.state != "complete" or check.answer is None:
        return IntakeEligibilityOutcome("failed", check_id=check.id, detail=check.note)
    answer = check.answer
    if answer.coverage == "unknown":
        return IntakeEligibilityOutcome("not_found", check_id=check.id)
    return IntakeEligibilityOutcome(
        "answered",
        answer=EligibilityAnswer(
            found=True,
            active=answer.coverage == "active",
            covered=answer.dme_covered.value if answer.dme_covered else None,
            in_network=answer.in_network.value if answer.in_network else None,
            copay_cents=answer.copay_cents.value if answer.copay_cents else None,
            coinsurance_percent=answer.coinsurance_percent.value
            if answer.coinsurance_percent
            else None,
            deductible_remaining_cents=answer.remaining_cents("deductible"),
            plan_name=answer.plan_name.value if answer.plan_name else "",
            reference=answer.reference or check.reference,
            simulated=check.simulated,
            out_of_pocket_remaining_cents=answer.remaining_cents("out_of_pocket"),
            raw=check.raw,
        ),
        clear=check.decision in ("clear", "accepted", "manual"),
        reasons=tuple(
            check.verdict.what_to_check if check.verdict else what_to_check(check.reasons)
        ),
        check_id=check.id,
        facts=facts_of(check),
    )


def intake_eligibility(settings: Settings) -> Callable[[AsyncSession], IntakeEligibility]:
    services = eligibility_services(settings)

    def build(session: AsyncSession) -> IntakeEligibility:
        return IntakeEligibility(services(session))

    return build
