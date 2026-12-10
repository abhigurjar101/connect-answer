"""The HCPCS and ICD-10 code tables: a code added by hand, a kept code's own fields
changed, and the checks on what is written. The codes are real public codes; the
organization's fields are invented."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from connect.modules.reference.application.code_tables import CodeSearch, CodeTables
from connect.modules.reference.domain.code_tables import HcpcsEntry, IcdEntry
from connect.platform.common.errors import ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
PERSON = UUID("22222222-2222-4222-8222-222222222222")
NOW = datetime(2026, 12, 5, 9, 0, tzinfo=UTC)


class MemoryTables:
    def __init__(self) -> None:
        self.hcpcs_rows: dict[str, HcpcsEntry] = {}
        self.icd_rows: dict[str, IcdEntry] = {}

    async def hcpcs(self, tenant_id: UUID, search: CodeSearch) -> tuple[list[HcpcsEntry], int]:
        found = [e for e in self.hcpcs_rows.values() if e.code.startswith(search.code)]
        return found, len(found)

    async def hcpcs_entry(self, tenant_id: UUID, code: str) -> HcpcsEntry | None:
        return self.hcpcs_rows.get(code)

    async def save_hcpcs(self, tenant_id: UUID, entry: HcpcsEntry) -> None:
        self.hcpcs_rows[entry.code] = entry

    async def icd(self, tenant_id: UUID, search: CodeSearch) -> tuple[list[IcdEntry], int]:
        found = list(self.icd_rows.values())
        return found, len(found)

    async def icd_entry(self, tenant_id: UUID, code: str) -> IcdEntry | None:
        return self.icd_rows.get(code)

    async def save_icd(self, tenant_id: UUID, entry: IcdEntry) -> None:
        self.icd_rows[entry.code] = entry


async def test_a_hcpcs_code_is_added_by_hand_and_a_loaded_one_keeps_its_file_fields() -> None:
    store = MemoryTables()
    store.hcpcs_rows["E0601"] = HcpcsEntry(
        "E0601", "Cont airway pressure device", pricing_indicator="36", created_at=NOW
    )
    tables = CodeTables(store, now=lambda: NOW)
    changed = await tables.save_hcpcs(
        TENANT,
        PERSON,
        HcpcsEntry(" e0601 ", "CPAP device", category="CR", kind="DME", penalty=True),
    )
    assert changed.pricing_indicator == "36" and not changed.by_hand and changed.penalty
    added = await tables.save_hcpcs(TENANT, PERSON, HcpcsEntry("A9999", "Our own supply"))
    assert added.by_hand and added.created_by == PERSON and added.created_at == NOW
    found, total = await tables.hcpcs(TENANT, CodeSearch(code="e06"))
    assert total == 1 and found[0].kind == "DME"
    with pytest.raises(ValidationError):
        await tables.save_hcpcs(TENANT, PERSON, HcpcsEntry("E06", "Too short"))
    with pytest.raises(ValidationError):
        await tables.save_hcpcs(TENANT, PERSON, HcpcsEntry("E0602", " "))


async def test_an_icd_code_is_written_with_its_dot_and_dated() -> None:
    store = MemoryTables()
    tables = CodeTables(store, now=lambda: NOW)
    saved = await tables.save_icd(
        TENANT,
        PERSON,
        IcdEntry("g4733", "Obstructive sleep apnea", category="SLP", starts_on=date(2026, 1, 1)),
    )
    assert saved.code == "G47.33" and saved.by_hand and saved.category == "SLP"
    with pytest.raises(ValidationError):
        await tables.save_icd(
            TENANT,
            PERSON,
            replace(saved, starts_on=date(2026, 2, 1), ends_on=date(2026, 1, 1)),
        )
    with pytest.raises(ValidationError):
        await tables.save_icd(TENANT, PERSON, IcdEntry("hello", "Not a code"))
