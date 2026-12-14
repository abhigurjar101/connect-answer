"""Billing, and the wiring from billing's ports to the modules around it.

`billing` imports no other module but `reference`'s types, and no other module imports
billing. An order and its delivery are asked of `orders`; a contact's region of
`contacts`; a contact's policies and eligibility results of `coverage`; a branch of
`tenants`; a payer's own patient share rules of `rules` (the kind `patient_share`, see
`composition/rules/wiring.py`); the price types of Intake's `price_type` list of `reference`.
Intake's fee schedule screen reaches billing's pricing through Intake's `FeeSchedule` port
(`IntakeFees`), so Intake never imports billing. A claim's diagnoses and the order's paperwork are
asked of `orders`, an order's authorizations and their units of `coverage`, the billing branch's
identity of `tenants`, a payer's own scrub settings of `rules` (the kind `claim_scrub`), and a
rejected or denied claim raises a "Needs you" item in `workqueue`. Orders refuses reopening a
completed order while a claim bills it (`BillingReopenGuard`, see `composition/orders/wiring.py`),
and a merged contact's charges and claims follow (see `composition/contacts/wiring.py`). Claims are
sent and remittances fetched through the `Clearinghouse` port: on a developer's machine the local
fake (`connect.integrations.clearinghouse.fake`), anywhere else none. A claim carries the
subscriber's member id and the billing branch's tax id only as it is sent (`BillingSendingFacts`). A
patient pays through the `PaymentPort`: on a developer's machine the local fake
(`connect.integrations.payments.fake`), shared with Intake's payment link, anywhere else none.
Invoices and statements are kept by `documents` and sent by `messaging`. Intake's payment link is
kept as a payment request here, reached through Intake's `PatientPayments` port (`IntakePayments`,
see `composition/intake/wiring.py`).
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable, Sequence
from datetime import date
from functools import cache
from typing import Any
from uuid import UUID, uuid4

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.billing.coding import coding_service
from connect.composition.billing.depth import (
    BillingClaimChannels,
    BillingOpenOrderIds,
    BillingReadinessPayers,
    claim_router,
    routing_service,
)
from connect.composition.coverage.wiring import authorization_service, policy_service
from connect.composition.documents.wiring import document_service, object_store
from connect.composition.integrations.events import ChargeHl7Feed
from connect.composition.messaging.wiring import messaging_services
from connect.composition.orders.wiring import paperwork_service
from connect.composition.reference.wiring import hcpcs_reference, owner_lists
from connect.composition.rules.wiring import rule_service
from connect.composition.workqueue.wiring import TenantMembers, workqueue_service
from connect.integrations.availity.connection import AvailityConnection
from connect.integrations.clearinghouse.availity_claims import NAME as AVAILITY_CLAIMS_NAME
from connect.integrations.clearinghouse.availity_claims import AvailityClaims
from connect.integrations.clearinghouse.fake import NAME as CLEARINGHOUSE_NAME
from connect.integrations.clearinghouse.fake import FakeClearinghouse
from connect.integrations.clearinghouse.mailbox import ESOLUTIONS, SFTP, MailboxClearinghouse
from connect.integrations.clearinghouse.optum import NAME as OPTUM_NAME
from connect.integrations.clearinghouse.optum import OptumClearinghouse
from connect.integrations.clearinghouse.sftp import SftpMailbox
from connect.integrations.documents.pages import DocumentPages
from connect.integrations.payments.cardconnect import NAME as CARDCONNECT_NAME
from connect.integrations.payments.cardconnect import CardConnectPayments
from connect.integrations.payments.fake import NAME as PAYMENTS_NAME
from connect.integrations.payments.fake import FakePayments
from connect.integrations.payments.instamed import NAME as INSTAMED_NAME
from connect.integrations.payments.instamed import InstaMedPayments
from connect.integrations.payments.runpayments import NAME as RUN_NAME
from connect.integrations.payments.runpayments import RunPayments
from connect.integrations.ports import Clearinghouse, PaymentPort, StoredCardPort
from connect.integrations.x12 import X12Translator
from connect.modules.billing.api.dependencies import BillingRuntime
from connect.modules.billing.application.card_on_file import CardOnFileService
from connect.modules.billing.application.claim_work import ClaimWorkService
from connect.modules.billing.application.claims import ClaimService
from connect.modules.billing.application.coding import ClaimCodingService
from connect.modules.billing.application.contracts import ContractService
from connect.modules.billing.application.edi import EdiDetails, EdiHouses, EdiService
from connect.modules.billing.application.enrollment import EnrolledPolicy
from connect.modules.billing.application.extras import BillingExtrasService, EobReader
from connect.modules.billing.application.fee_governance import FeeGovernanceService
from connect.modules.billing.application.payments import PatientAccountService
from connect.modules.billing.application.ports import EligibilityFacts, PolicyFacts
from connect.modules.billing.application.pricing import IntakeLine, PricingService
from connect.modules.billing.application.remittance import RemittanceService
from connect.modules.billing.application.revenue import RevenueReview
from connect.modules.billing.application.statements import StatementService
from connect.modules.billing.application.switches import BillingSwitchService
from connect.modules.billing.domain.claims import Claim
from connect.modules.billing.domain.edi import SetupFacts
from connect.modules.billing.domain.forms import ClaimFormFacts, Party, Relationship
from connect.modules.billing.domain.orders import BillingOrder, OrderLine
from connect.modules.billing.domain.pricing import (
    SHARE_RULES,
    FeeLine,
    ShareRule,
    share_rule_of,
)
from connect.modules.billing.domain.scrub import SCRUB_RULES, AuthFacts, BranchIdentity
from connect.modules.billing.domain.statements import Addressee
from connect.modules.billing.infrastructure.card_repository import SqlCardStore
from connect.modules.billing.infrastructure.claims_repository import SqlClaimStore
from connect.modules.billing.infrastructure.depth_repository import SqlContractStore
from connect.modules.billing.infrastructure.edi_repository import SqlEdiStore
from connect.modules.billing.infrastructure.eob_reader import PortEobReader
from connect.modules.billing.infrastructure.extras_repository import SqlExtrasStore
from connect.modules.billing.infrastructure.governance_repository import SqlGovernanceStore
from connect.modules.billing.infrastructure.payments_repository import SqlPaymentStore
from connect.modules.billing.infrastructure.pdf import PdfPrinter
from connect.modules.billing.infrastructure.pricing_extras_repository import (
    SqlPricingExtrasStore,
)
from connect.modules.billing.infrastructure.pricing_repository import SqlPricingStore
from connect.modules.billing.infrastructure.remittance_repository import SqlRemittanceStore
from connect.modules.billing.infrastructure.work_repository import (
    SqlClaimWorkStore,
    SqlStatementStore,
)
from connect.modules.contacts.domain.people import Person
from connect.modules.contacts.infrastructure.repository import SqlContactStore
from connect.modules.coverage.domain.eligibility import EligibilityResult
from connect.modules.coverage.domain.lists import SELF
from connect.modules.coverage.domain.policies import Policy, by_benefit_order, identifier_key
from connect.modules.coverage.infrastructure.records import (
    SqlAuthorizationStore,
    SqlPolicyStore,
    SqlResultStore,
)
from connect.modules.coverage.infrastructure.repository import SqlPayerStore
from connect.modules.directory.infrastructure.repository import SqlDirectoryStore
from connect.modules.documents.application.service import DocumentService
from connect.modules.intake.domain.lists import OWNER as INTAKE_LISTS
from connect.modules.intake.domain.rules import FeeLine as IntakeFeeLine
from connect.modules.intake.domain.workflow import Settings as IntakeSettings
from connect.modules.intake.infrastructure.models import IntakeAgentRow
from connect.modules.intake.infrastructure.repository import settings_from_json
from connect.modules.messaging.application.service import MessagingService
from connect.modules.messaging.domain.messages import Channel, Outgoing
from connect.modules.orders.domain.orders import Order
from connect.modules.orders.infrastructure.delivery import DeliveryRow, SqlDeliveryStore
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.modules.rules.application.service import RuleService
from connect.modules.tenants.infrastructure.setup_repository import SqlBranchStore
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.persistence.audit_log import SqlAuditLog
from connect.platform.persistence.databases import build_secret_store

BILLING = "billing"
"""Billing's name as the owner of its rule kinds and as a module that acts."""

billing_lists = owner_lists(INTAKE_LISTS)
"""Intake's lists, for the `price_type` list a line's price type must be on."""


def _day(text: str) -> date | None:
    try:
        return date.fromisoformat(text) if text else None
    except ValueError:
        return None


def billing_order(
    order: Order, delivered_on: date | None, *, delivery_proof: bool = False
) -> BillingOrder:
    return BillingOrder(
        id=order.id,
        tenant_id=order.tenant_id,
        contact_id=order.contact_id,
        number=order.number,
        status=order.status,
        items=tuple(
            OrderLine(
                id=item.id,
                code=item.code,
                quantity=item.quantity,
                price_type=item.price_type,
                modifiers=item.modifiers,
            )
            for item in order.items
        ),
        branch_id=order.branch_id,
        order_type=order.order_type,
        order_date=_day(order.order_date),
        self_pay=order.self_pay,
        prescriber_name=order.prescriber_name,
        prescriber_npi=order.prescriber_npi,
        delivered_on=delivered_on,
        referring_name=order.referring_name,
        referring_npi=order.referring_npi,
        contract_id=order.contract_id,
        delivery_proof=delivery_proof,
    )


class BillingOrders:
    """An order and the day it was delivered, asked of `orders`."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._orders = SqlOrderStore(session)
        self._deliveries = SqlDeliveryStore(session)

    async def order(self, tenant_id: UUID, order_id: UUID) -> BillingOrder | None:
        found = await self._orders.get(tenant_id, order_id)
        if found is None or found.tenant_id != tenant_id:
            return None
        delivery = await self._deliveries.get(tenant_id, order_id)
        delivered = (
            delivery.delivered_at.date()
            if delivery is not None and delivery.status == "delivered" and delivery.delivered_at
            else None
        )
        # Proof of delivery: the signed delivery ticket or the carrier's proof, attached.
        proof = delivery is not None and delivery.proof_document_id is not None
        return billing_order(found, delivered, delivery_proof=proof)

    async def delivered_without_proof(self, tenant_id: UUID, *, limit: int) -> list[UUID]:
        """`DeliveryProofs`: delivered orders whose delivery has no proof attached, newest
        delivery first."""
        rows = await self._session.scalars(
            select(DeliveryRow.order_id)
            .where(
                DeliveryRow.tenant_id == tenant_id,
                DeliveryRow.status == "delivered",
                DeliveryRow.proof_document_id.is_(None),
            )
            .order_by(DeliveryRow.delivered_at.desc().nulls_last())
            .limit(limit)
        )
        return list(rows)

    async def open_with_codes(
        self, tenant_id: UUID, codes: Sequence[str], *, limit: int
    ) -> list[BillingOrder]:
        """`OpenOrders`: open orders with an item of one of the codes."""
        found = await self._orders.open_with_codes(tenant_id, codes, limit=limit)
        return [billing_order(order, None) for order in found]


class BillingEnrollments:
    """`EnrollmentPolicies`: an 834's steps done on coverage's own policies."""

    def __init__(self, session: AsyncSession) -> None:
        self._policies = policy_service(session)

    async def matches(self, tenant_id: UUID, member_id: str) -> list[EnrolledPolicy]:
        key = identifier_key(member_id)
        found: list[EnrolledPolicy] = []
        for contact_id in await self._policies.with_member(tenant_id, member_id):
            for policy in await self._policies.of_contact(tenant_id, contact_id):
                if policy.active and identifier_key(policy.member_id) == key:
                    found.append(
                        EnrolledPolicy(policy.id, policy.contact_id, policy.starts, policy.ends)
                    )
        return found

    async def end(self, tenant_id: UUID, by: UUID, policy_id: UUID, ends: str) -> None:
        await self._policies.end(tenant_id, by, policy_id, ends)

    async def set_dates(
        self, tenant_id: UUID, by: UUID, policy_id: UUID, starts: str, ends: str
    ) -> None:
        policy = await self._policies.existing(tenant_id, policy_id)
        await self._policies.change(
            tenant_id, by, policy_id, dataclasses.replace(policy, starts=starts, ends=ends)
        )


class BillingContacts:
    """A contact's region (the state of the address), asked of `contacts`."""

    def __init__(self, session: AsyncSession) -> None:
        self._contacts = SqlContactStore(session)

    async def region(self, tenant_id: UUID, contact_id: UUID) -> str:
        person = await self._contacts.get(tenant_id, contact_id)
        if person is None or person.tenant_id != tenant_id:
            return ""
        return person.state.strip().upper()

    async def postal_code(self, tenant_id: UUID, contact_id: UUID) -> str:
        person = await self._contacts.get(tenant_id, contact_id)
        if person is None or person.tenant_id != tenant_id:
            return ""
        return person.zip.strip()


def policy_facts(policy: Policy, *, with_member_id: bool = False) -> PolicyFacts:
    return PolicyFacts(
        id=policy.id,
        contact_id=policy.contact_id,
        level=policy.level,
        payer_id=policy.payer_id,
        active=policy.active,
        starts=policy.starts,
        ends=policy.ends,
        member_id_given=bool(policy.member_id.strip()),
        member_id=policy.member_id if with_member_id else "",
        relationship=policy.relationship,
        subscriber_given=policy.relationship in ("", SELF) or policy.subscriber.given,
        plan_number=policy.plan_number,
        group_number=policy.group_number,
    )


def _eligibility(result: EligibilityResult) -> EligibilityFacts:
    return EligibilityFacts(
        id=result.id,
        payer_id=result.payer_id,
        active=result.active,
        checked_at=result.checked_at,
        contact_id=result.contact_id,
        policy_id=result.policy_id,
        copay_cents=result.copay_cents,
        coinsurance_percent=result.coinsurance_percent,
        deductible_remaining_cents=result.deductible_remaining_cents,
        out_of_pocket_remaining_cents=result.out_of_pocket_remaining_cents,
    )


class BillingCoverage:
    """A contact's policies and eligibility results, asked of `coverage`."""

    def __init__(self, session: AsyncSession) -> None:
        self._policies = SqlPolicyStore(session)
        self._results = SqlResultStore(session)

    async def policies_on(self, tenant_id: UUID, contact_id: UUID, day: date) -> list[PolicyFacts]:
        found = await self._policies.of_contact(tenant_id, contact_id)
        return [policy_facts(p) for p in by_benefit_order(p for p in found if p.in_force(day))]

    async def policy(self, tenant_id: UUID, policy_id: UUID) -> PolicyFacts | None:
        found = await self._policies.get(tenant_id, policy_id)
        return policy_facts(found) if found is not None else None

    async def eligibility(self, tenant_id: UUID, result_id: UUID) -> EligibilityFacts | None:
        found = await self._results.get(tenant_id, result_id)
        if found is None or found.voided:
            return None
        return _eligibility(found)

    async def latest_eligibility(
        self, tenant_id: UUID, contact_id: UUID, policy_id: UUID | None
    ) -> EligibilityFacts | None:
        found, _total = await self._results.page(
            tenant_id, contact_id=contact_id, policy_id=policy_id, limit=1
        )
        return _eligibility(found[0]) if found else None


class BillingShareRules:
    """A payer's own patient share rules, asked of `rules`: the approved rule set of the
    kind `patient_share` for the payer in force on the day."""

    def __init__(self, rules: RuleService) -> None:
        self._rules = rules

    async def rule(self, tenant_id: UUID, payer_id: str, day: date) -> ShareRule | None:
        found = await self._rules.resolve(
            tenant_id, BILLING, SHARE_RULES, {"payer_id": payer_id}, day
        )
        if found is None:
            return None
        return share_rule_of(found.body, found.id, found.version)


class TenantBranches:
    """Whether a branch is one of the organization's, asked of `tenants`."""

    def __init__(self, session: AsyncSession) -> None:
        self._branches = SqlBranchStore(session)

    async def exists(self, tenant_id: UUID, branch_id: UUID) -> bool:
        found = await self._branches.get(tenant_id, branch_id)
        return found is not None and found.tenant_id == tenant_id


def pricing_service(session: AsyncSession) -> PricingService:
    """Billing's pricing on a tenant's session: what a module's own port is wired to."""
    return PricingService(
        SqlPricingStore(session),
        orders=BillingOrders(session),
        coverage=BillingCoverage(session),
        contacts=BillingContacts(session),
        rules=BillingShareRules(rule_service(session)),
        branches=TenantBranches(session),
        lists=billing_lists(session),
        extras=SqlPricingExtrasStore(session),
        defaults=SqlEdiStore(session),
        open_orders=BillingOrders(session),
        switches=SqlEdiStore(session),
        governance=SqlGovernanceStore(session),
    )


def fee_governance(session: AsyncSession) -> FeeGovernanceService:
    """The approval switch, version decisions, contract precedence and column maps
    (t_0107), written to the organization's audit log."""
    return FeeGovernanceService(
        SqlGovernanceStore(session),
        SqlPricingStore(session),
        contracts=SqlContractStore(session),
        audit=SqlAuditLog(session),
    )


class IntakeFees:
    """Intake's `FeeSchedule` port: the lines of Intake's fee schedule screen, kept by
    billing's pricing as the newest version of each payer's schedule."""

    def __init__(self, session: AsyncSession) -> None:
        self._pricing = pricing_service(session)

    async def lines(self, tenant_id: UUID) -> list[IntakeFeeLine]:
        return [
            IntakeFeeLine(
                payer_id=item.payer_id,
                hcpcs=item.line.code,
                charge_cents=item.line.charge_cents,
                authorization_required=item.line.authorization_required,
                begins=item.line.starts_on.isoformat() if item.line.starts_on else "",
                ends=item.line.ends_on.isoformat() if item.line.ends_on else "",
                max_units=item.line.max_units,
                price_type=item.line.price_type,
                allowed_cents=item.line.allowed_cents,
                rental_months=item.line.rental_month_to,
            )
            for item in await self._pricing.intake_lines(tenant_id)
        ]

    async def replace(self, tenant_id: UUID, lines: Sequence[IntakeFeeLine]) -> None:
        await self._pricing.replace_intake_lines(
            tenant_id,
            [
                IntakeLine(
                    payer_id=line.payer_id,
                    line=FeeLine(
                        id=uuid4(),
                        code=line.hcpcs,
                        charge_cents=line.charge_cents,
                        price_type=line.price_type,
                        authorization_required=line.authorization_required,
                        allowed_cents=line.allowed_cents,
                        max_units=line.max_units,
                        rental_month_to=line.rental_months,
                        starts_on=_day(line.begins),
                        ends_on=_day(line.ends),
                    ),
                )
                for line in lines
            ],
        )


# ---- charges and claims (wave 4, step 2) --------------------------------------------------


class BillingMedical:
    """An order's diagnoses (from its sealed medical part) and its missing paperwork, asked
    of `orders` when a claim is built or scrubbed."""

    def __init__(self, session: AsyncSession) -> None:
        self._orders = SqlOrderStore(session)
        self._paperwork = paperwork_service(session)

    async def diagnoses(self, tenant_id: UUID, order_id: UUID) -> dict[UUID, tuple[str, ...]]:
        order = await self._orders.get(tenant_id, order_id)
        if order is None or order.tenant_id != tenant_id:
            return {}
        return {line.item_id: line.diagnoses for line in order.medical.lines}

    async def paperwork_missing(
        self, tenant_id: UUID, order_id: UUID, day: date
    ) -> tuple[str, ...] | None:
        order = await self._orders.get(tenant_id, order_id)
        if order is None or order.tenant_id != tenant_id:
            return None
        return await self._paperwork.missing(order, day)


class BillingAuthorizations:
    """An order's authorizations and their units, asked of `coverage`; using units goes
    through coverage's own service, which refuses going over what was approved."""

    def __init__(self, session: AsyncSession) -> None:
        self._store = SqlAuthorizationStore(session)
        self._service = authorization_service(session)

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> list[AuthFacts]:
        found, _total = await self._service.page(tenant_id, order_id=order_id, limit=200)
        facts: list[AuthFacts] = []
        for auth in found:
            lines = await self._store.lines(tenant_id, auth.id)
            facts.append(
                AuthFacts(
                    id=auth.id,
                    number=auth.number,
                    status=auth.status,
                    starts=auth.starts,
                    ends=auth.ends,
                    remaining={line.hcpcs: line.units_remaining for line in lines},
                )
            )
        return facts

    async def use_units(
        self, tenant_id: UUID, by: UUID, authorization_id: UUID, code: str, units: int
    ) -> None:
        await self._service.use_units(tenant_id, by, authorization_id, code, units)


class BillingIdentities:
    """The billing branch's identity, asked of `tenants`: the default branch for billing,
    else the order's branch. The tax id stays in `tenants`; billing learns only whether
    one is kept."""

    def __init__(self, session: AsyncSession) -> None:
        self._branches = SqlBranchStore(session)

    async def identity(self, tenant_id: UUID, branch_id: UUID | None) -> BranchIdentity | None:
        branch = await self._branches.default_billing(tenant_id)
        if branch is None and branch_id is not None:
            branch = await self._branches.get(tenant_id, branch_id)
        if branch is None or branch.tenant_id != tenant_id:
            return None
        zip_digits = "".join(ch for ch in branch.address.postal_code if ch.isdigit())
        return BranchIdentity(
            branch_id=branch.id,
            name=branch.name,
            npi=branch.npi,
            tax_id_given=len("".join(ch for ch in branch.tax_id if ch.isdigit())) >= 9,
            taxonomy=branch.taxonomy_code,
            address_whole=branch.address.is_complete,
            zip_nine=len(zip_digits) == 9,
        )


class BillingNeedsYou:
    """A "Needs you" item raised by billing, kept by `workqueue`. A person closes it once
    the claim is fixed or the price added."""

    def __init__(self, session: AsyncSession) -> None:
        self._work = workqueue_service(session)

    async def raise_item(
        self,
        tenant_id: UUID,
        *,
        kind: str,
        record_type: str,
        record_id: UUID,
        summary: str,
        details: dict[str, str],
    ) -> None:
        await self._work.raise_item(
            WorkItem(
                id=uuid4(),
                tenant_id=tenant_id,
                kind=kind,
                record_type=record_type,
                record_id=record_id,
                summary=summary,
                raised_by="billing",
                raised_by_module=BILLING,
                opened_at=utcnow(),
                details=details,
                source="billing",
            )
        )


class BillingScrubRules:
    """A payer's own scrub settings, asked of `rules`: the approved rule set of the kind
    `claim_scrub` for the payer in force on the day."""

    def __init__(self, rules: RuleService) -> None:
        self._rules = rules

    async def checks(self, tenant_id: UUID, payer_id: str, day: date) -> dict[str, Any] | None:
        found = await self._rules.resolve(
            tenant_id, BILLING, SCRUB_RULES, {"payer_id": payer_id}, day
        )
        return dict(found.body) if found is not None else None


def claim_service(
    session: AsyncSession, *, electronic: bool = False, chooser: EdiHouses | None = None
) -> ClaimService:
    """Billing's charges and claims on a tenant's session."""
    router = claim_router(
        session,
        coverage=BillingCoverage(session),
        orders=BillingOrders(session),
        work=BillingNeedsYou(session),
    )
    return ClaimService(
        SqlClaimStore(session),
        pricing_service(session),
        coverage=BillingCoverage(session),
        medical=BillingMedical(session),
        authorizations=BillingAuthorizations(session),
        identities=BillingIdentities(session),
        work=BillingNeedsYou(session),
        scrub_rules=BillingScrubRules(rule_service(session)),
        electronic=electronic,
        chooser=chooser,
        hcpcs=hcpcs_reference(session),
        holds=SqlClaimWorkStore(session),
        charge_watchers=(ChargeHl7Feed(session),),
        # The route the claim takes (H2's route log) with each decision's versions pinned (I).
        routing=_PinnedRouting(router, session),
        coding=billing_coding(session),
        switches=SqlEdiStore(session),
        route_log=router,
    )


def billing_switches(session: AsyncSession) -> BillingSwitchService:
    """Billing's safety switches (wave 3): each off until a person previews and switches
    it on, written to the organization's audit log."""
    return BillingSwitchService(
        SqlEdiStore(session),
        estimates=SqlPricingStore(session),
        claims=SqlClaimStore(session),
        routes=claim_router(session),
        proofs=BillingOrders(session),
        audit=SqlAuditLog(session),
    )


class _PinnedRouting:
    """The claim router, and a check run with the versions in force kept for the claim
    (wave 3, `hosts.check_runs`, imported when used: it imports this module)."""

    def __init__(self, inner: Any, session: AsyncSession) -> None:
        self._inner = inner
        self._session = session

    async def route(
        self,
        claim: Claim,
        day: date,
        *,
        by: UUID | None = None,
        by_module: str = "",
        authorization: str = "",
    ) -> object:
        from connect.composition.checks.runs import PinnedClaimRouting

        return await PinnedClaimRouting(self._inner, self._session).route(
            claim, day, by=by, by_module=by_module, authorization=authorization
        )


def billing_coding(session: AsyncSession) -> ClaimCodingService:
    """Claim line narratives and modifier proposals (workstream 15); off until switched on."""
    return coding_service(
        session,
        orders=BillingOrders(session),
        coverage=BillingCoverage(session),
        work=BillingNeedsYou(session),
    )


def contract_services(settings: Settings) -> Callable[[AsyncSession], ContractService]:
    """Payer contracts and the readiness list on a tenant's session (t_0095)."""

    def build(session: AsyncSession) -> ContractService:
        return ContractService(
            SqlContractStore(session),
            SqlPricingStore(session),
            payers=BillingReadinessPayers(session),
            pricing=pricing_service(session),
            orders=BillingOpenOrderIds(session),
            channels=BillingClaimChannels(_chooser(session, settings)),
            routing=routing_service(session),
        )

    return build


# ---- the clearinghouse and remittances (wave 4, step 3; per client, final round) ----------


@cache
def _fake_clearinghouse() -> FakeClearinghouse:
    return FakeClearinghouse()


@cache
def _translator() -> X12Translator:
    return X12Translator()


@cache
def _optum(
    client_id: str,
    client_secret: str,
    token_url: str,
    base_url: str,
    mode: str,
    receiver_id: str,
) -> OptumClearinghouse:
    return OptumClearinghouse(
        client_id=client_id,
        client_secret=client_secret,
        token_url=token_url,
        base_url=base_url,
        mode="submission" if mode == "submission" else "validation",
        translator=_translator(),
        x12_receiver_id=receiver_id,
    )


_availity: dict[tuple[str, ...], AvailityClaims] = {}


def _availity_claims(settings: Settings) -> AvailityClaims:
    """One per process and set of details. Live claim status uses the eligibility
    connection's OAuth client when its details are set."""
    marks = (
        settings.availity_claims_core_url,
        settings.availity_claims_username,
        str(hash(settings.availity_claims_password)),
        settings.availity_claims_submitter_id,
        settings.availity_claims_receiver_id,
        settings.availity_claims_usage,
        settings.availity_claims_status_url,
    )
    found = _availity.get(marks)
    if found is None:
        connection = None
        if (
            settings.availity_claims_status_url
            and settings.availity_client_id
            and settings.availity_token_url
        ):
            connection = AvailityConnection(
                token_url=settings.availity_token_url,
                client_id=settings.availity_client_id,
                client_secret=settings.availity_client_secret,
            )
        found = AvailityClaims(
            core_url=settings.availity_claims_core_url,
            username=settings.availity_claims_username,
            password=settings.availity_claims_password,
            submitter_id=settings.availity_claims_submitter_id,
            receiver_id=settings.availity_claims_receiver_id,
            usage=settings.availity_claims_usage,
            status_url=settings.availity_claims_status_url,
            connection=connection,
            translator=_translator(),
        )
        _availity[marks] = found
    return found


_mailboxes: dict[tuple[str, ...], MailboxClearinghouse] = {}


def _mailbox_house(settings: Settings, name: str) -> MailboxClearinghouse:
    """ESolutions or another clearinghouse's SFTP mailbox, from the settings that start
    with its name. One per process and set of details."""

    def get(field: str) -> Any:
        return getattr(settings, f"{name}_{field}")

    marks = (
        name,
        str(get("host")),
        str(get("port")),
        str(get("username")),
        str(hash(get("password"))),
        str(hash(get("private_key"))),
        str(get("host_key")),
        str(get("submitter_id")),
        str(get("receiver_id")),
        str(get("send_folder")),
        str(get("pickup_folder")),
        str(get("usage")),
        str(get("remove_after_pickup")),
    )
    found = _mailboxes.get(marks)
    if found is None:
        found = MailboxClearinghouse(
            name=name,
            mailbox=SftpMailbox(
                host=get("host"),
                port=int(get("port")),
                username=get("username"),
                password=get("password"),
                private_key=get("private_key"),
                host_key=get("host_key"),
            ),
            submitter_id=get("submitter_id"),
            receiver_id=get("receiver_id"),
            receiver_name=get("receiver_name"),
            usage="production" if get("usage") == "production" else "test",
            send_folder=get("send_folder"),
            pickup_folder=get("pickup_folder"),
            remove_after_pickup=bool(get("remove_after_pickup")),
            translator=_translator(),
        )
        _mailboxes[marks] = found
    return found


def available_clearinghouses(settings: Settings) -> dict[str, Clearinghouse]:
    """Every clearinghouse connected in this environment, by name. An organization picks
    one of them (or claim files by hand) on its clearinghouse screen. Optum and Availity
    need the owner's accounts; their credentials come from the secret store."""
    found: dict[str, Clearinghouse] = {}
    if settings.optum_client_id:
        optum = _optum(
            settings.optum_client_id,
            settings.optum_client_secret,
            settings.optum_token_url,
            settings.optum_base_url,
            settings.optum_claims_mode,
            settings.optum_x12_receiver_id,
        )
        if optum.configured:
            found[OPTUM_NAME] = optum
    if settings.availity_claims_enabled:
        availity = _availity_claims(settings)
        if availity.configured:
            found[AVAILITY_CLAIMS_NAME] = availity
    for name, enabled in ((ESOLUTIONS, settings.esolutions_enabled), (SFTP, settings.sftp_enabled)):
        if enabled:
            house = _mailbox_house(settings, name)
            if house.configured:
                found[name] = house
    if settings.env == "local":
        found[CLEARINGHOUSE_NAME] = _fake_clearinghouse()
    return found


def build_clearinghouse(settings: Settings) -> Clearinghouse | None:
    """This environment's default: the one `CONNECT_CLEARINGHOUSE_PROVIDER` names (optum or
    availity) when it is connected; otherwise on a developer's machine (`CONNECT_ENV=local`)
    the local fake, one per process; anywhere else none. An organization may choose
    another connected one, or claim files by hand."""
    houses = available_clearinghouses(settings)
    chosen = houses.get(settings.clearinghouse_provider)
    if chosen is not None:
        return chosen
    if settings.env == "local":
        return houses.get(CLEARINGHOUSE_NAME)
    return None


class BillingSendingFacts:
    """The subscriber's member id (from `coverage`) and the billing branch's tax id (from
    `tenants`), read only when a claim is sent and never kept by billing."""

    def __init__(self, session: AsyncSession) -> None:
        self._policies = SqlPolicyStore(session)
        self._branches = SqlBranchStore(session)
        self._payers = SqlPayerStore(session)

    async def claims_payer_id(self, tenant_id: UUID, payer_id: str) -> str:
        payer = await self._payers.get(tenant_id, payer_id)
        return payer.id_for("claims") if payer is not None else payer_id

    async def member_id(self, tenant_id: UUID, policy_id: UUID | None) -> str:
        if policy_id is None:
            return ""
        policy = await self._policies.get(tenant_id, policy_id)
        return policy.member_id if policy is not None else ""

    async def tax_id(self, tenant_id: UUID, branch_id: UUID | None) -> str:
        branch = await self._branches.get(tenant_id, branch_id) if branch_id else None
        if branch is None:
            branch = await self._branches.default_billing(tenant_id)
        if branch is None or branch.tenant_id != tenant_id:
            return ""
        return "".join(ch for ch in branch.tax_id if ch.isdigit())


def clearinghouse_name(house: Clearinghouse | None) -> str:
    if house is None:
        return ""
    if isinstance(house, OptumClearinghouse):
        return OPTUM_NAME
    if isinstance(house, AvailityClaims):
        return AVAILITY_CLAIMS_NAME
    if isinstance(house, MailboxClearinghouse):
        return house.name
    return CLEARINGHOUSE_NAME


def _chooser(session: AsyncSession, settings: Settings) -> EdiHouses:
    house = build_clearinghouse(settings)
    return EdiHouses(
        SqlEdiStore(session),
        available_clearinghouses(settings),
        default_name=clearinghouse_name(house),
        default_house=house,
    )


class BillingSetupFacts:
    """The missing-setup check's facts outside billing's clearinghouse setup: the billing
    branch of `tenants`, billing's own fee schedules and the payers of `coverage`."""

    def __init__(self, session: AsyncSession) -> None:
        self._branches = SqlBranchStore(session)
        self._payers = SqlPayerStore(session)
        self._pricing = SqlPricingStore(session)

    async def facts(self, tenant_id: UUID) -> SetupFacts:
        branch = await self._branches.default_billing(tenant_id)
        ok = branch is not None and branch.tenant_id == tenant_id
        schedules, _count = await self._pricing.schedules(
            tenant_id, payer_id=None, active_only=True, limit=1000, offset=0
        )
        payers_with = {s.payer_id for s in schedules if s.payer_id}
        payers = await self._payers.all(tenant_id)
        missing = tuple(p.name for p in payers if p.active and p.payer_id not in payers_with)[:20]
        return SetupFacts(
            branch_npi=ok and bool(branch and branch.npi),
            branch_tax_id=ok and bool(branch and branch.tax_id),
            branch_address=ok
            and bool(branch and branch.address.line1 and branch.address.postal_code),
            default_schedule=any(not s.payer_id for s in schedules),
            payer_schedules_missing=missing,
        )


def _remittance_and_edi(
    session: AsyncSession, settings: Settings
) -> tuple[RemittanceService, EdiService]:
    house = build_clearinghouse(settings)
    chooser = _chooser(session, settings)
    edi_store = SqlEdiStore(session)
    claims = claim_service(session, electronic=house is not None, chooser=chooser)
    store = SqlRemittanceStore(session)
    remittances = RemittanceService(
        store,
        SqlClaimStore(session),
        claims,
        clearinghouse=house,
        clearinghouse_name=clearinghouse_name(house),
        sending=BillingSendingFacts(session),
        chooser=chooser,
        details=EdiDetails(
            edi_store,
            BillingFormFacts(session),
            SqlClaimWorkStore(session),
            SqlPricingStore(session),
            clinical=SqlExtrasStore(session),
            accepted=billing_coding(session),
        ),
    )
    edi = EdiService(
        edi_store,
        remittances,
        store,
        SqlClaimStore(session),
        claims,
        chooser,
        translator=_translator(),
        roles=TenantMembers(session),
        setup_reader=BillingSetupFacts(session),
        enrollments=BillingEnrollments(session),
    )
    remittances.keep_sent_files(edi.keep_sent)
    return remittances, edi


def remittance_services(settings: Settings) -> Callable[[AsyncSession], RemittanceService]:
    """Claims sent and remittances posted on a tenant's session, through each
    organization's clearinghouse (its own choice, else this environment's)."""

    def build(session: AsyncSession) -> RemittanceService:
        return _remittance_and_edi(session, settings)[0]

    return build


def edi_services(settings: Settings) -> Callable[[AsyncSession], EdiService]:
    """Claim files, response files, status requests, the clearinghouse setup and reopened
    deposits on a tenant's session."""

    def build(session: AsyncSession) -> EdiService:
        return _remittance_and_edi(session, settings)[1]

    return build


def claim_services(settings: Settings) -> Callable[[AsyncSession], ClaimService]:
    """Claims on a tenant's session, offering electronic sending where the organization's
    clearinghouse is connected or it sends claim files by hand."""
    electronic = build_clearinghouse(settings) is not None

    def build(session: AsyncSession) -> ClaimService:
        return claim_service(session, electronic=electronic, chooser=_chooser(session, settings))

    return build


# ---- patient payments (wave 4, step 4) ----------------------------------------------------

CONTACT_OWNER = "contact"
"""How documents name a contact as the record a document belongs to."""
STATEMENT_KIND = "OT"
"""Other: the client's document list has no statement kind."""


@cache
def _fake_payments() -> FakePayments:
    return FakePayments()


_log_keys = structlog.get_logger()


class SecretStoreKeys:
    """Run Payments' API key and refresh token. A refreshed pair is kept in the secret
    store (Key Vault outside a developer's machine) and read back first, so a key Run
    has replaced is not used again after a restart. Never logged."""

    _KEY = "platform/runpayments/api-key"
    _REFRESH = "platform/runpayments/refresh-token"
    _UNTIL = "platform/runpayments/api-key-expires-at"

    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._known: tuple[str, str, float] | None = None

    def load(self) -> tuple[str, str, float]:
        if self._known is not None:
            return self._known
        configured = (
            self._settings.runpayments_api_key.strip(),
            self._settings.runpayments_refresh_token.strip(),
            0.0,
        )
        self._known = configured
        if not configured[1]:
            # Without a refresh token no pair was ever kept: the store is not read.
            return configured
        try:
            store = build_secret_store(self._settings)
            key, refresh = store.get(self._KEY), store.get(self._REFRESH)
            until = float(store.get(self._UNTIL) or 0)
            if key and refresh:
                self._known = (key, refresh, until)
        except Exception as error:
            _log_keys.info("runpayments.no_kept_keys", error=type(error).__name__)
        return self._known

    def keep(self, api_key: str, refresh_token: str, expires_at: float) -> None:
        store = build_secret_store(self._settings)
        store.put(self._KEY, api_key)
        store.put(self._REFRESH, refresh_token)
        store.put(self._UNTIL, str(expires_at))
        self._known = (api_key, refresh_token, expires_at)


_run_payments: dict[tuple[str, ...], RunPayments] = {}


def _runpayments(settings: Settings) -> RunPayments:
    """One per process and set of details, so its pages and refunds are remembered."""
    marks = (
        settings.runpayments_api_url,
        settings.runpayments_mid,
        settings.runpayments_reporting_url,
        settings.runpayments_reporting_client_id,
        str(hash(settings.runpayments_api_key)),
        str(settings.runpayments_stored_cards),
    )
    found = _run_payments.get(marks)
    if found is None:
        found = RunPayments(
            keys=SecretStoreKeys(settings),
            mid=settings.runpayments_mid,
            api_url=settings.runpayments_api_url,
            reporting_url=settings.runpayments_reporting_url,
            reporting_client_id=settings.runpayments_reporting_client_id,
            reporting_client_secret=settings.runpayments_reporting_client_secret,
            webhook_secret=settings.runpayments_webhook_secret,
            stored_cards=settings.runpayments_stored_cards,
        )
        _run_payments[marks] = found
    return found


def payment_provider_name(provider: PaymentPort | None) -> str:
    if provider is None:
        return ""
    if isinstance(provider, RunPayments):
        return RUN_NAME
    if isinstance(provider, CardConnectPayments):
        return CARDCONNECT_NAME
    if isinstance(provider, InstaMedPayments):
        return INSTAMED_NAME
    return PAYMENTS_NAME


_cardconnect: dict[tuple[str, ...], CardConnectPayments] = {}
_instamed: dict[tuple[str, ...], InstaMedPayments] = {}


def _cardconnect_payments(settings: Settings) -> CardConnectPayments:
    """One per set of settings, so its answers kept by key outlive a request."""
    marks = (
        settings.cardconnect_gateway_url,
        settings.cardconnect_username,
        settings.cardconnect_password,
        settings.cardconnect_merchant_id,
        settings.cardconnect_page_url,
    )
    found = _cardconnect.get(marks)
    if found is None:
        found = CardConnectPayments(
            gateway_url=settings.cardconnect_gateway_url,
            username=settings.cardconnect_username,
            password=settings.cardconnect_password,
            merchant_id=settings.cardconnect_merchant_id,
            page_url=settings.cardconnect_page_url,
        )
        _cardconnect[marks] = found
    return found


def _instamed_payments(settings: Settings) -> InstaMedPayments:
    marks = (
        settings.instamed_api_url,
        settings.instamed_page_url,
        settings.instamed_api_key,
        settings.instamed_api_secret,
        settings.instamed_outlet_id,
    )
    found = _instamed.get(marks)
    if found is None:
        found = InstaMedPayments(
            api_key=settings.instamed_api_key,
            api_secret=settings.instamed_api_secret,
            outlet_id=settings.instamed_outlet_id,
            api_url=settings.instamed_api_url,
            page_url=settings.instamed_page_url,
        )
        _instamed[marks] = found
    return found


def build_payment_provider(settings: Settings) -> PaymentPort | None:
    """Run Payments when `CONNECT_PATIENT_PAYMENTS_PROVIDER=runpayments` and its details
    are set; CardConnect (`cardconnect`) or InstaMed (`instamed`) likewise. A provider
    named but not fully set up is "not set up": nothing is offered rather than the wrong
    provider. Otherwise on a developer's machine (`CONNECT_ENV=local`) the local fake stands
    in, one per process, for billing and for Intake's payment link alike; anywhere else
    there is none, and paying online is not offered."""
    if settings.patient_payments_provider == "runpayments" and settings.runpayments_api_key:
        run = _runpayments(settings)
        if run.configured:
            return run
    if settings.patient_payments_provider == "cardconnect":
        cardconnect = _cardconnect_payments(settings)
        if cardconnect.configured:
            return cardconnect
    if settings.patient_payments_provider == "instamed":
        instamed = _instamed_payments(settings)
        if instamed.configured:
            return instamed
    if settings.env == "local":
        return _fake_payments()
    return None


def stored_card_port(provider: PaymentPort | None) -> StoredCardPort | None:
    """The provider's saved cards (decision P22, changed 30 November 2026): Run Payments once
    `CONNECT_RUNPAYMENTS_STORED_CARDS=true` (Run has turned stored cards on for the merchant
    account), or the local fake on a developer's machine. None: the patient link offers
    paying on the provider's page, or at setup, as before."""
    if isinstance(provider, RunPayments):
        return provider if provider.stored_cards else None
    if isinstance(provider, FakePayments):
        return provider
    return None


class BillingCardRules:
    """The card charges ask Intake's own settings: nothing charges in Shadow (the payment
    step belongs to the scheduling assistant) or without an Intake employee; a receipt
    names the practice and its call-back phone."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def _settings(self, tenant_id: UUID) -> IntakeSettings | None:
        row = await self._session.get(IntakeAgentRow, tenant_id)
        return settings_from_json(row.settings) if row is not None else None

    async def may_charge(self, tenant_id: UUID) -> bool:
        found = await self._settings(tenant_id)
        return found is not None and found.level("scheduling_assistant") != "shadow"

    async def sender(self, tenant_id: UUID) -> tuple[str, str]:
        found = await self._settings(tenant_id)
        return (found.practice_name, found.callback_phone) if found else ("", "")


class BillingReceipts:
    """A receipt by email, else by text, through `messaging` as a care message: it goes
    only with the patient's consent for that channel, and waits out quiet hours."""

    def __init__(self, session: AsyncSession, messaging: MessagingService) -> None:
        self._contacts = SqlContactStore(session)
        self._messaging = messaging

    async def send(
        self, tenant_id: UUID, contact_id: UUID, charge_id: UUID, text: str, *, key: str
    ) -> bool:
        person = await self._contacts.get(tenant_id, contact_id)
        if person is None:
            return False
        channel: Channel
        if person.email:
            channel, address = "email", person.email
        elif person.mobile:
            channel, address = "text", person.mobile
        else:
            return False
        message = await self._messaging.send(
            Outgoing(
                tenant_id=tenant_id,
                channel=channel,
                contact_id=contact_id,
                address=address,
                body=text,
                purpose="care",
                module=BILLING,
                idempotency_key=key,
                record_type="billing_card_charge",
                record_id=charge_id,
            )
        )
        return message.status != "blocked"


class BillingInvoiceFiles:
    """An invoice or statement kept as a text document of the contact, by `documents`."""

    def __init__(self, documents: DocumentService) -> None:
        self._documents = documents

    async def keep(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, title: str, text: bytes
    ) -> UUID:
        document = await self._documents.upload(
            tenant_id,
            by,
            owner_type=CONTACT_OWNER,
            owner_id=contact_id,
            kind=STATEMENT_KIND,
            title=title,
            data=text,
            content_type="text/plain",
        )
        return document.id


class BillingStatements:
    """An invoice or statement sent by email through `messaging`, which asks the contact's
    consent first. A contact with no email address gets nothing."""

    def __init__(self, session: AsyncSession, messaging: MessagingService) -> None:
        self._contacts = SqlContactStore(session)
        self._messaging = messaging

    async def send(
        self,
        tenant_id: UUID,
        by: UUID,
        contact_id: UUID,
        invoice_id: UUID,
        text: str,
        *,
        key: str,
    ) -> UUID | None:
        person = await self._contacts.get(tenant_id, contact_id)
        if person is None or not person.email:
            return None
        message = await self._messaging.send(
            Outgoing(
                tenant_id=tenant_id,
                channel="email",
                contact_id=contact_id,
                address=person.email,
                body=text,
                purpose="transactional",
                module=BILLING,
                idempotency_key=key,
                record_type="billing_invoice",
                record_id=invoice_id,
                sent_by=by,
            )
        )
        return message.id


def payment_services(settings: Settings) -> Callable[[AsyncSession], PatientAccountService]:
    """The patient account on a tenant's session, with this environment's payment provider,
    `documents` for statements and `messaging` to send them."""
    provider = build_payment_provider(settings)
    files = object_store(settings)
    messaging = messaging_services(settings)

    def build(session: AsyncSession) -> PatientAccountService:
        return PatientAccountService(
            SqlPaymentStore(session),
            SqlClaimStore(session),
            provider=provider,
            provider_name=payment_provider_name(provider),
            files=BillingInvoiceFiles(document_service(session, files)),
            statements=BillingStatements(session, messaging(session)),
            work=BillingNeedsYou(session),
        )

    return build


def card_services(settings: Settings) -> Callable[[AsyncSession], CardOnFileService]:
    """A card on file on a tenant's session: this environment's provider's saved cards,
    the patient account to record each charge, `orders` for the delivery and the rental's
    end, Intake's settings for Shadow, `messaging` for receipts and `workqueue` for a
    person's item."""
    provider = build_payment_provider(settings)
    cards = stored_card_port(provider)
    accounts = payment_services(settings)
    messaging = messaging_services(settings)

    def build(session: AsyncSession) -> CardOnFileService:
        return CardOnFileService(
            SqlCardStore(session),
            accounts(session),
            SqlClaimStore(session),
            cards=cards,
            provider_name=payment_provider_name(provider),
            rules=BillingCardRules(session),
            orders=BillingOrders(session),
            receipts=BillingReceipts(session, messaging(session)),
            work=BillingNeedsYou(session),
        )

    return build


# ---- working claims, paper forms and statements (parity batch) ----------------------------

NOBODY = UUID(int=0)
"""Who a document made by a job (a statement run's print file) was added by."""
_RELATIONSHIP: dict[str, Relationship] = {"S": "self", "P": "spouse", "C": "child"}


class BillingFiles:
    """A printed form, statement or invoice kept as a PDF document of its record, by
    `documents` (kind "other": the client's document list has no form kind)."""

    def __init__(self, documents: DocumentService) -> None:
        self._documents = documents

    async def keep(
        self,
        tenant_id: UUID,
        by: UUID | None,
        *,
        owner_type: str,
        owner_id: UUID,
        title: str,
        data: bytes,
        content_type: str,
    ) -> UUID:
        document = await self._documents.upload(
            tenant_id,
            by or NOBODY,
            owner_type=owner_type,
            owner_id=owner_id,
            kind=STATEMENT_KIND,
            title=title,
            data=data,
            content_type=content_type,
        )
        return document.id


def _birth(text: str) -> date | None:
    return _day(text)


def _person_party(person: Person | None) -> Party:
    if person is None:
        return Party()
    name = f"{person.last_name}, {person.first_name} {person.middle_name}".strip(" ,")
    sex = person.gender.strip().upper()[:1]
    return Party(
        name=name.upper(),
        line1=person.address,
        line2=person.address2,
        city=person.city,
        state=person.state,
        zip=person.zip,
        phone=person.phone or person.mobile,
        birth_date=_birth(person.dob),
        sex=sex if sex in ("M", "F") else "",
    )


class BillingFormFacts:
    """What a paper claim form needs beyond the claim, read when it is printed and never
    kept by billing: the patient of `contacts`, the policy and payer of `coverage`, and the
    billing branch (with its tax id) of `tenants`."""

    def __init__(self, session: AsyncSession) -> None:
        self._contacts = SqlContactStore(session)
        self._policies = SqlPolicyStore(session)
        self._payers = SqlPayerStore(session)
        self._branches = SqlBranchStore(session)

    async def facts(self, tenant_id: UUID, claim: Claim) -> ClaimFormFacts:
        person = await self._contacts.get(tenant_id, claim.contact_id)
        patient = _person_party(person if person and person.tenant_id == tenant_id else None)
        policy = await self._policies.get(tenant_id, claim.policy_id) if claim.policy_id else None
        relationship: Relationship = "self"
        insured = patient
        member_id = group = plan = ""
        if policy is not None:
            relationship = _RELATIONSHIP.get(policy.relationship or SELF, "other")
            member_id, group, plan = policy.member_id, policy.group_number, policy.plan_name
            if relationship != "self":
                holder = policy.subscriber
                insured = Party(
                    name=f"{holder.last_name}, {holder.first_name}".strip(" ,").upper(),
                    birth_date=_birth(holder.dob),
                    sex=holder.gender.strip().upper()[:1],
                )
        payer = await self._payers.get(tenant_id, claim.payer_id) if claim.payer_id else None
        payer_party = Party()
        program = "group"
        if payer is not None:
            lines = [x.strip() for x in payer.claims_address.splitlines() if x.strip()]
            payer_party = Party(
                name=payer.name,
                line1=lines[0] if lines else "",
                line2=" ".join(lines[1:]),
                phone=payer.phone,
            )
            program = "medicare" if payer.medicare else "group"
        branch = (
            await self._branches.get(tenant_id, claim.billing_branch_id)
            if claim.billing_branch_id
            else None
        )
        if branch is None:
            branch = await self._branches.default_billing(tenant_id)
        billing = Party()
        tax_id = ""
        if branch is not None and branch.tenant_id == tenant_id:
            billing = Party(
                name=branch.name,
                line1=branch.address.line1,
                line2=branch.address.line2,
                city=branch.address.city,
                state=branch.address.state,
                zip=branch.address.postal_code,
                phone=branch.phone,
            )
            tax_id = "".join(ch for ch in branch.tax_id if ch.isdigit())
        return ClaimFormFacts(
            patient=patient,
            insured=insured,
            payer=payer_party,
            billing=billing,
            member_id=member_id,
            group_number=group,
            plan_name=plan,
            relationship=relationship,
            program="medicare" if program == "medicare" else "group",
            tax_id=tax_id,
        )


class BillingPayers:
    """A payer's appeal days, asked of `coverage`."""

    def __init__(self, session: AsyncSession) -> None:
        self._payers = SqlPayerStore(session)

    async def appeal_days(self, tenant_id: UUID, payer_id: str) -> int:
        payer = await self._payers.get(tenant_id, payer_id) if payer_id else None
        return payer.appeal_days if payer is not None else 60


class BillingMembers:
    """Whether a person is one of the organization's people, asked of `tenants`."""

    def __init__(self, session: AsyncSession) -> None:
        self._members = TenantMembers(session)

    async def is_member(self, tenant_id: UUID, user_id: UUID) -> bool:
        return await self._members.role(tenant_id, user_id) is not None


class BillingMailing:
    """Names and addresses for printed statements and invoices: a patient of `contacts`,
    the billing branch of `tenants` and a facility of `directory`."""

    def __init__(self, session: AsyncSession) -> None:
        self._contacts = SqlContactStore(session)
        self._branches = SqlBranchStore(session)
        self._directory = SqlDirectoryStore(session)

    async def contact(self, tenant_id: UUID, contact_id: UUID) -> Addressee | None:
        person = await self._contacts.get(tenant_id, contact_id)
        if person is None or person.tenant_id != tenant_id:
            return None
        return Addressee(
            name=person.label,
            line1=person.address,
            line2=person.address2,
            city=person.city,
            state=person.state,
            zip=person.zip,
        )

    async def sender(self, tenant_id: UUID) -> tuple[Addressee, str]:
        branch = await self._branches.default_billing(tenant_id)
        if branch is None or branch.tenant_id != tenant_id:
            return Addressee("Your provider"), ""
        return (
            Addressee(
                name=branch.name,
                line1=branch.address.line1,
                line2=branch.address.line2,
                city=branch.address.city,
                state=branch.address.state,
                zip=branch.address.postal_code,
            ),
            branch.phone,
        )

    async def facility(self, tenant_id: UUID, facility_id: UUID) -> Addressee | None:
        place = await self._directory.get_place(tenant_id, facility_id)
        if place is None or place.tenant_id != tenant_id or not place.active:
            return None
        return Addressee(
            name=place.name,
            line1=place.line1,
            line2=place.line2,
            city=place.city,
            state=place.state,
            zip=place.zip,
        )


class BillingReminders:
    """A balance reminder by email, else by text, through `messaging`, which asks the
    patient's consent for that channel and waits out quiet hours."""

    def __init__(self, session: AsyncSession, messaging: MessagingService) -> None:
        self._contacts = SqlContactStore(session)
        self._messaging = messaging

    async def send(
        self, tenant_id: UUID, contact_id: UUID, invoice_id: UUID, text: str, *, key: str
    ) -> tuple[str, UUID | None]:
        person = await self._contacts.get(tenant_id, contact_id)
        if person is None or person.tenant_id != tenant_id:
            return "no_address", None
        channel: Channel
        if person.email:
            channel, address = "email", person.email
        elif person.mobile:
            channel, address = "text", person.mobile
        else:
            return "no_address", None
        message = await self._messaging.send(
            Outgoing(
                tenant_id=tenant_id,
                channel=channel,
                contact_id=contact_id,
                address=address,
                body=text,
                purpose="transactional",
                module=BILLING,
                idempotency_key=key,
                record_type="billing_invoice",
                record_id=invoice_id,
            )
        )
        return ("blocked" if message.status == "blocked" else "sent"), message.id


def work_services(settings: Settings) -> Callable[[AsyncSession], ClaimWorkService]:
    """Working claims on a tenant's session: printed forms kept by `documents`, the form's
    facts asked of `contacts`, `coverage` and `tenants`."""
    claims = claim_services(settings)
    files = object_store(settings)

    def build(session: AsyncSession) -> ClaimWorkService:
        return ClaimWorkService(
            SqlClaimWorkStore(session),
            claims(session),
            files=BillingFiles(document_service(session, files)),
            printer=PdfPrinter(),
            form_facts=BillingFormFacts(session),
            payers=BillingPayers(session),
            members=BillingMembers(session),
        )

    return build


def statement_services(settings: Settings) -> Callable[[AsyncSession], StatementService]:
    """Statement cycles, facility invoices and reminders on a tenant's session: PDFs kept
    by `documents`, statements and reminders sent by `messaging`."""
    accounts = payment_services(settings)
    files = object_store(settings)
    messaging = messaging_services(settings)

    def build(session: AsyncSession) -> StatementService:
        work_store = SqlClaimWorkStore(session)
        return StatementService(
            SqlStatementStore(session),
            SqlPaymentStore(session),
            SqlClaimStore(session),
            accounts(session),
            work_store=work_store,
            holds=work_store,
            work=BillingNeedsYou(session),
            files=BillingFiles(document_service(session, files)),
            printer=PdfPrinter(),
            mailing=BillingMailing(session),
            reminders=BillingReminders(session, messaging(session)),
        )

    return build


# ---- fees, code lists, EOBs, receipt files, clinical answers, the summary -------------


def build_eob_reader(settings: Settings) -> EobReader:
    """Page counts always; reading the values only where intake's document reading is set
    up (the model in our own Azure subscription, or fixed rules on a developer's machine)."""
    from connect.composition.intake.wiring import build_outside  # intake imports this host

    outside = build_outside(settings)
    return PortEobReader(
        pages=outside.pages or DocumentPages(), fields=outside.first, words=outside.words
    )


def fee_service(session: AsyncSession) -> BillingExtrasService:
    """Fees alone (no EOB reading, no posting): for the order watcher and the late-fee
    job."""
    return BillingExtrasService(
        SqlExtrasStore(session), claim_service(session), SqlClaimStore(session)
    )


def extras_services(settings: Settings) -> Callable[[AsyncSession], BillingExtrasService]:
    reader = build_eob_reader(settings)

    def build(session: AsyncSession) -> BillingExtrasService:
        remittances, _edi = _remittance_and_edi(session, settings)
        return BillingExtrasService(
            SqlExtrasStore(session),
            claim_service(session),
            SqlClaimStore(session),
            remittances=remittances,
            reader=reader,
        )

    return build


class BillingCancellationFees:
    """`orders`' watcher: an order moved to cancelled raises its type's cancellation fee,
    once, where the organization set one."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def order_moved(self, order: Order, from_status: str, to_status: str) -> None:
        if to_status != "cancelled" or from_status == "cancelled":
            return
        await fee_service(self._session).order_cancelled(billing_order(order, None))


def build_billing_runtime(settings: Settings) -> BillingRuntime:
    return BillingRuntime(
        pricing=pricing_service,
        claims=claim_services(settings),
        remittances=remittance_services(settings),
        payments=payment_services(settings),
        cards=card_services(settings),
        work=work_services(settings),
        statements=statement_services(settings),
        edi=edi_services(settings),
        extras=extras_services(settings),
        contracts=contract_services(settings),
        routing=routing_service,
        revenue=_revenue_review,
        coding=billing_coding,
        switches=billing_switches,
        governance=fee_governance,
    )


def _revenue_review(session: AsyncSession) -> RevenueReview:
    """The revenue review (wave 2): wired in `composition/checks/sources.py`."""
    from connect.composition.checks.sources import revenue_review

    return revenue_review(session)
