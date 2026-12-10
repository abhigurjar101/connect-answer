"""The load format's order type and AI config files: their columns, typing and references.
All codes and names are invented. Loading them as drafts that are never overwritten is the
database test `test_order_type_imports_db.py`."""

from __future__ import annotations

import pytest

from connect.modules.loader.domain.format import (
    BY_KIND,
    KINDS,
    RowProblem,
    check_header,
    clean_row,
    references,
)


def test_order_types_come_last_and_their_ai_configs_after_them() -> None:
    order = [spec.kind for spec in KINDS]
    assert order[-2:] == ["order_types", "order_type_ai_configs"]
    assert BY_KIND["order_types"].owner == BY_KIND["order_type_ai_configs"].owner == "orders"


def test_an_order_type_row_is_typed() -> None:
    spec = BY_KIND["order_types"]
    header = ["legacy_id", "code", "name", "effective_from", "tags", "skip_insurance_claim"]
    assert check_header(spec, header) == []
    assert {f for f, _ in check_header(spec, ["legacy_id", "code"])} == {"name"}
    row = clean_row(
        spec,
        {
            "legacy_id": "OT-1",
            "code": "SLP",
            "name": "Sleep study",
            "effective_from": "2026-01-01",
            "tags": "RUSH|HOME",
            "skip_insurance_claim": "yes",
            "appointment_minutes": "60",
        },
    )
    assert row["tags"] == ["RUSH", "HOME"] and row["skip_insurance_claim"] is True
    assert row["appointment_minutes"] == 60 and row["effective_to"] is None
    with pytest.raises(RowProblem) as found:
        clean_row(spec, {"legacy_id": "OT-2", "code": "X", "name": "Y", "effective_to": "1/2/26"})
    assert found.value.field == "effective_to"


def test_an_ai_config_row_names_its_loaded_type() -> None:
    spec = BY_KIND["order_type_ai_configs"]
    row = clean_row(
        spec, {"legacy_id": "AI-1", "order_type": "OT-1", "name": "Rules", "minimum_percent": "80"}
    )
    assert references(spec, row) == [("order_type", "order_types", "OT-1")]
    plain = clean_row(spec, {"legacy_id": "AI-2", "order_type_code": "CP", "name": "Rules"})
    assert references(spec, plain) == []
