"""Billing's safety switches (wave 3): a missing deductible makes the share unknown, proof of
delivery before a charge or claim, and claims sent only by their recorded route. Each is off
for every organization and changes nothing until a person previews it and switches it on;
the switch is written to the audit log. Also: a route never bypasses an unresolved
mandatory check, and each routed send keeps its required fields, authorization reference,
acknowledgement, attempts and one idempotency key. All names and numbers are invented."""

from __future__ import annotations

import builtins
from dataclasses import dataclass, field, replace
from uuid import UUID, uuid4

import pytest

from connect.modules.billing.application.claims import ClaimService
from connect.modules.billing.application.ports import EligibilityFacts, PolicyFacts
from connect.modules.billing.application.pricing import PricingService
from connect.modules.billing.application.routing import ClaimRouter, RoutingService
from connect.modules.billing.application.switches import BillingSwitchService
from connect.modules.billing.domain.claims import Claim
from connect.modules.billing.domain.orders import BillingOrder, OrderLine
from connect.modules.billing.domain.pricing import (
    COINSURANCE_UNKNOWN,
    DEDUCTIBLE_UNKNOWN,
    FeeLine,
    ShareRule,
    share_inputs,
    share_unknown,
)
from connect.modules.billing.domain.routing import idempotency_key
from connect.modules.billing.domain.scrub import BranchIdentity, blocking
from connect.modules.billing.domain.switches import BillingSwitches, SwitchName
from connect.modules.billing.tests.fakes import (
    NOW,
    TENANT,
    USER,
    KnownAuthorizations,
    KnownCoverage,
    KnownIdentities,
    KnownMedical,
    KnownOrders,
    KnownScrubRules,
    KnownShareRules,
    MemoryClaimStore,
    MemoryPricingStore,
    RaisedItems,
)
from connect.modules.billing.tests.routing_fakes import MemoryRouteStore, MemoryRoutingRules
from connect.modules.billing.tests.work_fakes import MemoryWorkStore
from connect.platform.audit import AuditRecord
from connect.platform.common.errors import ConflictError, ValidationError

CONTACT = uuid4()
GOOD_NPI = "1234567893"
TODAY = NOW.date()


@dataclass
class MemorySwitches:
    kept: dict[UUID, BillingSwitches] = field(default_factory=dict[UUID, BillingSwitches])

    async def switches(self, tenant_id: UUID) -> BillingSwitches | None:
        return self.kept.get(tenant_id)

    async def save_switches(self, switches: BillingSwitches) -> None:
        self.kept[switches.tenant_id] = switches


@dataclass
class KeptAudit:
    entries: list[AuditRecord] = field(default_factory=list[AuditRecord])

    async def record(self, entry: AuditRecord) -> None:
        self.entries.append(entry)


@dataclass
class KnownProofs:
    """Delivered orders whose delivery has no proof, as `orders` would list them."""

    orders: KnownOrders

    async def delivered_without_proof(self, tenant_id: UUID, *, limit: int) -> builtins.list[UUID]:
        return [
            o.id
            for o in self.orders.orders.values()
            if o.delivered_on is not None and not o.delivery_proof
        ][:limit]


class Rig:
    def __init__(self, *, electronic: bool = True) -> None:
        self.orders = KnownOrders()
        self.coverage = KnownCoverage()
        self.medical = KnownMedical()
        self.work = RaisedItems()
        self.store = MemoryClaimStore()
        self.holds = MemoryWorkStore(self.store)
        self.matrix = MemoryRoutingRules()
        self.routes = MemoryRouteStore()
        self.switch_store = MemorySwitches()
        self.audit = KeptAudit()
        self.share_rules = KnownShareRules()
        self.pricing_store = MemoryPricingStore()
        self.pricing = PricingService(
            self.pricing_store,
            orders=self.orders,
            coverage=self.coverage,
            rules=self.share_rules,
            now=lambda: NOW,
            switches=self.switch_store,
        )
        self.router = ClaimRouter(
            RoutingService(self.matrix, self.routes, now=lambda: NOW),
            self.routes,
            self.holds,
            coverage=self.coverage,
            orders=self.orders,
            work=self.work,
            now=lambda: NOW,
        )
        self.claims = ClaimService(
            self.store,
            self.pricing,
            coverage=self.coverage,
            medical=self.medical,
            authorizations=KnownAuthorizations(),
            identities=KnownIdentities(
                BranchIdentity(
                    branch_id=uuid4(),
                    name="Main office",
                    npi=GOOD_NPI,
                    tax_id_given=True,
                    taxonomy="332B00000X",
                    address_whole=True,
                    zip_nine=True,
                )
            ),
            work=self.work,
            scrub_rules=KnownScrubRules(),
            holds=self.holds,
            electronic=electronic,
            now=lambda: NOW,
            routing=self.router,
            coding=None,
            switches=self.switch_store,
            route_log=self.router,
        )
        self.switches = BillingSwitchService(
            self.switch_store,
            estimates=self.pricing_store,
            claims=self.store,
            routes=self.router,
            proofs=KnownProofs(self.orders),
            audit=self.audit,
            now=lambda: NOW,
        )

    async def switch_on(self, name: SwitchName) -> None:
        preview = await self.switches.preview(TENANT, name)
        await self.switches.set(TENANT, USER, name, True, previewed=len(preview.affected))

    async def prices(self) -> None:
        schedule = await self.pricing.add_schedule(TENANT, USER, name="Default")
        await self.pricing.add_version(TENANT, USER, schedule.id, [FeeLine(uuid4(), "A7030", 4000)])

    def policy(self, *, member: bool = True) -> PolicyFacts:
        found = PolicyFacts(
            id=uuid4(),
            contact_id=CONTACT,
            level="P",
            payer_id="P1",
            active=True,
            member_id_given=member,
            plan_number="GOLD-1",
        )
        self.coverage.policies.append(found)
        return found

    def order(self, *, proof: bool = True) -> BillingOrder:
        order = BillingOrder(
            id=uuid4(),
            tenant_id=TENANT,
            contact_id=CONTACT,
            number="ORD-7",
            status="done",
            items=(OrderLine(uuid4(), "A7030"),),
            order_type="CPAP",
            prescriber_name="Dr. Example",
            prescriber_npi=GOOD_NPI,
            delivered_on=TODAY,
            delivery_proof=proof,
        )
        self.orders.orders[order.id] = order
        self.medical.diagnoses_by_order[order.id] = {i.id: ("G47.33",) for i in order.items}
        return order

    async def draft_claim(self, *, proof: bool = True, member: bool = True) -> Claim:
        await self.prices()
        self.policy(member=member)
        order = self.order(proof=proof)
        await self.claims.charge_order(TENANT, order.id, by=USER)
        return (await self.claims.create_claims(TENANT, order.id, by=USER))[0]

    async def ready_claim(self) -> Claim:
        claim = await self.draft_claim()
        result = await self.claims.mark_ready(TENANT, USER, claim.id)
        assert result.moved, result.findings
        return result.view.claim

    def eligibility(self, **given: int | float | None) -> UUID:
        found = EligibilityFacts(
            id=uuid4(),
            payer_id="P1",
            active=True,
            checked_at=NOW,
            contact_id=CONTACT,
            **given,  # pyright: ignore[reportArgumentType]
        )
        self.coverage.results.append(found)
        return found.id


# ---- C0165 / C0235 / C0238: a missing deductible is not zero ---------------------------------


def test_a_missing_deductible_or_coinsurance_is_unknown_in_coverages_words() -> None:
    rule = ShareRule()
    missing = share_inputs(
        10000,
        deductible_remaining_cents=None,
        coinsurance_percent=20.0,
        copay_cents=None,
        out_of_pocket_remaining_cents=None,
    )
    assert share_unknown(missing, rule) == DEDUCTIBLE_UNKNOWN
    assert share_unknown(missing, replace(rule, deductible=False)) == ""
    no_coinsurance = replace(missing, deductible_remaining_cents=0, coinsurance_points=None)
    assert share_unknown(no_coinsurance, rule) == COINSURANCE_UNKNOWN
    assert share_unknown(no_coinsurance, replace(rule, coinsurance=False)) == ""
    assert share_unknown(missing, replace(rule, copay="only")) == "", "the co-payment is all"


async def test_while_the_switch_is_off_a_missing_deductible_still_counts_as_nothing() -> None:
    rig = Rig()
    rig.eligibility(coinsurance_percent=20.0)
    estimate = await rig.pricing.estimate_share(
        TENANT, USER, contact_id=CONTACT, allowed_cents=10000
    )
    assert estimate.result.unknown == "" and estimate.result.patient_cents == 2000


async def test_a_missing_deductible_makes_the_estimate_unknown_never_zero() -> None:
    rig = Rig()
    rig.eligibility(coinsurance_percent=20.0)
    before = await rig.pricing.estimate_share(TENANT, USER, contact_id=CONTACT, allowed_cents=10000)
    preview = await rig.switches.preview(TENANT, "deductible_unknown")
    assert [a.record_id for a in preview.affected] == [before.id]
    assert preview.affected[0].reason == DEDUCTIBLE_UNKNOWN
    await rig.switches.set(TENANT, USER, "deductible_unknown", True, previewed=1)

    estimate = await rig.pricing.estimate_share(
        TENANT, USER, contact_id=CONTACT, allowed_cents=10000
    )
    assert estimate.result.unknown == DEDUCTIBLE_UNKNOWN
    assert [s.what for s in estimate.result.steps] == ["allowed", "unknown"]
    assert estimate.line_shares == ()
    kept = await rig.pricing.estimate(TENANT, estimate.id)
    assert kept.result.unknown == DEDUCTIBLE_UNKNOWN, "kept with the estimate"

    met = rig.eligibility(coinsurance_percent=20.0, deductible_remaining_cents=0)
    known = await rig.pricing.estimate_share(
        TENANT, USER, contact_id=CONTACT, allowed_cents=10000, eligibility_result_id=met
    )
    assert known.result.unknown == "" and known.result.patient_cents == 2000, "met is a figure"


# ---- the switches: off, preview first, audited -----------------------------------------------


async def test_every_switch_is_off_and_switching_one_on_needs_its_preview_and_is_audited() -> None:
    rig = Rig()
    found = await rig.switches.switches(TENANT)
    assert not (found.deductible_unknown or found.proof_before_claim or found.route_enforced)
    with pytest.raises(ValidationError, match="preview"):
        await rig.switches.set(TENANT, USER, "proof_before_claim", True, previewed=None)
    rig.order(proof=False)
    with pytest.raises(ConflictError, match="preview"):
        await rig.switches.set(TENANT, USER, "proof_before_claim", True, previewed=0)
    saved = await rig.switches.set(TENANT, USER, "proof_before_claim", True, previewed=1)
    assert saved.proof_before_claim and saved.updated_by == USER
    entry = rig.audit.entries[-1]
    assert entry.action == "billing.switches.switched" and entry.target_id == "proof_before_claim"
    assert entry.detail["on"] is True and entry.detail["was"] is False
    assert entry.detail["previewed"] == 1
    off = await rig.switches.set(TENANT, USER, "proof_before_claim", False, previewed=None)
    assert not off.proof_before_claim and rig.audit.entries[-1].detail["on"] is False


# ---- C0301: proof of delivery before billing -------------------------------------------------


async def test_while_the_switch_is_off_a_delivery_without_proof_is_charged_and_claimed() -> None:
    rig = Rig()
    claim = await rig.draft_claim(proof=False)
    assert claim.status == "draft"


async def test_with_proof_before_claim_an_unproven_delivery_is_not_charged_or_claimed() -> None:
    rig = Rig()
    await rig.prices()
    rig.policy()
    waiting = rig.order(proof=False)
    proven = rig.order(proof=True)
    preview = await rig.switches.preview(TENANT, "proof_before_claim")
    assert [a.record_id for a in preview.affected] == [waiting.id]
    await rig.switches.set(TENANT, USER, "proof_before_claim", True, previewed=1)

    with pytest.raises(ConflictError, match="no proof"):
        await rig.claims.charge_order(TENANT, waiting.id, by=USER)
    with pytest.raises(ConflictError, match="no proof"):
        await rig.claims.create_claims(TENANT, waiting.id, by=USER)
    await rig.claims.charge_order(TENANT, proven.id, by=USER)
    assert await rig.claims.create_claims(TENANT, proven.id, by=USER)

    rig.orders.orders[waiting.id] = replace(waiting, delivery_proof=True)
    await rig.claims.charge_order(TENANT, waiting.id, by=USER)
    assert await rig.claims.create_claims(TENANT, waiting.id, by=USER)


async def test_the_proof_preview_leaves_out_orders_already_claimed() -> None:
    rig = Rig()
    claim = await rig.draft_claim(proof=False)
    assert claim.status == "draft"
    assert (await rig.switches.preview(TENANT, "proof_before_claim")).affected == ()


# ---- C0557: claim release obeys the recorded route ----------------------------------------


async def test_while_the_switch_is_off_a_paper_route_is_only_recorded() -> None:
    rig = Rig()
    rig.matrix.approved([{"route": "paper_hcfa", "payer_id": "P1"}])
    claim = await rig.ready_claim()
    sent = await rig.claims.submit(TENANT, USER, claim.id, how="electronic")
    assert sent.claim.queued_at is not None


@pytest.mark.parametrize("route", ["paper_hcfa", "portal", "specialized_invoice"])
async def test_with_route_enforced_a_non_electronic_route_blocks_the_electronic_send(
    route: str,
) -> None:
    rig = Rig()
    rig.matrix.approved([{"route": route, "payer_id": "P1"}])
    claim = await rig.ready_claim()
    preview = await rig.switches.preview(TENANT, "route_enforced")
    assert [a.record_id for a in preview.affected] == [claim.id]
    await rig.switches.set(TENANT, USER, "route_enforced", True, previewed=1)

    with pytest.raises(ConflictError, match=r"send it .* not through the clearinghouse"):
        await rig.claims.submit(TENANT, USER, claim.id, how="electronic")
    assert await rig.claims.route_stop(TENANT, claim.id)
    how = "portal" if route == "portal" else "paper"
    sent = await rig.claims.submit(TENANT, USER, claim.id, how=how)
    assert sent.claim.status == "submitted" and sent.claim.submitted_how == how


async def test_with_route_enforced_a_clearinghouse_route_still_sends_electronically() -> None:
    rig = Rig()
    rig.matrix.approved([{"route": "clearinghouse", "payer_id": "P1"}])
    claim = await rig.ready_claim()
    await rig.switch_on("route_enforced")
    assert (await rig.switches.preview(TENANT, "route_enforced")).affected == ()
    sent = await rig.claims.submit(TENANT, USER, claim.id, how="electronic")
    assert sent.claim.queued_at is not None


# ---- C0560: each route keeps its fields, authorization, acknowledgement, retries, key --------


async def test_a_routed_send_keeps_its_fields_authorization_acknowledgement_and_one_key() -> None:
    rig = Rig()
    rig.matrix.approved([{"route": "portal", "payer_id": "P1", "destination": "Payer web"}])
    claim = await rig.ready_claim()
    record = rig.routes.records[-1]
    assert record.route == "portal" and "member_id" in record.required_fields
    assert "destination" in record.required_fields
    key = idempotency_key(claim.id, "portal", record.rule_set_id, record.rule_version)
    assert record.idempotency_key == key and len(key) == 40

    await rig.claims.submit(TENANT, USER, claim.id, how="portal")
    (first,) = await rig.routes.sends(TENANT, claim.id)
    assert (first.idempotency_key, first.attempts, first.retries) == (key, 1, 0)
    assert first.required_fields == record.required_fields and first.how == "portal"
    await rig.claims.acknowledge(
        TENANT, claim.id, "rejected", payer_claim_number="", message="Missing modifier"
    )
    (answered,) = await rig.routes.sends(TENANT, claim.id)
    assert answered.acknowledgement == "rejected" and answered.acknowledged_at is not None

    # Sent again by the same route and matrix version: one transmission, another attempt.
    assert (await rig.claims.mark_ready(TENANT, USER, claim.id)).moved
    await rig.claims.submit(TENANT, USER, claim.id, how="portal")
    (again,) = await rig.routes.sends(TENANT, claim.id)
    assert (again.id, again.attempts, again.retries) == (first.id, 2, 1)


async def test_with_no_routing_matrix_nothing_is_kept_for_a_send() -> None:
    rig = Rig()
    claim = await rig.ready_claim()
    await rig.claims.submit(TENANT, USER, claim.id, how="paper")
    assert rig.routes.records == [] and await rig.routes.sends(TENANT, claim.id) == []


# ---- C0575: a route never bypasses an unresolved mandatory check ----------------------------


async def test_a_route_never_bypasses_an_unresolved_mandatory_check() -> None:
    rig = Rig()
    rig.matrix.approved([{"route": "clearinghouse", "payer_id": "P1"}])
    await rig.switch_on("route_enforced")
    # No member id: the subscriber id check is an error and blocks.
    claim = await rig.draft_claim(member=False)
    result = await rig.claims.mark_ready(TENANT, USER, claim.id)
    assert blocking(result.findings) and not result.moved
    assert result.view.claim.status == "draft"
    assert rig.routes.records == [], "a claim that fails a blocking check is never routed"

    # Even routed directly, the route only records: the check stays, the claim stays.
    decision = await rig.router.route(result.view.claim, TODAY, by=USER)
    assert decision.outcome == "routed" and decision.route == "clearinghouse"
    after = (await rig.claims.view(TENANT, claim.id)).claim
    assert after.status == "draft" and after.findings == result.view.claim.findings
    for how in ("electronic", "paper", "portal"):
        with pytest.raises(ConflictError, match="only a ready claim"):
            await rig.claims.submit(TENANT, USER, claim.id, how=how)  # pyright: ignore[reportArgumentType]
    assert await rig.routes.sends(TENANT, claim.id) == []
    # The router has no path that clears a check, releases a hold or moves a claim.
    public = {n for n in dir(ClaimRouter) if not n.startswith("_")}
    assert public == {"answered", "facts", "latest", "route", "sent"}
