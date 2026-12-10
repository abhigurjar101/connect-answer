"""The ICD-10-CM lookup: codes written and compared, an allowed list, CMS's order file, and
the starting list answering until a file is loaded. The file lines are made up in CMS's
layout."""

from __future__ import annotations

import io
import zipfile
from collections.abc import Sequence
from uuid import UUID

import pytest

from connect.modules.reference.application.icd import IcdLookup
from connect.modules.reference.domain.icd import IcdCode, bare, dotted, is_code, off_list
from connect.modules.reference.infrastructure.icd_file import read_order_file
from connect.platform.common.errors import ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")


def _line(order: int, code: str, billable: bool, short: str, long: str) -> str:
    return f"{order:05d} {code:<7} {'1' if billable else '0'} {short:<60} {long}"


class MemoryIcd:
    def __init__(self) -> None:
        self.kept: list[IcdCode] = []
        self.source = ""

    async def count(self, tenant_id: UUID) -> int:
        return len(self.kept)

    async def search(self, tenant_id: UUID, query: str, limit: int) -> list[IcdCode]:
        return [c for c in self.kept if query.casefold() in c.description.casefold()][:limit]

    async def codes(self, tenant_id: UUID, codes: Sequence[str]) -> dict[str, IcdCode]:
        return {c.code: c for c in self.kept if c.code in codes}

    async def replace(self, tenant_id: UUID, codes: Sequence[IcdCode], *, source: str) -> int:
        self.kept = list(codes)
        self.source = source
        return len(self.kept)

    async def last_source(self, tenant_id: UUID) -> str | None:
        return self.source if self.kept else None


def test_codes_are_written_with_a_dot_and_compared_without() -> None:
    assert bare(" g47.33 ") == "G4733"
    assert dotted("g4733") == "G47.33"
    assert dotted("J44") == "J44"
    assert is_code("E11.9") and not is_code("hello")
    allowed = frozenset({"G47.3", "E11"})
    assert off_list(["G47.33", "E11.65", "J44.9"], allowed) == ("J44.9",)
    assert off_list(["J44.9"], frozenset()) == ()


def test_the_order_file_is_read_as_text_or_inside_a_zip() -> None:
    text = "\n".join(
        [
            _line(1, "G4733", True, "Obstructive sleep apnea", "Obstructive sleep apnea (adult)"),
            _line(2, "G47", False, "Sleep disorders", "Sleep disorders"),
            "too short",
        ]
    ).encode()
    found = read_order_file(text)
    assert [(c.code, c.billable) for c in found] == [("G47.33", True), ("G47", False)]
    assert found[0].description == "Obstructive sleep apnea (adult)"
    packed = io.BytesIO()
    with zipfile.ZipFile(packed, "w") as archive:
        archive.writestr("icd10cm_order_2027.txt", text)
    assert [c.code for c in read_order_file(packed.getvalue())] == ["G47.33", "G47"]


async def test_the_starting_list_answers_until_a_file_is_loaded() -> None:
    store = MemoryIcd()
    lookup = IcdLookup(store)
    assert await lookup.loaded(TENANT) == 0
    assert any(c.code == "G47.33" for c in await lookup.search(TENANT, "sleep apnea"))
    assert "G47.33" in await lookup.codes(TENANT, ["g4733", "nonsense"])
    with pytest.raises(ValidationError):
        await lookup.load(TENANT, [], source="empty")
    await lookup.load(TENANT, [IcdCode("Z99.81", "Dependence on supplemental oxygen")], source="t")
    assert [c.code for c in await lookup.search(TENANT, "oxygen")] == ["Z99.81"]
    assert await lookup.codes(TENANT, ["G47.33"]) == {}
