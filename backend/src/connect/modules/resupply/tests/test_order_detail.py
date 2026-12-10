"""A resupply order's detail on its cycle, with the records in memory (t_0084). All names
are invented.

- A person sets the owner, the assignee and the order's detail of a cycle in hand; the
  draft order is made with the owner, the assignee, the ordering doctor and the charges.
- The detail is checked: ICD-10 diagnoses (at most four), a two-digit place of service, a
  ten-digit NPI, price lines only for the cycle's products.
- A closed cycle's detail is not changed.
- A person adds a product before the answer; it can then be confirmed and ordered.
- The stored JSON reads back the same, and anything unreadable is left out.
"""

from __future__ import annotations

from datetime import date, timedelta
from uuid import UUID

import pytest

from connect.modules.resupply.domain.cycles import Confirmation
from connect.modules.resupply.domain.detail import (
    OrderDetail,
    PriceLine,
    clean_detail,
    detail_from_json,
    detail_to_json,
)
from connect.modules.resupply.tests.test_resupply import TENANT, TODAY, USER, Rig
from connect.platform.common.errors import ConflictError, ValidationError

OWNER = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")
DOCTOR = UUID("bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb")


async def _cycle(rig: Rig) -> UUID:
    rig.delivered("A7032", TODAY - timedelta(days=28))
    rig.delivered("A7038", TODAY - timedelta(days=29))
    enrolment_id = await rig.enrolled()
    await rig.service.run(TENANT)
    (cycle,), _ = await rig.service.cycles(TENANT, enrolment_id=enrolment_id)
    return cycle.id


def test_the_detail_is_checked() -> None:
    codes = ["A7032", "A7038"]
    cleaned = clean_detail(
        OrderDetail(
            diagnoses=(" g47.33 ", "G47.33", "", "J44.9"),
            place_of_service=" 12 ",
            prescriber_name="  Dr  Ada   Lane ",
            prescriber_npi="1234567893",
            lines=(PriceLine(code="A7038", charge_cents=1500), PriceLine(code="A7032")),
        ),
        codes,
    )
    assert cleaned.diagnoses == ("G47.33", "J44.9")
    assert cleaned.place_of_service == "12" and cleaned.prescriber_name == "Dr Ada Lane"
    assert [line.code for line in cleaned.lines] == ["A7032", "A7038"]
    with pytest.raises(ValidationError, match="ICD-10"):
        clean_detail(OrderDetail(diagnoses=("cough",)), codes)
    with pytest.raises(ValidationError, match="at most 4"):
        clean_detail(OrderDetail(diagnoses=("A01", "A02", "A03", "A04", "A05")), codes)
    with pytest.raises(ValidationError, match="two-digit"):
        clean_detail(OrderDetail(place_of_service="1"), codes)
    with pytest.raises(ValidationError, match="ten digits"):
        clean_detail(OrderDetail(prescriber_npi="12345"), codes)
    with pytest.raises(ValidationError, match="not a product"):
        clean_detail(OrderDetail(lines=(PriceLine(code="E0601"),)), codes)
    with pytest.raises(ValidationError, match="priced twice"):
        clean_detail(OrderDetail(lines=(PriceLine(code="A7032"), PriceLine(code="A7032"))), codes)
    with pytest.raises(ValidationError, match="secondary"):
        clean_detail(OrderDetail(marketing_id=OWNER, secondary_marketing_id=OWNER), codes)


def test_the_stored_detail_reads_back() -> None:
    detail = OrderDetail(
        stat=True,
        billing_on=date(2026, 12, 1),
        prescriber_id=DOCTOR,
        prescriber_name="Dr Ada Lane",
        diagnoses=("G47.33",),
        network="in",
        lines=(PriceLine(code="A7032", charge_cents=1200, self_pay=True),),
    )
    assert detail_from_json(detail_to_json(detail)) == detail
    assert detail_from_json(None) == OrderDetail()
    odd = detail_from_json(
        {"billing_on": "soon", "prescriber_id": "x", "network": "maybe", "lines": [{"x": 1}]}
    )
    assert odd == OrderDetail()


async def test_the_order_is_made_with_the_detail() -> None:
    rig = Rig()
    cycle_id = await _cycle(rig)
    changed = await rig.service.set_detail(
        TENANT,
        cycle_id,
        owner_id=OWNER,
        assignee_id=USER,
        detail=OrderDetail(
            stat=True,
            prescriber_id=DOCTOR,
            prescriber_name="Dr Ada Lane",
            prescriber_npi="1003000126",
            lines=(PriceLine(code="A7032", charge_cents=2500, self_pay=True),),
        ),
    )
    assert changed.owner_id == OWNER and changed.assignee_id == USER and changed.detail.stat
    kept = await rig.service.cycle(TENANT, cycle_id)
    assert kept.detail.prescriber_id == DOCTOR
    await rig.service.confirm(
        TENANT, cycle_id, Confirmation("person", (("A7032", 2), ("A7038", 0))), by=USER
    )
    (made,) = rig.orders.made
    assert made.owner_id == OWNER and made.assignee_id == USER
    assert made.prescriber_name == "Dr Ada Lane" and made.prescriber_npi == "1003000126"
    assert made.charges == (("A7032", 2500),) and made.self_pay
    with pytest.raises(ConflictError, match="closed"):
        await rig.service.set_detail(
            TENANT, cycle_id, owner_id=None, assignee_id=None, detail=OrderDetail()
        )


async def test_without_a_detail_the_original_order_names_the_doctor() -> None:
    rig = Rig()
    cycle_id = await _cycle(rig)
    await rig.service.confirm(TENANT, cycle_id, Confirmation("person", (("A7032", 1),)), by=USER)
    (made,) = rig.orders.made
    assert made.prescriber_npi == "1234567893" and made.owner_id is None and made.charges == ()


async def test_a_person_adds_a_product_before_the_answer() -> None:
    rig = Rig()
    cycle_id = await _cycle(rig)
    added = await rig.service.add_item(
        TENANT, cycle_id, code=" a7035 ", label="Headgear", quantity=1
    )
    headgear = added.item("A7035")
    assert headgear is not None and headgear.due_on == TODAY and headgear.max_quantity == 1
    with pytest.raises(ConflictError, match="already"):
        await rig.service.add_item(TENANT, cycle_id, code="A7035", label="", quantity=1)
    with pytest.raises(ValidationError, match="quantity"):
        await rig.service.add_item(TENANT, cycle_id, code="A7036", label="", quantity=0)
    await rig.service.confirm(
        TENANT, cycle_id, Confirmation("person", (("A7035", 1), ("A7032", 0))), by=USER
    )
    (made,) = rig.orders.made
    assert made.items == (("A7035", 1),)
    with pytest.raises(ConflictError, match="before the patient's answer"):
        await rig.service.add_item(TENANT, cycle_id, code="A7036", label="", quantity=1)
