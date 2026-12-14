"""Setup record lists: the field checks, the registry, personal lists, and the service over
a store in memory. Every list and value is invented."""

from __future__ import annotations

from dataclasses import replace
from uuid import UUID

import pytest

from connect.composition.reference.setup_records import RECORD_LISTS, record_registry
from connect.modules.reference.application.records import RecordRegistry, SetupRecords
from connect.modules.reference.domain.records import (
    FieldDef,
    RecordListDef,
    SetupRecord,
    clean_values,
)
from connect.platform.common.errors import NotFoundError, PermissionDeniedError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
ANA = UUID("33333333-3333-4333-8333-333333333333")
BEN = UUID("44444444-4444-4444-8444-444444444444")

SHIFTS = RecordListDef(
    "sample",
    "shifts",
    "Shifts",
    (
        FieldDef("name", "Name", required=True, max_length=20),
        FieldDef("starts", "Starts", "time"),
        FieldDef("on", "On", "date"),
        FieldDef("seats", "Seats", "number", minimum=1, maximum=9),
        FieldDef("kind", "Kind", "choice", choices=("Day", "Night")),
        FieldDef("tags", "Tags", "choices"),
        FieldDef("open", "Open", "bool"),
        FieldDef("mail", "Mail", "email"),
    ),
    unique="name",
)
PROFILE = RecordListDef(
    "sample", "profile", "Profile", (FieldDef("phone", "Phone"),), personal=True
)


class MemoryRecordStore:
    def __init__(self) -> None:
        self.data: dict[UUID, tuple[UUID, SetupRecord]] = {}

    async def rows(self, tenant_id: UUID, owner: str, key: str) -> list[SetupRecord]:
        return [
            row
            for tenant, row in self.data.values()
            if tenant == tenant_id and row.owner == owner and row.key == key
        ]

    async def add(self, tenant_id: UUID, record: SetupRecord) -> None:
        self.data[record.id] = (tenant_id, record)

    async def save(self, tenant_id: UUID, record: SetupRecord) -> None:
        self.data[record.id] = (tenant_id, record)

    async def remove(self, tenant_id: UUID, record_id: UUID) -> None:
        self.data.pop(record_id, None)


def _service() -> SetupRecords:
    return SetupRecords(MemoryRecordStore(), RecordRegistry((SHIFTS, PROFILE)))


def test_values_are_checked_and_tidied_by_their_fields() -> None:
    cleaned = clean_values(
        SHIFTS,
        {
            "name": "  Early   shift ",
            "starts": "07:30:00",
            "on": "2026-12-05",
            "seats": "3",
            "kind": "Day",
            "tags": ["a", "a", "b"],
            "open": True,
            "mail": "desk@example.test",
        },
    )
    assert cleaned["name"] == "Early shift"
    assert cleaned["starts"] == "07:30"
    assert cleaned["seats"] == 3.0
    assert cleaned["tags"] == ["a", "b"]
    assert clean_values(SHIFTS, {"name": "x"})["open"] is False


@pytest.mark.parametrize(
    ("values", "problem"),
    [
        ({}, "Name is required"),
        ({"name": "x", "starts": "late"}, "time of day"),
        ({"name": "x", "on": "05/12/2026"}, "a date"),
        ({"name": "x", "seats": 10}, "at most 9"),
        ({"name": "x", "kind": "Dusk"}, "not a choice"),
        ({"name": "x", "mail": "nobody"}, "not an email"),
        ({"name": "x", "open": "yes"}, "yes or no"),
        ({"name": "x" * 21}, "at most 20"),
        ({"name": "x", "colour": "red"}, "no field colour"),
    ],
)
def test_bad_values_are_refused(values: dict[str, object], problem: str) -> None:
    with pytest.raises(ValidationError, match=problem):
        clean_values(SHIFTS, values)


def test_the_registry_refuses_a_list_twice_or_a_missing_unique_field() -> None:
    with pytest.raises(ValueError, match="twice"):
        RecordRegistry((SHIFTS, SHIFTS))
    with pytest.raises(ValueError, match="has no"):
        RecordRegistry((replace(SHIFTS, unique="missing"),))


def test_the_old_ui_catalog_is_well_formed() -> None:
    assert len(record_registry().all()) == len(RECORD_LISTS)
    assert record_registry().get("intake", "fax_shifts").unique == "name"


async def test_rows_are_added_changed_and_removed_and_the_unique_field_holds() -> None:
    service = _service()
    made = await service.add(TENANT, "sample", "shifts", {"name": "Early"}, by=ANA)
    with pytest.raises(ValidationError, match="already in the list"):
        await service.add(TENANT, "sample", "shifts", {"name": "early"}, by=ANA)
    saved = await service.save(
        TENANT, "sample", "shifts", made.id, {"name": "Late"}, active=False, by=BEN
    )
    assert saved.values["name"] == "Late" and not saved.active and saved.updated_by == BEN
    assert await service.rows(TENANT, "sample", "shifts", include_inactive=False) == []
    await service.remove(TENANT, "sample", "shifts", made.id)
    assert await service.rows(TENANT, "sample", "shifts") == []
    with pytest.raises(NotFoundError):
        await service.rows(TENANT, "sample", "nothing")


async def test_a_personal_list_is_each_persons_own() -> None:
    service = _service()
    with pytest.raises(PermissionDeniedError):
        await service.rows(TENANT, "sample", "profile")
    with pytest.raises(PermissionDeniedError):
        await service.add(TENANT, "sample", "profile", {"phone": "1"}, by=ANA)
    mine = await service.add(TENANT, "sample", "profile", {"phone": "1"}, by=ANA, mine=True)
    await service.add(TENANT, "sample", "profile", {"phone": "2"}, by=BEN, mine=True)
    assert [
        r.values["phone"] for r in await service.rows(TENANT, "sample", "profile", mine=ANA)
    ] == ["1"]
    with pytest.raises(NotFoundError):
        await service.save(TENANT, "sample", "profile", mine.id, {"phone": "9"}, by=BEN, mine=True)
    with pytest.raises(NotFoundError):
        await service.rows(TENANT, "sample", "shifts", mine=ANA)
