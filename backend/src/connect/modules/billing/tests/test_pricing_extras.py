"""Pricing extras: the default price type and modifier, cost and margin, alerts and claim
notes, copying and taking out lines, spreadsheet import, packages, and Medicare rates by
state and ZIP. All names, codes and numbers are invented."""

from __future__ import annotations

from datetime import date
from uuid import UUID, uuid4

import pytest

from connect.modules.billing.application.pricing import PricingService
from connect.modules.billing.domain.orders import BillingOrder, OrderLine
from connect.modules.billing.domain.pricing import FeeLine, PriceAsk, check_lines, pick_line
from connect.modules.billing.domain.pricing_extras import (
    PackageItem,
    read_lines,
    read_medicare_rates,
    read_rural_zips,
)
from connect.modules.billing.tests.fakes import (
    NOW,
    TENANT,
    USER,
    FixedDefaults,
    KnownBranches,
    KnownContacts,
    KnownCoverage,
    KnownOrders,
    MemoryPricingExtrasStore,
    MemoryPricingStore,
    PriceTypeList,
)
from connect.platform.common.errors import ValidationError

CONTACT = uuid4()
TODAY = NOW.date()


def line(code: str, cents: int, **kw: object) -> FeeLine:
    return FeeLine(id=uuid4(), code=code, charge_cents=cents, **kw)  # pyright: ignore[reportArgumentType]


class Rig:
    def __init__(self, modifier: str = "") -> None:
        self.store = MemoryPricingStore()
        self.extras = MemoryPricingExtrasStore()
        self.orders = KnownOrders()
        self.contacts = KnownContacts()
        self.pricing = PricingService(
            self.store,
            orders=self.orders,
            coverage=KnownCoverage(),
            contacts=self.contacts,
            branches=KnownBranches(set()),
            lists=PriceTypeList(),
            extras=self.extras,
            defaults=FixedDefaults(modifier),
            open_orders=self.orders,
            now=lambda: NOW,
        )

    async def schedule(
        self, lines: list[FeeLine], *, payer: str = "", kind: str = "standard"
    ) -> UUID:
        made = await self.pricing.add_schedule(
            TENANT,
            USER,
            name=payer or "Default",
            payer_id=payer,
            kind=kind,  # pyright: ignore[reportArgumentType]
        )
        await self.pricing.add_version(TENANT, USER, made.id, lines)
        return made.id

    def order(self, *codes: str, status: str = "open", order_type: str = "") -> UUID:
        order = BillingOrder(
            id=uuid4(),
            tenant_id=TENANT,
            contact_id=CONTACT,
            number=f"ORD-{len(self.orders.orders) + 1}",
            status=status,
            items=tuple(OrderLine(uuid4(), code) for code in codes),
            self_pay=True,
            order_type=order_type,
            delivered_on=TODAY,
        )
        self.orders.orders[order.id] = order
        return order.id


def test_an_item_with_no_price_type_takes_the_code_default() -> None:
    lines = check_lines(
        [
            line("E0601", 90000, price_type="PUR"),
            line("E0601", 9000, price_type="RENT", preferred=True),
        ]
    )
    chosen = pick_line(lines, PriceAsk(code="E0601", day=TODAY))
    assert chosen is not None and chosen.price_type == "RENT"
    asked = pick_line(lines, PriceAsk(code="E0601", day=TODAY, price_type="PUR"))
    assert asked is not None and asked.price_type == "PUR"
    with pytest.raises(ValidationError, match="one default price type"):
        check_lines(
            [
                line("E0601", 1, price_type="PUR", preferred=True),
                line("E0601", 2, price_type="RENT", preferred=True),
            ]
        )
    with pytest.raises(ValidationError, match="at most 80"):
        check_lines([line("E0601", 1, narrative="x" * 81)])


async def test_cost_alert_note_and_the_default_modifier_reach_the_quote() -> None:
    rig = Rig(modifier="NU")
    await rig.schedule(
        [
            line("A7030", 4000, modifiers=("NU",), cost_cents=1500, alert="Needs a fitting note"),
            line("A7030", 3000, modifiers=("RR",)),
            line("A7034", 2000, narrative="Replacement for a worn mask"),
        ]
    )
    _order, _payer, priced = await rig.pricing.quote_order(TENANT, rig.order("A7030", "A7034"))
    mask, cushion = (p.quote for p in priced)
    assert mask.charge_cents == 4000 and mask.modifiers == ("NU",)
    assert mask.cost_cents == 1500 and mask.margin_cents == 2500
    assert mask.alert == "Needs a fitting note"
    assert cushion.narrative == "Replacement for a worn mask" and cushion.margin_cents is None


async def test_a_version_is_copied_and_lines_taken_out_after_a_preview() -> None:
    rig = Rig()
    source = await rig.schedule([line("E0601", 90000), line("A7030", 4000)])
    target = await rig.schedule([line("E0470", 1)], payer="PAYER2")
    version, copied = await rig.pricing.clone_version(
        TENANT, USER, source, 1, target_schedule_id=target, effective_from=date(2027, 1, 1)
    )
    assert version.number == 2 and {c.code for c in copied} == {"E0601", "A7030"}
    assert "Copied from Default" in version.note
    rig.order("A7030")
    rig.order("A7030", status="cancelled")
    rig.order("E0601")
    newest = await rig.pricing.newest_lines(TENANT, source)
    mask = next(n for n in newest if n.code == "A7030")
    preview = await rig.pricing.inactivation_preview(TENANT, source, [mask.id])
    assert [codes for _id, _number, codes in preview.orders] == [("A7030",)]
    after, kept = await rig.pricing.inactivate_lines(TENANT, USER, source, [mask.id])
    assert after.number == 2 and [k.code for k in kept] == ["E0601"]
    assert after.note == "Taken out: A7030"
    with pytest.raises(ValidationError):
        await rig.pricing.inactivation_preview(TENANT, source, [uuid4()])


SHEET = """Code,Price type,Modifiers,Charge,Allowed,Cost,Authorization,Claim note,Default type
E0601,PUR,NU,"$1,200.00",950.50,400,yes,,
E0601,RENT,RR,120,95,,,Monthly rental,Y
A7030,,NU;KX,40,,12.25,,,
"""


async def test_a_spreadsheet_is_previewed_then_saved_and_bad_rows_stop_it() -> None:
    lines, errors = read_lines(SHEET)
    assert not errors and len(lines) == 3
    first = lines[0]
    assert (first.charge_cents, first.allowed_cents, first.cost_cents) == (120000, 95050, 40000)
    assert first.authorization_required and lines[1].preferred
    assert lines[2].modifiers == ("NU", "KX")

    rig = Rig()
    schedule = await rig.schedule([line("A7030", 3000, modifiers=("KX", "NU")), line("A4604", 500)])
    preview = await rig.pricing.import_preview(TENANT, schedule, SHEET, merge=True)
    assert not preview.errors
    assert preview.added == ("E0601",) and preview.changed == ("A7030",) and preview.removed == ()
    whole = await rig.pricing.import_preview(TENANT, schedule, SHEET, merge=False)
    assert whole.removed == ("A4604",)
    version, saved = await rig.pricing.import_lines(TENANT, USER, schedule, SHEET, merge=True)
    assert version.number == 2 and len(saved) == 4

    bad = "code,charge,price type\nE0601,abc,\nE0602,10,ZZZ\n,5,\n"
    _lines, problems = read_lines(bad)
    assert [p.row for p in problems] == [2, 4]
    preview = await rig.pricing.import_preview(TENANT, schedule, bad, merge=True)
    assert preview.errors
    with pytest.raises(ValidationError, match="row"):
        await rig.pricing.import_lines(TENANT, USER, schedule, bad, merge=True)
    with pytest.raises(ValidationError, match="not a column"):
        read_lines("code,charge,colour\nE0601,1,red\n")


async def test_a_package_is_priced_as_a_set_and_found_for_a_fitting_order() -> None:
    rig = Rig()
    await rig.schedule([line("E0601", 90000), line("A7030", 4000), line("A7034", 2000)])
    package = await rig.pricing.save_package(
        TENANT,
        USER,
        package_id=None,
        name="CPAP starter set",
        items=[PackageItem("E0601"), PackageItem("A7030", quantity=2)],
        order_type="cpap",
        price_cents=95000,
    )
    quoted = await rig.pricing.quote_package(TENANT, package.id)
    assert quoted.items_cents == 98000 and quoted.price_cents == 95000
    assert quoted.difference_cents == -3000 and quoted.unpriced == ()
    fits = await rig.pricing.order_packages(TENANT, rig.order("E0601", "A7030", order_type="CPAP"))
    assert [f.package.name for f in fits] == ["CPAP starter set"]
    assert await rig.pricing.order_packages(TENANT, rig.order("E0601", order_type="CPAP")) == []
    with pytest.raises(ValidationError, match="another package"):
        await rig.pricing.save_package(
            TENANT, USER, package_id=None, name="cpap starter SET", items=[PackageItem("E0601")]
        )
    with pytest.raises(ValidationError, match="each code once"):
        await rig.pricing.save_package(
            TENANT,
            USER,
            package_id=None,
            name="Twice",
            items=[PackageItem("E0601"), PackageItem("E0601")],
        )
    changed = await rig.pricing.save_package(
        TENANT,
        USER,
        package_id=package.id,
        name="CPAP starter set",
        items=[PackageItem("E0601")],
        active=False,
    )
    assert changed.created_at == package.created_at and not changed.active
    assert await rig.pricing.packages(TENANT, active_only=True) == []


FEES = """HCPCS,Mod,Mod2,JURIS,CATG,AL (NR),AL (R),TX (NR),TX (R)
E0601,NU,,D,IN,"$1,000.00",1100.00,900,950
E0601,RR,,D,FS,100.00,110.00,90.00,
A7030,,,D,SU,50,55,45,48
,,,,,,,,
"""

RURAL = """STATE,ZIP CODE,YEAR/QTR
TX,75001,20271
AL,35004-1234,20271
XX,12,20271
"""


async def test_medicare_rates_by_state_and_zip_fill_a_medicare_line() -> None:
    rates, errors = read_medicare_rates(FEES)
    assert not errors and len(rates) == 11
    zips, zip_errors = read_rural_zips(RURAL)
    assert zips == ["35004", "75001"] and [e.row for e in zip_errors] == [4]
    with pytest.raises(ValidationError, match="HCPCS"):
        read_medicare_rates("code,charge\nE0601,1\n")

    rig = Rig()
    starts = date(2026, 1, 1)
    period, problems = await rig.pricing.load_medicare(
        TENANT, USER, starts_on=starts, part="rates", text=FEES, file_name="dme.csv"
    )
    assert period.rates == 11 and problems == []
    period, _ = await rig.pricing.load_medicare(
        TENANT, USER, starts_on=starts, part="rural_zips", text=RURAL
    )
    assert period.rates == 11 and period.rural_zips == 2 and period.rates_file == "dme.csv"

    rural = await rig.pricing.medicare_rate(
        TENANT, code="E0601", modifiers=["NU"], state="TX", zip_code="75001", day=TODAY
    )
    town = await rig.pricing.medicare_rate(
        TENANT, code="E0601", modifiers=["NU"], state="TX", zip_code="75002", day=TODAY
    )
    assert (rural.cents, rural.rural, town.cents) == (95000, True, 90000)
    any_modifier = await rig.pricing.medicare_rate(
        TENANT, code="A7030", modifiers=["KX"], state="AL", zip_code="35010", day=TODAY
    )
    assert any_modifier.cents == 5000
    before = await rig.pricing.medicare_rate(
        TENANT, code="A7030", state="AL", zip_code="35010", day=date(2025, 6, 1)
    )
    assert before.cents is None and "no Medicare rates" in before.why

    await rig.schedule(
        [line("A7030", 6000, medicare_allowed=True), line("A7034", 2000, medicare_allowed=True)],
        kind="medicare",
    )
    rig.contacts.regions[CONTACT] = "TX"
    rig.contacts.zips[CONTACT] = "75001-0000"
    _order, _payer, priced = await rig.pricing.quote_order(TENANT, rig.order("A7030", "A7034"))
    mask, cushion = (p.quote for p in priced)
    assert (mask.allowed_cents, mask.allowed_from) == (4800, "medicare")
    assert (cushion.allowed_cents, cushion.allowed_from) == (None, "")
