"""The claim routing matrix (t_0095): off by default, active versus termed rows, an unknown
route held for review with a "Needs you" item, conflicts, the spreadsheet import with its
preview and the legacy labels used only once confirmed. All names and numbers are invented."""

from __future__ import annotations

from datetime import date
from uuid import uuid4

import pytest

from connect.modules.billing.application.claims import ClaimService, ReadyResult
from connect.modules.billing.application.ports import PolicyFacts
from connect.modules.billing.application.pricing import PricingService
from connect.modules.billing.application.routing import ClaimRouter, RoutingService
from connect.modules.billing.domain.claims import SubmitHow
from connect.modules.billing.domain.orders import BillingOrder, OrderLine
from connect.modules.billing.domain.pricing import FeeLine
from connect.modules.billing.domain.routing import (
    STARTER_LABELS,
    RouteFacts,
    RouteLabel,
    RouteRow,
    check_rows,
    clean_routing_rules,
    decide,
)
from connect.modules.billing.domain.scrub import BranchIdentity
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
    MemoryClaimStore,
    MemoryPricingStore,
    RaisedItems,
)
from connect.modules.billing.tests.routing_fakes import MemoryRouteStore, MemoryRoutingRules
from connect.modules.billing.tests.work_fakes import MemoryWorkStore
from connect.platform.common.errors import ConflictError, ValidationError

CONTACT = uuid4()
GOOD_NPI = "1234567893"
TODAY = NOW.date()
DAY = date(2026, 6, 1)

# ---- deciding ---------------------------------------------------------------------------------


def test_no_rows_means_the_matrix_is_off() -> None:
    assert decide([], RouteFacts(day=DAY, payer_id="P1")).outcome == "off"


def test_an_active_row_routes_and_a_termed_one_is_held() -> None:
    rows = [
        RouteRow(route="clearinghouse", payer_id="P1", effective_to=date(2026, 3, 31)),
        RouteRow(route="portal", payer_id="P1", effective_from=date(2026, 4, 1)),
        RouteRow(route="paper_hcfa", payer_id="P2", status="termed"),
    ]
    before = decide(rows, RouteFacts(day=date(2026, 2, 1), payer_id="P1"))
    after = decide(rows, RouteFacts(day=DAY, payer_id="P1"))
    termed = decide(rows, RouteFacts(day=DAY, payer_id="P2"))
    assert (before.outcome, before.route) == ("routed", "clearinghouse")
    assert (after.outcome, after.route) == ("routed", "portal")
    assert termed.outcome == "expired" and termed.needs_review


def test_the_most_specific_row_counts_and_never_falls_back_when_termed() -> None:
    rows = [
        RouteRow(route="clearinghouse"),
        RouteRow(route="portal", payer_id="P1", plan="GOLD 1"),
        RouteRow(route="paper_hcfa", payer_id="P1", plan="SILVER", status="termed"),
    ]
    gold = decide(rows, RouteFacts(day=DAY, payer_id="P1", plan="gold1"))
    silver = decide(rows, RouteFacts(day=DAY, payer_id="P1", plan="SILVER"))
    other = decide(rows, RouteFacts(day=DAY, payer_id="P9"))
    assert gold.route == "portal"
    assert silver.outcome == "expired"
    assert other.route == "clearinghouse"


def test_an_unknown_route_and_a_conflict_need_review() -> None:
    rows = [
        RouteRow(route="clearinghouse", payer_id="P1"),
        RouteRow(route="portal", payer_id="P1", effective_from=date(2026, 1, 1)),
    ]
    assert decide(rows, RouteFacts(day=DAY, payer_id="P3")).outcome == "unknown"
    conflict = decide(rows, RouteFacts(day=DAY, payer_id="P1"))
    assert conflict.outcome == "conflict" and conflict.needs_review
    manual = decide([RouteRow(route="manual_review")], RouteFacts(day=DAY))
    assert manual.outcome == "routed" and manual.needs_review


def test_a_matrix_body_is_cleaned_and_repeats_are_refused() -> None:
    body = clean_routing_rules(
        {"rows": [{"route": "portal", "payer_id": " P1 ", "order_type": "cpap", "plan": "a b"}]}
    )
    assert body["rows"][0]["order_type"] == "CPAP" and body["rows"][0]["plan"] == "AB"
    with pytest.raises(ValidationError, match="not a route"):
        clean_routing_rules({"rows": [{"route": "fax"}]})
    with pytest.raises(ValidationError, match="same payer"):
        check_rows([RouteRow(route="portal", payer_id="P1")] * 2)


# ---- the service: import, preview, labels -----------------------------------------------------


def _service() -> tuple[RoutingService, MemoryRoutingRules, MemoryRouteStore]:
    rules, store = MemoryRoutingRules(), MemoryRouteStore()
    return RoutingService(rules, store, now=lambda: NOW), rules, store


SHEET = (
    "Payer,Order Type,Route,Status,Reason,Effective From\n"
    "P1,CPAP,clearinghouse,Active,Electronic for CPAP,2026-01-01\n"
    "P2,,HCFA,Termed,Paper until termed,\n"
)


async def test_an_import_is_previewed_then_saved_as_a_draft_only() -> None:
    service, rules, _store = _service()
    found = await service.preview(TENANT, SHEET, merge=False)
    assert not found.errors and len(found.rows) == 2 and len(found.added) == 2
    assert found.rows[1].route == "paper_hcfa" and found.rows[1].status == "termed"
    draft = await service.import_rows(TENANT, USER, SHEET, merge=False)
    assert draft.state == "draft"
    # A draft never applies: the matrix stays off until the approver approves it.
    assert await service.current(TENANT) is None
    rules.approve(draft.id)
    current = await service.current(TENANT)
    assert current is not None and len(current.rows) == 2
    changed = await service.preview(
        TENANT, "Payer,Order Type,Route,Effective From\nP1,CPAP,portal,2026-01-01\n", merge=True
    )
    assert changed.added == () and changed.removed == ()
    assert changed.changed == ("P1||||CPAP|2026-01-01",) and len(changed.rows) == 2


async def test_a_bad_row_stops_the_import_and_conflicts_are_warned() -> None:
    service, _rules, _store = _service()
    bad = await service.preview(TENANT, "Payer,Route\nP1,fax\n", merge=False)
    assert bad.errors and bad.errors[0].row == 2
    with pytest.raises(ValidationError, match="row 2"):
        await service.import_rows(TENANT, USER, "Payer,Route\nP1,fax\n", merge=False)
    clash = await service.preview(
        TENANT, "Payer,Route,Effective From\nP1,portal,\nP1,clearinghouse,2026-01-01\n", merge=False
    )
    assert not clash.errors and clash.warnings


async def test_starter_labels_are_generic_unmapped_suggestions_never_saved() -> None:
    """C0055: the global starter labels are generic status words, not one customer's policy.
    Each is listed with no route and unconfirmed, none is stored by listing, and the words are
    unchanged so organizations' saved labels still line up."""
    assert STARTER_LABELS == ("Billing", "Ready For Platform", "Ready for HCFA")
    service, _rules, store = _service()
    listed = await service.labels(TENANT)
    starters = [x for x in listed if x.label in STARTER_LABELS]
    assert len(starters) == len(STARTER_LABELS)
    assert all(x.route is None and not x.confirmed and x.id.int == 0 for x in starters)
    assert store.labels_by_id == {}
    saved = await service.save_label(
        TENANT,
        USER,
        RouteLabel(
            id=uuid4(),
            tenant_id=TENANT,
            label="Billing",
            created_at=NOW,
            updated_at=NOW,
            route="clearinghouse",
        ),
    )
    again = [x for x in await service.labels(TENANT) if x.key == saved.key]
    assert len(again) == 1 and again[0].route == "clearinghouse"


async def test_a_legacy_label_maps_to_a_route_only_once_confirmed() -> None:
    service, _rules, _store = _service()
    sheet = "Payer,Workflow Status\nP1,Ready For Platform\n"
    listed = await service.labels(TENANT)
    assert {x.label for x in listed} >= {"Ready For Platform", "Ready for HCFA"}
    assert all(not x.confirmed for x in listed)
    first = await service.preview(TENANT, sheet, merge=False)
    assert first.errors and "no confirmed route" in first.errors[0].problem
    label = await service.save_label(
        TENANT,
        USER,
        RouteLabel(
            id=uuid4(),
            tenant_id=TENANT,
            label="ready for platform",
            created_at=NOW,
            updated_at=NOW,
            route="portal",
        ),
    )
    assert not (await service.preview(TENANT, sheet, merge=False)).rows
    confirmed = await service.save_label(
        TENANT,
        USER,
        RouteLabel(
            id=label.id,
            tenant_id=TENANT,
            label="",
            created_at=NOW,
            updated_at=NOW,
            route="portal",
            confirmed=True,
        ),
        label_id=label.id,
    )
    assert confirmed.confirmed and confirmed.confirmed_by == USER
    rows = (await service.preview(TENANT, sheet, merge=False)).rows
    assert rows[0].route == "portal" and rows[0].legacy_label == "Ready For Platform"
    with pytest.raises(ConflictError):
        await service.save_label(
            TENANT,
            USER,
            RouteLabel(
                id=uuid4(),
                tenant_id=TENANT,
                label="READY FOR PLATFORM",
                created_at=NOW,
                updated_at=NOW,
            ),
        )


# ---- a claim made ready ------------------------------------------------------------------------


class Rig:
    def __init__(self) -> None:
        self.orders = KnownOrders()
        self.coverage = KnownCoverage()
        self.medical = KnownMedical()
        self.work = RaisedItems()
        self.store = MemoryClaimStore()
        self.holds = MemoryWorkStore(self.store)
        self.rules = MemoryRoutingRules()
        self.routes = MemoryRouteStore()
        self.pricing = PricingService(
            MemoryPricingStore(), orders=self.orders, coverage=self.coverage, now=lambda: NOW
        )
        routing = RoutingService(self.rules, self.routes, now=lambda: NOW)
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
            now=lambda: NOW,
            routing=ClaimRouter(
                routing,
                self.routes,
                self.holds,
                coverage=self.coverage,
                orders=self.orders,
                work=self.work,
                now=lambda: NOW,
            ),
        )

    async def ready_claim(self, payer: str = "P1", order_type: str = "CPAP") -> ReadyResult:
        schedule = await self.pricing.add_schedule(TENANT, USER, name="Default")
        await self.pricing.add_version(TENANT, USER, schedule.id, [FeeLine(uuid4(), "A7030", 4000)])
        self.coverage.policies.append(
            PolicyFacts(
                id=uuid4(),
                contact_id=CONTACT,
                level="P",
                payer_id=payer,
                active=True,
                member_id_given=True,
                plan_number="GOLD-1",
            )
        )
        order = BillingOrder(
            id=uuid4(),
            tenant_id=TENANT,
            contact_id=CONTACT,
            number="ORD-9",
            status="done",
            items=(OrderLine(uuid4(), "A7030"),),
            order_type=order_type,
            prescriber_name="Dr. Example",
            prescriber_npi=GOOD_NPI,
            delivered_on=TODAY,
        )
        self.orders.orders[order.id] = order
        self.medical.diagnoses_by_order[order.id] = {i.id: ("G47.33",) for i in order.items}
        await self.claims.charge_order(TENANT, order.id, by=USER)
        claim = (await self.claims.create_claims(TENANT, order.id, by=USER))[0]
        return await self.claims.mark_ready(TENANT, USER, claim.id)


async def test_with_no_rows_a_claim_is_made_ready_exactly_as_before() -> None:
    rig = Rig()
    result = await rig.ready_claim()
    assert result.moved
    claim_id = result.view.claim.id
    assert rig.routes.records == []
    assert await rig.claims.held(TENANT, claim_id) == ()
    assert rig.work.items == []


async def test_an_active_route_is_recorded_and_the_claim_goes_on() -> None:
    rig = Rig()
    rig.rules.approved([{"route": "clearinghouse", "payer_id": "P1", "plan": "gold-1"}])
    result = await rig.ready_claim()
    claim_id = result.view.claim.id
    record = rig.routes.records[-1]
    assert (record.outcome, record.route, record.claim_id) == ("routed", "clearinghouse", claim_id)
    assert record.facts["plan_given"] == "yes" and "GOLD" not in str(record.facts)
    assert await rig.claims.held(TENANT, claim_id) == ()


async def test_an_unknown_route_holds_the_claim_and_raises_a_manual_task() -> None:
    rig = Rig()
    rig.rules.approved([{"route": "portal", "payer_id": "OTHER"}])
    result = await rig.ready_claim()
    claim_id = result.view.claim.id
    assert result.view.claim.status == "ready"
    held = await rig.claims.held(TENANT, claim_id)
    assert [h.kind for h in held] == ["route_review"]
    assert rig.work.items[-1] == ("billing_claim_route_review", "billing_claim", claim_id)

    how: SubmitHow = "paper"
    with pytest.raises(ConflictError, match="on hold"):
        await rig.claims.submit(TENANT, USER, claim_id, how=how)


async def test_a_termed_route_holds_the_claim() -> None:
    rig = Rig()
    rig.rules.approved([{"route": "portal", "payer_id": "P1", "status": "termed"}])
    result = await rig.ready_claim()
    held = await rig.claims.held(TENANT, result.view.claim.id)
    assert held and held[0].reason.startswith("Route termed")
