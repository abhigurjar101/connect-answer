"""The old Billing Setup's remaining fields: a fee line's details, a posting code's setup,
and the organization's own Medicare ZIP codes. All values are invented."""

from __future__ import annotations

import builtins
from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.billing.application.medicare_zips import MedicareZipService, ZipSearch
from connect.modules.billing.domain.extras import CodeSetup, clean_setup
from connect.modules.billing.domain.medicare_zips import MedicareZip
from connect.modules.billing.domain.pricing import FeeLine, clean_line, clean_line_details
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
PERSON = UUID("22222222-2222-4222-8222-222222222222")
NOW = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)


def test_line_details_keep_known_fields_and_drop_empty_ones() -> None:
    line = clean_line(
        FeeLine(
            id=uuid4(),
            code="e0601",
            charge_cents=12500,
            details={"billing_uom": " EA ", "taxable": True, "span_flag": False, "cba": ""},
        )
    )
    assert line.details == {"billing_uom": "EA", "taxable": True}
    assert clean_line_details({"rural_allowed_cents": 9000, "billing_qty": 2}, "E0601") == {
        "rural_allowed_cents": 9000,
        "billing_qty": 2,
    }
    with pytest.raises(ValidationError):
        clean_line_details({"colour": "red"}, "E0601")
    with pytest.raises(ValidationError):
        clean_line_details({"rural_allowed_cents": "90"}, "E0601")


def test_a_posting_code_setup_is_checked() -> None:
    setup = clean_setup(CodeSetup(" co ", " pay ", ("45", " 45", "b7"), True))
    assert setup == CodeSetup("CO", "PAY", ("45", "B7"), True)
    with pytest.raises(ValidationError):
        clean_setup(CodeSetup("XX"))


class MemoryZips:
    def __init__(self) -> None:
        self.rows: dict[UUID, MedicareZip] = {}

    async def search(
        self, tenant_id: UUID, search: ZipSearch
    ) -> tuple[builtins.list[MedicareZip], int]:
        found = [r for r in self.rows.values() if not search.state or r.state == search.state]
        return found, len(found)

    async def get(self, tenant_id: UUID, zip_id: UUID) -> MedicareZip | None:
        return self.rows.get(zip_id)

    async def same(self, tenant_id: UUID, row: MedicareZip) -> MedicareZip | None:
        return next(
            (
                r
                for r in self.rows.values()
                if r.zip == row.zip
                and r.schedule_id == row.schedule_id
                and r.active
                and r.id != row.id
            ),
            None,
        )

    async def save(self, row: MedicareZip) -> None:
        self.rows[row.id] = row


async def test_medicare_zip_codes_are_added_once_changed_and_switched_off() -> None:
    store = MemoryZips()
    zips = MedicareZipService(store, now=lambda: NOW)
    row = MedicareZip(uuid4(), uuid4(), "ky", "403569999", NOW, NOW, cba="lex", rural=True)
    added = await zips.add(TENANT, PERSON, row)
    assert (added.state, added.zip, added.cba, added.tenant_id) == (
        "KY",
        "40356-9999",
        "LEX",
        TENANT,
    )
    with pytest.raises(ConflictError):
        await zips.add(TENANT, PERSON, row)
    off = await zips.change(TENANT, PERSON, added.id, replace(added, active=False, region="East"))
    assert not off.active and off.region == "East" and off.created_by == PERSON
    again = await zips.add(TENANT, PERSON, row)
    assert again.active, "a switched-off row does not block the ZIP"
    with pytest.raises(NotFoundError):
        await zips.change(TENANT, PERSON, uuid4(), row)
    with pytest.raises(ValidationError):
        await zips.add(TENANT, PERSON, replace(row, zip="4035"))
    found, total = await zips.search(TENANT, ZipSearch(state="ky"))
    assert total == 2 and len(found) == 2
