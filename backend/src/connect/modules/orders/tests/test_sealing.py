"""The medical part is sealed, bound to "intake_orders", where Intake first sealed orders: an
order sealed by Intake before the move (one entry per item, in the items' order) opens
unchanged, as does one saved before Intake sealed anything; one saved since keeps its lines
by item id; and a sealed value moved to another order does not open. All values are
invented."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest

from connect.modules.orders.domain.orders import Item, MedicalLine, MedicalPart, Order
from connect.modules.orders.infrastructure.models import OrderRow
from connect.modules.orders.infrastructure.repository import order_of, order_values
from connect.platform.security.field_crypto import FieldCipher, new_data_key, place

KEY = uuid4()
CIPHER = FieldCipher(active_id=KEY, keys={KEY: new_data_key()})
NOW = datetime(2026, 11, 28, tzinfo=UTC)
ITEMS = (Item(uuid4(), "E0601"), Item(uuid4(), "A7030", 2))
ORDER = Order(
    id=uuid4(),
    tenant_id=uuid4(),
    contact_id=uuid4(),
    number="ORD-000001",
    status="open",
    created_at=NOW,
    updated_at=NOW,
    items=ITEMS,
    source="intake",
    medical=MedicalPart(
        lines=(MedicalLine(ITEMS[1].id, ("G47.30",), "Fixture note"),),
        necessity="Fixture necessity",
        details={"delivery_instructions": "Fixture side door"},
    ),
)


def _row(values: Mapping[str, Any], order_id: UUID) -> OrderRow:
    return OrderRow(id=order_id, **values)


def test_a_saved_order_keeps_its_medical_part_only_sealed() -> None:
    values = order_values(ORDER, CIPHER)
    plain = repr({key: value for key, value in values.items() if key != "medical_sealed"})
    sealed = values["medical_sealed"]
    assert isinstance(sealed, bytes)
    for secret in ("G47.30", "Fixture"):
        assert secret not in plain and secret.encode() not in sealed
    assert order_of(_row(values, ORDER.id), ITEMS, CIPHER) == ORDER


def test_an_order_sealed_by_intake_before_the_move_still_opens() -> None:
    before = {
        "items": [
            {"diagnoses": ["G47.33"], "notes": "Fixture one"},
            {"diagnoses": [], "notes": ""},
        ],
        "details": {"order_type": "NS"},
    }
    values = {
        **order_values(ORDER, CIPHER),
        "medical_sealed": CIPHER.seal(
            json.dumps(before), place("intake_orders", "private", ORDER.id)
        ),
    }
    medical = order_of(_row(values, ORDER.id), ITEMS, CIPHER).medical
    assert medical.line(ITEMS[0].id) == MedicalLine(ITEMS[0].id, ("G47.33",), "Fixture one")
    assert medical.line(ITEMS[1].id).diagnoses == ()
    assert medical.details == {"order_type": "NS"} and medical.necessity == ""


def test_an_order_saved_before_intake_sealed_anything_still_reads() -> None:
    values = {
        **order_values(ORDER, CIPHER),
        "medical_sealed": None,
        "items_before_seal": [
            {"hcpcs": "E0601", "diagnoses": ["G47.33"], "notes": ""},
            {"hcpcs": "A7030", "diagnoses": [], "notes": "Fixture two"},
        ],
        "details_before_seal": {"delivery_instructions": "Fixture door"},
    }
    medical = order_of(_row(values, ORDER.id), ITEMS, CIPHER).medical
    assert medical.line(ITEMS[0].id).diagnoses == ("G47.33",)
    assert medical.line(ITEMS[1].id).notes == "Fixture two"
    assert medical.details == {"delivery_instructions": "Fixture door"}


def test_the_medical_part_opens_only_for_its_own_order() -> None:
    values = order_values(ORDER, CIPHER)
    other = replace(ORDER, id=uuid4())
    with pytest.raises(ValueError):
        order_of(_row(values, other.id), ITEMS, CIPHER)
