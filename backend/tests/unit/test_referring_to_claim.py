"""Wave 3 H1 (C0094, C0209, C0641, C0126): one order's ordering (prescriber), referring and
rendering providers and its payer contract, through `orders` and the host's billing view,
onto the claim billing makes. All names and numbers are invented."""

from __future__ import annotations

from dataclasses import replace
from uuid import uuid4

from connect.composition.billing.wiring import billing_order
from connect.modules.billing.domain.orders import OrderLine
from connect.modules.billing.tests.fakes import NOW, TENANT, USER
from connect.modules.billing.tests.test_claims import CONTACT, GOOD_NPI, TODAY, Rig
from connect.modules.orders.domain.orders import Item, Order

ORDERING_NPI = "1245319599"
REFERRING_NPI = "1679576722"


async def test_referring_ordering_and_rendering_stay_apart_from_order_to_claim() -> None:
    contract = uuid4()
    item = Item(uuid4(), "A7030", quantity=2)
    order = Order(
        id=uuid4(),
        tenant_id=TENANT,
        contact_id=CONTACT,
        number="ORD-77",
        status="done",
        created_at=NOW,
        updated_at=NOW,
        items=(item,),
        prescriber_name="Dr. Ordering Example",
        prescriber_npi=ORDERING_NPI,
        referring_name="Dr. Referring Example",
        referring_npi=REFERRING_NPI,
        contract_id=contract,
    )
    seen = billing_order(order, TODAY)
    assert (seen.prescriber_npi, seen.referring_npi, seen.contract_id) == (
        ORDERING_NPI,
        REFERRING_NPI,
        contract,
    )

    rig = Rig()
    await rig.prices()
    rig.policy()
    seen = replace(seen, items=(OrderLine(item.id, "A7030", quantity=2),))
    rig.orders.orders[seen.id] = seen
    rig.medical.diagnoses_by_order[seen.id] = {item.id: ("G47.33",)}
    await rig.claims.charge_order(TENANT, seen.id, by=USER)
    (claim,) = await rig.claims.create_claims(TENANT, seen.id, by=USER)
    # Ordering: the prescriber. Referring: its own fields. Rendering/billing: the branch.
    assert (claim.prescriber_name, claim.prescriber_npi) == ("Dr. Ordering Example", ORDERING_NPI)
    assert (claim.referring_name, claim.referring_npi) == ("Dr. Referring Example", REFERRING_NPI)
    assert claim.billing_npi == GOOD_NPI and claim.billing_npi not in (ORDERING_NPI, REFERRING_NPI)
    assert claim.contract_id == contract
    kept = await rig.claims.view(TENANT, claim.id)
    assert kept.claim.referring_npi == REFERRING_NPI


async def test_an_order_without_a_referring_provider_makes_a_claim_without_one() -> None:
    rig = Rig()
    await rig.prices()
    rig.policy()
    order = rig.order(OrderLine(uuid4(), "A7030"))
    await rig.claims.charge_order(TENANT, order.id, by=USER)
    (claim,) = await rig.claims.create_claims(TENANT, order.id, by=USER)
    assert claim.referring_npi == "" and claim.contract_id is None
    assert claim.prescriber_npi == GOOD_NPI
