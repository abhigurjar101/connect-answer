"""The PECOS order check: a warning when the ordering doctor's NPI is not in CMS's Order
and Referring data for equipment, switched on per order type (or per payer) like every
check. CMS's data is a stand-in here: only the NPI is asked. All numbers are invented."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from connect.modules.orders.application.ports import CheckSources
from connect.modules.orders.application.service import ItemDraft, OrderDraft, OrderService
from connect.modules.orders.domain.checks import BY_KEY, ContactState
from connect.modules.orders.domain.lists import DEFAULT_LISTS
from connect.modules.orders.tests.fakes import (
    FakeContacts,
    FakeCoverage,
    FakeDocuments,
    FakePayerChecks,
    FixedLists,
    MemoryOrderStore,
)
from connect.modules.reference.domain.lists import ListDef, Option

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
PERSON = UUID("66666666-6666-4666-8666-666666666661")
NOW = datetime(2026, 12, 3, 9, tzinfo=UTC)
ENROLLED = "1999999984"
NOT_ENROLLED = "1999999976"
PRICE_TYPES = ListDef(
    owner="intake",
    key="price_type",
    label="Rental or purchase",
    group="Order",
    options=(Option("PUR", "Purchase"), Option("RENT", "Rental")),
)


class StandInEnrollment:
    def __init__(self, *, down: bool = False) -> None:
        self.asked: list[str] = []
        self.down = down

    async def enrolled(self, npi: str) -> bool | None:
        self.asked.append(npi)
        return None if self.down else npi == ENROLLED


def _service(enrollment: StandInEnrollment | None) -> OrderService:
    return OrderService(
        MemoryOrderStore(),
        FixedLists((*DEFAULT_LISTS, PRICE_TYPES)),
        sources=CheckSources(
            FakeContacts({PERSON: ContactState(active=True, complete=True)}),
            FakeCoverage(),
            FakeDocuments(),
            FakePayerChecks(),
            enrollment=enrollment,
        ),
        now=lambda: NOW,
    )


async def _order(service: OrderService, npi: str, *, self_pay: bool = False) -> UUID:
    draft = OrderDraft(
        contact_id=PERSON,
        order_type="CP",
        prescriber_name="Pat Exampleson",
        prescriber_npi=npi,
        self_pay=self_pay,
    )
    return (await service.add(TENANT, USER, draft, [ItemDraft("E0601")])).id


def test_the_check_is_registered_as_an_insurance_check() -> None:
    check = BY_KEY["prescriber_pecos"]
    assert check.available and check.insurance
    assert "PECOS" in check.label


async def test_a_doctor_not_enrolled_is_a_warning_that_does_not_block() -> None:
    enrollment = StandInEnrollment()
    service = _service(enrollment)
    await service.save_check_settings(
        TENANT, USER, "CP", "done", [("prescriber_pecos", "warning", ())]
    )
    order = await _order(service, NOT_ENROLLED)
    moved = await service.move(TENANT, order, "done", by=USER)
    (warning,) = moved.outcome.warnings
    assert warning.key == "prescriber_pecos"
    assert f"NPI {NOT_ENROLLED} is not in CMS's Order and Referring data" in warning.detail
    assert enrollment.asked == [NOT_ENROLLED]


async def test_an_enrolled_doctor_passes_and_self_pay_skips_it_without_asking() -> None:
    enrollment = StandInEnrollment()
    service = _service(enrollment)
    order = await _order(service, ENROLLED)
    found = {r.key: r for r in (await service.run_checks(TENANT, order)).results}
    assert found["prescriber_pecos"].state == "passed"
    enrollment.asked.clear()
    paying = await _order(service, NOT_ENROLLED, self_pay=True)
    found = {r.key: r for r in (await service.run_checks(TENANT, paying)).results}
    assert found["prescriber_pecos"].state == "skipped"
    assert enrollment.asked == []


async def test_no_npi_or_no_connection_never_passes() -> None:
    service = _service(StandInEnrollment(down=True))
    order = await _order(service, ENROLLED)
    found = {r.key: r for r in (await service.run_checks(TENANT, order)).results}
    assert found["prescriber_pecos"].state == "failed"
    assert "not connected" in found["prescriber_pecos"].detail
    unwired = _service(None)
    blank = await _order(unwired, "")
    found = {r.key: r for r in (await unwired.run_checks(TENANT, blank)).results}
    assert found["prescriber_pecos"].detail == "the ordering doctor's NPI is not on the order"
