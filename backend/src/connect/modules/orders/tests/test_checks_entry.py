"""The wave 3 order entry to qualification checks (builder H1): duplicates, order type and
branch, referring provider and PCP, service area, equipment history, payer and plan,
documentation dates, network, secondary insurance and the payers' order, useful lifetime,
rental or purchase, competitive bidding, clinical reviews, authorization documents,
disclosures, approval by value and the contract; and the order entry switches with their
preview. All names and numbers are invented."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.orders.application.entry import OrderEntryService
from connect.modules.orders.application.ports import CheckSources
from connect.modules.orders.application.service import ItemDraft, OrderDraft, OrderService
from connect.modules.orders.domain.checks import (
    BY_KEY,
    MEDICAL_ONLY,
    REGISTRY,
    CheckSetting,
    ContactState,
    Result,
    Severity,
    clean_settings,
)
from connect.modules.orders.domain.entry import (
    DISCLOSURES,
    ENTRY_KEYS,
    STARTER_REVIEWED,
    Attestation,
    ContractFacts,
    EarlierOrder,
    EntryFacts,
    EntrySwitches,
    NetworkFacts,
    clean_switches,
    date_problems,
    duplicates,
    equipment_on_file,
    judge_entry,
    npi_valid,
    price_mismatches,
    within_lifetime,
)
from connect.modules.orders.domain.lists import DEFAULT_LISTS
from connect.modules.orders.domain.orders import Item, Order
from connect.modules.orders.tests.fakes import (
    FakeContacts,
    FakeCoverage,
    FakeDocuments,
    FixedLists,
    MemoryOrderStore,
)
from connect.modules.orders.tests.type_fakes import FakeBranches
from connect.platform.audit import AuditRecord
from connect.platform.common.errors import ConflictError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
OTHER_USER = UUID("33333333-3333-4333-8333-333333333334")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
BRANCH = UUID("77777777-7777-4777-8777-777777777771")
NOW = datetime(2026, 12, 7, 9, tzinfo=UTC)
TODAY = date(2026, 12, 7)
GOOD_NPI = "1234567893"


def _order(*codes: str, **kw: object) -> Order:
    base = Order(
        id=uuid4(),
        tenant_id=TENANT,
        contact_id=PERSON,
        number="ORD-9",
        status="open",
        created_at=NOW,
        updated_at=NOW,
        items=tuple(Item(uuid4(), code) for code in codes),
        order_date="2026-12-01",
    )
    return replace(base, **kw)  # type: ignore[arg-type]


def _earlier(*codes: str, **kw: object) -> EarlierOrder:
    base = EarlierOrder(
        id=uuid4(),
        number="ORD-1",
        status="open",
        source="person",
        codes=frozenset(codes),
        day=date(2026, 11, 20),
    )
    return replace(base, **kw)  # type: ignore[arg-type]


# ---- the domain -------------------------------------------------------------------------


def test_every_entry_check_is_registered_once_and_starts_off() -> None:
    keys = [c.key for c in REGISTRY]
    assert set(keys) >= ENTRY_KEYS and len(keys) == len(set(keys))
    # Nothing chooses them: no order type's settings name them until a client does.
    assert {"referring_present", "replacement_lifetime", "competitive_bidding"} <= MEDICAL_ONLY
    assert not STARTER_REVIEWED  # The starter data is a draft: "needs your review".
    assert BY_KEY["auth_documents_present"].takes_kinds
    with pytest.raises(ValidationError):
        clean_settings([("auth_documents_present", "warning", [])])


def test_a_duplicate_counts_completed_and_person_entered_orders_not_cancelled_ones() -> None:
    order = _order("E0601")
    done = _earlier("E0601", number="ORD-2", status="done", source="person")
    cancelled = _earlier("E0601", number="ORD-3", status="cancelled")
    deleted = _earlier("E0601", number="ORD-4", deleted=True)
    old = _earlier("E0601", number="ORD-5", day=date(2026, 6, 1))
    other = _earlier("A7030", number="ORD-6")
    found = duplicates(order, [done, cancelled, deleted, old, other])
    assert found == ("order ORD-2 (completed, entered by a person) has E0601",)
    intake = _earlier("E0601", number="ORD-7", source="intake")
    assert duplicates(order, [intake]) == ("order ORD-7 (open, made by intake) has E0601",)


def test_equipment_history_and_useful_lifetime() -> None:
    order = _order("E0601", "A7030")
    delivered = _earlier(
        "E0601", "A7030", status="done", delivered_on=date(2023, 3, 1), day=date(2023, 3, 1)
    )
    assert equipment_on_file(order, [delivered]) == (
        "A7030 delivered on order ORD-1 (2023-03-01)",
        "E0601 delivered on order ORD-1 (2023-03-01)",
    )
    inside = within_lifetime(order, [delivered])
    # Supplies are resupply's: only the device is inside its five-year lifetime.
    assert len(inside) == 1 and inside[0].startswith("E0601 was delivered on 2023-03-01")
    assert "until 2028-03-01" in inside[0] and "lost, stolen" in inside[0]
    long_ago = replace(delivered, delivered_on=date(2020, 1, 1))
    assert within_lifetime(order, [long_ago]) == ()


def test_rental_or_purchase_follows_the_payment_category() -> None:
    order = _order()
    order = replace(
        order,
        items=(
            Item(uuid4(), "E0601", price_type="PUR"),
            Item(uuid4(), "A7030", price_type="RENT"),
            Item(uuid4(), "E0143", price_type="PUR"),
            Item(uuid4(), "E0260"),
        ),
    )
    assert price_mismatches(order) == (
        "E0601 (capped rental) is a purchase: usually a rental",
        "A7030 (supplies) is a rental: usually a purchase",
        "E0260 (capped rental) has no rental or purchase: usually rental",
    )


def test_documentation_dates_are_measured_from_the_right_field() -> None:
    fine = {
        "documents.chart_notes.signed_date": date(2026, 9, 1),
        "intake.signed_date": date(2026, 11, 1),
        "delivery.delivered_on": date(2026, 11, 10),
    }
    assert date_problems(fine) == ((), 2)
    late_visit = fine | {"documents.chart_notes.signed_date": date(2026, 1, 2)}
    problems, _ = date_problems(late_visit)
    assert problems and problems[0].startswith("The face-to-face visit")
    signed_after = fine | {"intake.signed_date": date(2026, 11, 20)}
    problems, _ = date_problems(signed_after)
    assert any(p.startswith("The written order is signed before delivery") for p in problems)
    # The order detail "doctor signed" counts when Intake read no signature date.
    detail_only = {
        "order.doctor_signed_date": date(2026, 11, 1),
        "delivery.delivered_on": date(2026, 10, 1),
    }
    assert date_problems(detail_only)[0]


def test_referring_provider_needs_a_valid_npi_and_pcp_is_optional() -> None:
    assert npi_valid(GOOD_NPI) and not npi_valid("1234567890")
    assert judge_entry("referring_present", _order(), (), None) == (
        False,
        "no referring provider on the order",
    )
    bad = _order(referring_name="Dr. Sample", referring_npi="1234567890")
    assert judge_entry("referring_present", bad, (), None)[1].endswith("fails its check digit")
    good = _order(referring_name="Dr. Sample", referring_npi=GOOD_NPI)
    assert judge_entry("referring_present", good, (), None) == (True, "")
    assert judge_entry("pcp_present", _order(pcp_name="Dr. Primary"), (), None)[0]


def test_network_contract_and_competitive_bidding_words() -> None:
    order = _order("E0601")
    none = EntryFacts(network=NetworkFacts(contract=None, payer="Sample Health"))
    assert "no contract with Sample Health" in judge_entry("in_network", order, (), none)[1]
    disagree = EntryFacts(network=NetworkFacts(contract="2026 rates", payer_says=False))
    assert "says out of network" in judge_entry("in_network", order, (), disagree)[1]
    agree = EntryFacts(network=NetworkFacts(contract="2026 rates", payer_says=True))
    assert judge_entry("in_network", order, (), agree) == (True, "")
    assert judge_entry("in_network", order, (), None) == (False, "not connected")
    candidate = EntryFacts(contract=ContractFacts(candidate="2026 rates"))
    assert judge_entry("contract_linked", order, (), candidate) == (
        False,
        "link the contract in force: 2026 rates",
    )
    in_area = EntryFacts(bid_area="CBA 123")
    ok, words = judge_entry("competitive_bidding", order, (), in_area)
    assert not ok and "competitive bidding area CBA 123" in words
    assert judge_entry("competitive_bidding", order, (), EntryFacts(bid_area=""))[0]
    assert judge_entry("competitive_bidding", _order("A7030"), (), None)[0]


def test_switches_need_an_amount_for_value_approval() -> None:
    with pytest.raises(ValidationError):
        clean_switches(EntrySwitches(TENANT, value_approval=True))
    with pytest.raises(ValidationError):
        clean_switches(EntrySwitches(TENANT, approval_cents=0))


# ---- the service ------------------------------------------------------------------------


@dataclass
class MemoryEntryStore:
    kept: EntrySwitches | None = None
    attested: list[Attestation] = field(default_factory=list[Attestation])

    async def switches(self, tenant_id: UUID) -> EntrySwitches:
        return self.kept or EntrySwitches(tenant_id)

    async def save_switches(self, switches: EntrySwitches) -> None:
        self.kept = switches

    async def attestations(self, tenant_id: UUID, order_id: UUID) -> list[Attestation]:
        return [a for a in self.attested if a.order_id == order_id]

    async def add_attestation(self, attestation: Attestation) -> None:
        self.attested.append(attestation)

    async def withdraw(self, tenant_id: UUID, attestation_id: UUID, by: UUID, at: datetime) -> None:
        self.attested = [
            replace(a, withdrawn_at=at, withdrawn_by=by) if a.id == attestation_id else a
            for a in self.attested
        ]


@dataclass
class FakeEntryHost:
    facts: EntryFacts = field(default_factory=EntryFacts)
    contract: tuple[UUID, str] | None = None
    asked: list[frozenset[str]] = field(default_factory=list[frozenset[str]])

    async def gather(self, order: Order, keys: frozenset[str], day: date) -> EntryFacts:
        self.asked.append(keys)
        return self.facts

    async def contract_in_force(self, order: Order, day: date) -> tuple[UUID, str] | None:
        return self.contract


@dataclass
class Medical:
    async def default(self, tenant_id: UUID) -> Severity | None:
        return None

    async def medical(self, tenant_id: UUID) -> bool:
        return True

    async def missing(self, order: Order) -> tuple[str, ...]:
        return ()


@dataclass
class Audit:
    records: list[AuditRecord] = field(default_factory=list[AuditRecord])

    async def record(self, entry: AuditRecord) -> None:
        self.records.append(entry)


class Rig:
    def __init__(self, *, host: FakeEntryHost | None = None) -> None:
        self.store = MemoryOrderStore()
        self.entry_store = MemoryEntryStore()
        self.host = host or FakeEntryHost()
        self.documents = FakeDocuments()
        self.audit = Audit()
        self.service = OrderService(
            self.store,
            FixedLists(DEFAULT_LISTS),
            sources=CheckSources(
                FakeContacts({PERSON: ContactState(active=True, complete=True)}),
                FakeCoverage(),
                self.documents,
                setup=Medical(),
                entry=self.entry_store,
                entry_host=self.host,
            ),
            branches=FakeBranches({BRANCH}),
            now=lambda: NOW,
        )
        self.entry = OrderEntryService(
            self.service, self.entry_store, host=self.host, audit=self.audit, now=lambda: NOW
        )

    async def add(self, *codes: str, **kw: object) -> Order:
        draft = OrderDraft(contact_id=PERSON, order_type="CP", **kw)  # type: ignore[arg-type]
        return await self.service.add(TENANT, USER, draft, [ItemDraft(c) for c in codes])

    async def intake_order(self, *codes: str, **kw: object) -> Order:
        order = _order(*codes, **({"source": "intake", "order_type": "CP"} | kw))
        await self.service.record(order, by_module="intake")
        return order

    async def results(self, order_id: UUID) -> dict[str, Result]:
        found = await self.service.run_checks(TENANT, order_id)
        return {r.key: r for r in found.results}


async def test_the_checks_read_orders_own_facts_and_ask_the_host_only_for_its_own() -> None:
    rig = Rig()
    first = await rig.add("E0601")
    await rig.service.move(TENANT, first.id, "done", by=USER)
    second = await rig.add("E0601", branch_id=BRANCH)
    found = await rig.results(second.id)
    assert found["duplicate_order"].state == "failed"
    assert "completed, entered by a person" in found["duplicate_order"].detail
    assert found["equipment_history"].detail.startswith("a person reviews: E0601 delivered")
    assert found["replacement_lifetime"].state == "failed"
    assert found["order_type_known"].state == "passed"
    assert found["branch_known"].state == "passed"
    assert found["referring_present"].state == "failed"
    # Shown as information: no setting chooses them.
    assert all(found[k].severity == "information" for k in ENTRY_KEYS if k in found)
    assert rig.host.asked and rig.host.asked[-1] <= frozenset(
        {
            "service_area",
            "payer_plan_known",
            "documentation_dates",
            "in_network",
            "secondary_insurance",
            "payers_ordered",
            "competitive_bidding",
            "contract_linked",
        }
    )


async def test_an_unknown_branch_on_an_intake_order_fails_its_check() -> None:
    rig = Rig()
    order = await rig.intake_order("E0601", branch_id=uuid4())
    found = await rig.results(order.id)
    assert found["branch_known"].detail == "the branch is not one of your branches"


async def test_a_chosen_entry_check_warns_and_never_blocks_the_move() -> None:
    rig = Rig()
    await rig.service.save_check_settings(
        TENANT, USER, "", "done", [("referring_present", "warning", [])]
    )
    order = await rig.add("E0601")
    moved = await rig.service.move(TENANT, order.id, "done", by=USER)
    assert moved.order.status == "done"
    assert [(r.key, r.state) for r in moved.outcome.results] == [("referring_present", "failed")]


async def test_referring_and_pcp_are_kept_and_a_change_that_leaves_them_out_keeps_them() -> None:
    rig = Rig()
    order = await rig.add(
        "E0601", referring_name="Dr. Sample", referring_npi=GOOD_NPI, pcp_name="Dr. Primary"
    )
    assert order.referring_npi == GOOD_NPI and order.pcp_name == "Dr. Primary"
    changed = await rig.service.change(
        TENANT, USER, order.id, OrderDraft(contact_id=PERSON, order_type="CP")
    )
    assert changed.referring_npi == GOOD_NPI and changed.pcp_name == "Dr. Primary"
    cleared = await rig.service.change(
        TENANT, USER, order.id, OrderDraft(contact_id=PERSON, order_type="CP", pcp_name="")
    )
    assert cleared.pcp_name == "" and cleared.referring_name == "Dr. Sample"
    with pytest.raises(ValidationError):
        await rig.add("E0601", referring_npi="123")
    # A module saving its order never clears them.
    await rig.service.update(replace(cleared, referring_npi="", referring_name=""))
    kept = await rig.service.existing(TENANT, order.id)
    assert kept.referring_npi == GOOD_NPI


async def test_intake_validation_is_off_until_switched_on_after_a_preview() -> None:
    rig = Rig()
    # Off: Intake's order with a type off the list is kept, as today.
    odd = await rig.intake_order("E0601", order_type="ZZ")
    assert (await rig.service.existing(TENANT, odd.id)).order_type == "ZZ"
    proposed = EntrySwitches(TENANT, intake_validation=True)
    preview = await rig.entry.preview(TENANT, proposed)
    assert preview.intake_refused == ("ORD-9",) and preview.notes
    with pytest.raises(ValidationError, match="preview first"):
        await rig.entry.save(TENANT, USER, proposed, previewed=None)
    await rig.entry.save(TENANT, USER, proposed, previewed=len(preview.intake_refused))
    assert rig.audit.records[-1].action == "orders.entry_switches_changed"
    with pytest.raises(ValidationError, match="not on your list"):
        await rig.intake_order("E0601", order_type="ZZ")
    with pytest.raises(ValidationError, match="branch"):
        await rig.intake_order("E0601", branch_id=uuid4())
    await rig.intake_order("E0601", branch_id=BRANCH)  # A valid one is kept.


async def test_value_approval_holds_orders_at_or_above_the_amount_intakes_included() -> None:
    rig = Rig()
    below = await rig.add("E0601")
    assert below.approval == ""
    switches = EntrySwitches(TENANT, value_approval=True, approval_cents=50_000)
    big = _order("K0001", source="intake", order_type="CP")
    big = replace(big, items=(Item(uuid4(), "K0001", charge_cents=60_000),))
    await rig.service.record(big, by_module="intake")
    assert (await rig.service.existing(TENANT, big.id)).approval == ""  # Off: as today.
    preview = await rig.entry.preview(TENANT, switches)
    assert preview.value_pending == ("ORD-9",)
    await rig.entry.save(TENANT, USER, switches, previewed=1)
    again = replace(big, id=uuid4(), number="ORD-10")
    await rig.service.record(again, by_module="intake")
    held = await rig.service.existing(TENANT, again.id)
    assert held.approval == "pending"
    with pytest.raises(ConflictError):
        await rig.service.move(TENANT, held.id, "done", by_module="intake", run_checks=False)
    found = await rig.results(held.id)
    assert found["value_approved"].detail == "the order's value needs a manager's approval"
    # A person's order priced up past the amount waits too.
    person = await rig.add("E0601")
    raised = await rig.service.add_item(
        TENANT, USER, person.id, ItemDraft("K0001", charge_cents=70_000)
    )
    assert raised.approval == "pending"


async def test_second_clinical_review_needs_another_person_and_disclosures_are_tracked() -> None:
    rig = Rig()
    order = await rig.add("E0601")
    await rig.entry.attest(TENANT, order.id, USER, "clinical_review", note="Fits the policy")
    with pytest.raises(ValidationError, match="another person"):
        await rig.entry.attest(TENANT, order.id, USER, "clinical_review")
    found = await rig.results(order.id)
    assert found["second_clinical_review"].detail.startswith("one clinical review recorded")
    await rig.entry.attest(TENANT, order.id, OTHER_USER, "clinical_review")
    assert (await rig.results(order.id))["second_clinical_review"].state == "passed"
    for code in DISCLOSURES:
        await rig.entry.attest(TENANT, order.id, USER, "disclosure", code=code)
    with pytest.raises(ValidationError, match="already"):
        await rig.entry.attest(TENANT, order.id, USER, "disclosure", code="warranty")
    assert (await rig.results(order.id))["disclosures_given"].state == "passed"
    warranty = next(a for a in rig.entry_store.attested if a.code == "warranty")
    kept = await rig.entry.withdraw(TENANT, order.id, warranty.id, USER)
    assert any(a.id == warranty.id and a.withdrawn_at is not None for a in kept)
    assert "Warranty" in (await rig.results(order.id))["disclosures_given"].detail
    await rig.service.move(TENANT, order.id, "done", by=USER)
    with pytest.raises(ConflictError):
        await rig.entry.attest(TENANT, order.id, USER, "disclosure", code="warranty")


async def test_authorization_documents_are_read_only_when_an_item_needs_one() -> None:
    rig = Rig()
    await rig.service.save_check_settings(
        TENANT, USER, "", "done", [("auth_documents_present", "error", ["RX", "CMN"])]
    )
    no_auth = await rig.add("E0601")
    assert (await rig.service.move(TENANT, no_auth.id, "done", by=USER)).order.status == "done"
    needs = await rig.add()
    needs = await rig.service.add_item(
        TENANT, USER, needs.id, ItemDraft("K0001", authorization_required=True)
    )
    with pytest.raises(ConflictError, match="missing for the authorization: RX, CMN"):
        await rig.service.move(TENANT, needs.id, "done", by=USER)
    rig.documents.kinds_of[needs.id] = frozenset({"RX", "CMN"})
    assert (await rig.service.move(TENANT, needs.id, "done", by=USER)).order.status == "done"


async def test_the_contract_in_force_is_linked_and_passes_its_check() -> None:
    contract = uuid4()
    rig = Rig(
        host=FakeEntryHost(
            EntryFacts(contract=ContractFacts(candidate="2026 rates")), (contract, "2026 rates")
        )
    )
    order = await rig.add("E0601")
    found = await rig.results(order.id)
    assert found["contract_linked"].detail == "link the contract in force: 2026 rates"
    with pytest.raises(ValidationError):
        await rig.entry.link_contract(TENANT, order.id, USER, uuid4())
    linked = await rig.entry.link_contract(TENANT, order.id, USER, contract)
    assert linked.contract_id == contract
    assert (await rig.results(order.id))["contract_linked"].state == "passed"


async def test_host_facts_are_judged_and_missing_ones_never_pass() -> None:
    rig = Rig(
        host=FakeEntryHost(
            EntryFacts(
                service_area="ZIP 99999 is not in any of your service areas",
                plan_problems=("plan GOLD is not one of payer P1's plans",),
                secondary_problems=("the payer's answer names other coverage (Other) not on file",),
                order_problems=("2 policies in force at level P: choose which pays first",),
                dates={
                    "documents.study.signed_date": TODAY - timedelta(days=500),
                    "order.order_date": TODAY,
                },
            )
        )
    )
    order = await rig.add("E0601")
    found = await rig.results(order.id)
    assert found["service_area"].detail.startswith("ZIP 99999")
    assert found["payer_plan_known"].state == "failed"
    assert found["secondary_insurance"].state == "failed"
    assert found["payers_ordered"].state == "failed"
    assert found["documentation_dates"].detail.startswith("The study or test")
    assert found["in_network"].detail == "not connected"
    bare = Rig(host=FakeEntryHost())
    found = await bare.results((await bare.add("E0601")).id)
    assert found["service_area"].detail == "not checked: no service areas are set up"


def test_a_check_setting_for_an_entry_check_is_kept_like_any_other() -> None:
    assert clean_settings([("duplicate_order", "warning", [])]) == (
        CheckSetting("duplicate_order", "warning"),
    )
