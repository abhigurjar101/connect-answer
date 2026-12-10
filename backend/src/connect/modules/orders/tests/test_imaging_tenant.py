"""A synthetic imaging and cardiac tenant runs the shared order paths (C0054, C0080): the
order type list, default lines, allowed diagnoses, the order checks and the type's events.
Nothing here is DME-specific: an imaging order is an order with a type, lines, diagnoses and
checks. CPT codes and ICD-10 codes below are public code values; every name is invented."""

from __future__ import annotations

import pytest

from connect.modules.orders.application.order_types import LineDraft
from connect.modules.orders.application.service import LineDraft as MedicalLineDraft
from connect.modules.orders.domain.order_types import OrderTypeRecord
from connect.modules.orders.tests.test_order_types import TENANT, USER, Rig
from connect.platform.common.errors import ValidationError

MRI = "MRIB"
CARDIAC = "ECHO"


async def _imaging_rig() -> Rig:
    rig = Rig()
    await rig.lists.add_option(TENANT, MRI, "MRI brain with and without contrast")
    await rig.lists.add_option(TENANT, CARDIAC, "Cardiac echocardiogram")
    await rig.types.save_lines(TENANT, USER, MRI, [LineDraft("70553")])
    await rig.types.save_lines(TENANT, USER, CARDIAC, [LineDraft("93306")])
    await rig.types.save_diagnoses(TENANT, USER, MRI, ["G43", "R51.9"])
    await rig.types.save_diagnoses(TENANT, USER, CARDIAC, ["I50", "R07.9"])
    return rig


async def test_an_imaging_and_a_cardiac_order_take_their_type_lines() -> None:
    rig = await _imaging_rig()
    mri = await rig.order(order_type=MRI)
    echo = await rig.order(order_type=CARDIAC)
    assert [i.code for i in mri.items] == ["70553"]
    assert [i.code for i in echo.items] == ["93306"]
    assert {x.code for x in await rig.types.lines(TENANT, MRI)} == {"70553"}


async def test_the_shared_checks_run_on_imaging_and_cardiac_orders() -> None:
    rig = await _imaging_rig()
    for order_type in (MRI, CARDIAC):
        order = await rig.order(order_type=order_type)
        outcome = await rig.orders.run_checks(TENANT, order.id)
        keys = {r.key for r in outcome.results}
        assert {"items_present", "diagnoses_allowed"} <= keys
        items = next(r for r in outcome.results if r.key == "items_present")
        assert items.state == "passed"


async def test_allowed_diagnoses_follow_the_imaging_and_cardiac_type() -> None:
    rig = await _imaging_rig()
    await rig.types.save_record(
        TENANT, USER, OrderTypeRecord(TENANT, CARDIAC, diagnosis_rule="limit")
    )
    order = await rig.order(order_type=CARDIAC)
    item = order.items[0].id
    with pytest.raises(ValidationError, match=r"G43.1"):
        await rig.orders.put_medical(
            TENANT, USER, order.id, [MedicalLineDraft(item, ("G43.1",))], ""
        )
    # A code under an allowed one (I50) is allowed.
    await rig.orders.put_medical(TENANT, USER, order.id, [MedicalLineDraft(item, ("I50.9",))], "")
