"""Payables' own rules, with no database: the three-way match and its tolerances, aging
buckets, the approval limits, the status tables and what a person may type. All names
and numbers are invented."""

from __future__ import annotations

from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from connect.modules.payables.domain.matching import OpenBill, aging, bucket_of, match
from connect.modules.payables.domain.records import (
    Bill,
    BillLine,
    PoLine,
    PurchaseOrder,
    Settings,
    check_bill_move,
    check_po_move,
    check_settings,
    clean_currency,
    clean_secret_ref,
    may_approve,
)
from connect.platform.common.errors import ConflictError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
VENDOR = UUID("22222222-2222-4222-8222-222222222222")
PO = UUID("33333333-3333-4333-8333-333333333333")
LINE = UUID("44444444-4444-4444-8444-444444444444")
OTHER_LINE = UUID("55555555-5555-4555-8555-555555555555")
NOW = datetime(2026, 11, 27, 15, 0, tzinfo=UTC)


def _po(received: int = 10) -> PurchaseOrder:
    return PurchaseOrder(
        id=PO,
        tenant_id=TENANT,
        number="PO-000001",
        vendor_id=VENDOR,
        status="received",
        currency="USD",
        created_at=NOW,
        updated_at=NOW,
        lines=(PoLine(id=LINE, line_no=1, quantity=10, unit_cost=1000, received=received),),
    )


def _bill(*lines: BillLine, currency: str = "USD") -> Bill:
    return Bill(
        id=UUID("66666666-6666-4666-8666-666666666666"),
        tenant_id=TENANT,
        vendor_id=VENDOR,
        invoice_number="INV-1",
        bill_date=date(2026, 11, 1),
        due_date=date(2026, 12, 1),
        currency=currency,
        status="entered",
        created_at=NOW,
        updated_at=NOW,
        lines=lines,
        po_id=PO,
    )


def test_a_bill_that_agrees_matches() -> None:
    bill = _bill(BillLine(UUID(int=1), 1, 10, 1000, po_line_id=LINE))
    assert match(bill, _po(), {}, Settings(TENANT)) == []
    cheaper = _bill(BillLine(UUID(int=1), 1, 10, 900, po_line_id=LINE))
    assert match(cheaper, _po(), {}, Settings(TENANT)) == []


def test_quantity_price_and_lines_are_checked() -> None:
    settings = Settings(TENANT)
    over = _bill(BillLine(UUID(int=1), 1, 10, 1000, po_line_id=LINE))
    assert match(over, _po(received=8), {}, settings) == [
        "order line 1 is billed for 10; 8 were received"
    ]
    assert match(over, _po(), {LINE: 3}, settings) == [
        "order line 1 is billed for 13; 10 were received"
    ]
    dear = _bill(BillLine(UUID(int=1), 1, 10, 1051, po_line_id=LINE))
    assert match(dear, _po(), {}, settings) == ["line 1 costs 10.51 each; 10.00 was ordered"]
    loose = Settings(TENANT, price_tolerance_percent=5, price_tolerance_amount=1)
    assert match(dear, _po(), {}, loose) == []
    stray = _bill(BillLine(UUID(int=1), 1, 1, 50, description="Freight"))
    assert match(stray, _po(), {}, settings) == ["line 1 is not on purchase order PO-000001"]
    wrong = _bill(BillLine(UUID(int=1), 1, 1, 50, po_line_id=OTHER_LINE), currency="EUR")
    assert len(match(wrong, _po(), {}, settings)) == 2
    assert match(_bill(), None, {}, settings) == ["the bill names no purchase order"]
    tolerant = Settings(TENANT, quantity_tolerance_percent=25)
    assert match(over, _po(received=8), {}, tolerant) == []


def test_aging_buckets() -> None:
    as_of = date(2026, 11, 27)
    assert bucket_of(date(2026, 11, 27), as_of) == "current"
    assert bucket_of(date(2026, 11, 26), as_of) == "days_1_30"
    assert bucket_of(date(2026, 10, 28), as_of) == "days_1_30"
    assert bucket_of(date(2026, 10, 27), as_of) == "days_31_60"
    assert bucket_of(date(2026, 8, 29), as_of) == "days_61_90"
    assert bucket_of(date(2026, 8, 28), as_of) == "days_over_90"
    assert bucket_of(date(2026, 8, 1), as_of) == "days_over_90"
    found = aging(
        [
            OpenBill(UUID(int=1), VENDOR, date(2026, 12, 1), 500),
            OpenBill(UUID(int=2), VENDOR, date(2026, 9, 1), 700),
            OpenBill(UUID(int=3), VENDOR, date(2026, 9, 1), 0),
        ],
        as_of,
    )
    assert found[VENDOR]["current"] == 500 and found[VENDOR]["days_61_90"] == 700


def test_approval_limits() -> None:
    settings = Settings(TENANT, approval_limits={"owner": None, "admin": 50_000})
    assert may_approve(settings, "owner", 10**9, "EUR")
    assert may_approve(settings, "admin", 50_000, "USD")
    assert not may_approve(settings, "admin", 50_001, "USD")
    assert not may_approve(settings, "admin", 100, "EUR")
    assert not may_approve(settings, "member", 1, "USD")
    assert not may_approve(settings, None, 1, "USD")
    with pytest.raises(ValidationError):
        check_settings(Settings(TENANT, price_tolerance_percent=101))
    with pytest.raises(ValidationError):
        check_settings(Settings(TENANT, currency="usd1"))


def test_status_tables() -> None:
    assert check_po_move("draft", "approved", "") == ""
    with pytest.raises(ValidationError, match="say why"):
        check_po_move("sent", "cancelled", "")
    with pytest.raises(ValidationError, match="say why"):
        check_po_move("partly_received", "closed", "")
    assert check_po_move("received", "closed", "") == ""
    with pytest.raises(ConflictError):
        check_po_move("draft", "sent", "")
    with pytest.raises(ConflictError):
        check_bill_move("entered", "approved", "")
    with pytest.raises(ValidationError, match="say why"):
        check_bill_move("approved", "void", "")
    with pytest.raises(ConflictError):
        check_bill_move("void", "entered", "x")


def test_what_a_person_types() -> None:
    assert clean_currency(" usd ") == "USD"
    with pytest.raises(ValidationError):
        clean_currency("dollars")
    assert clean_secret_ref("vendor-acme-bank") == "vendor-acme-bank"
    with pytest.raises(ValidationError):
        clean_secret_ref("0123456789 routing 021000021")


def test_a_case_converts_to_each_and_its_cost() -> None:
    from connect.modules.payables.domain.records import check_units_per, stock_cost, stock_units

    assert stock_units(2, 10) == 20
    assert stock_cost(1005, 10) == 101
    assert stock_cost(1004, 10) == 100
    assert stock_cost(999, 1) == 999
    with pytest.raises(ValidationError):
        check_units_per(0)


def test_a_tracking_number_names_its_carrier_by_shape() -> None:
    from connect.modules.payables.domain.records import carrier_of

    assert carrier_of("1Z999AA10123456784") == "ups"
    assert carrier_of("9400 1000 0000 0000 0000 00") == "usps"
    assert carrier_of("EC123456789US") == "usps"
    assert carrier_of("123456789012") == "fedex"
    assert carrier_of("FIXTURE-1") == ""


def test_a_direct_purchase_is_received_or_cancelled_with_a_reason() -> None:
    from connect.modules.payables.domain.records import check_purchase_move

    assert check_purchase_move("draft", "received", "") == ""
    assert check_purchase_move("draft", "cancelled", " Never came ") == "Never came"
    with pytest.raises(ValidationError):
        check_purchase_move("draft", "cancelled", "")
    with pytest.raises(ConflictError):
        check_purchase_move("received", "cancelled", "Late")
