"""Two contract rules of the master prompt, proved (feature audit 2026-12-07, wave 3
verification): no example contract terms are filled in as defaults (a new organization has
no contract, each payer without one is listed as missing, and a contract's terms are only
what a person writes), and Medicare's rates never stand in for a private schedule. All
names, codes and numbers are invented."""

from __future__ import annotations

from connect.modules.billing.domain.contracts import Contract
from connect.modules.billing.tests.fakes import NOW, TENANT, USER
from connect.modules.billing.tests.test_contracts import Rig as ContractRig
from connect.modules.billing.tests.test_contracts import contract
from connect.modules.billing.tests.test_pricing_extras import CONTACT, FEES, line
from connect.modules.billing.tests.test_pricing_extras import Rig as PricingRig


async def test_a_new_organization_has_no_contract_and_each_payer_is_listed_as_missing() -> None:
    rig = ContractRig()
    assert await rig.service.contracts(TENANT, sees_rates=True) == []
    found = await rig.service.readiness(TENANT)
    missing = {i.payer_id for i in found.issues if i.kind == "missing_contract"}
    # Every commercial payer is listed; no default contract was made for any of them.
    assert missing == {"P1", "P2"}


async def test_a_contracts_terms_are_only_what_a_person_wrote() -> None:
    assert Contract.__dataclass_fields__["terms"].default == ""
    rig = ContractRig()
    made = await rig.service.add(TENANT, USER, contract(), sees_rates=True)
    assert made.contract.terms == "" and made.contract.fee_schedule_id is None


async def test_medicare_rates_never_fill_a_private_schedule() -> None:
    rig = PricingRig()
    await rig.pricing.load_medicare(
        TENANT, USER, starts_on=NOW.date().replace(month=1, day=1), part="rates", text=FEES
    )
    # A private (standard) schedule whose line is marked as Medicare-allowed by mistake.
    await rig.schedule([line("A7030", 6000, medicare_allowed=True)], kind="standard")
    rig.contacts.regions[CONTACT] = "TX"
    rig.contacts.zips[CONTACT] = "75001"
    _order, _payer, priced = await rig.pricing.quote_order(TENANT, rig.order("A7030"))
    (only,) = priced
    assert only.quote.charge_cents == 6000
    assert (only.quote.medicare_allowed, only.quote.allowed_from) == (False, "")
    assert only.quote.allowed_cents is None
