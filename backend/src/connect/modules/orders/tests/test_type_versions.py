"""An order type's version history and its links (C0117, C0118), in memory. Invented codes."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID

import pytest

from connect.modules.orders.application.order_types import OrderTypeService
from connect.modules.orders.domain.lists import DEFAULT_LISTS
from connect.modules.orders.domain.order_types import OrderTypeRecord
from connect.modules.orders.domain.type_versions import (
    TypeLinks,
    TypeVersion,
    changed_sections,
    plain,
)
from connect.modules.orders.tests.fakes import MemoryOrderStore
from connect.modules.orders.tests.type_fakes import EditableLists, MemoryTypeStore
from connect.platform.common.errors import NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
ITEM = UUID("77777777-7777-4777-8777-777777777771")
OTHER = UUID("77777777-7777-4777-8777-777777777772")
NOW = datetime(2026, 12, 7, 9, tzinfo=UTC)


class MemoryVersions:
    def __init__(self) -> None:
        self.kept: list[TypeVersion] = []
        self.linked: dict[tuple[UUID, str], TypeLinks] = {}

    async def latest_version(self, tenant_id: UUID, order_type: str) -> TypeVersion | None:
        found = [v for v in self.kept if (v.tenant_id, v.order_type) == (tenant_id, order_type)]
        return max(found, key=lambda v: v.version) if found else None

    async def add_version(self, version: TypeVersion) -> None:
        assert all(
            (v.tenant_id, v.order_type, v.version)
            != (version.tenant_id, version.order_type, version.version)
            for v in self.kept
        )
        self.kept.append(version)

    async def versions(self, tenant_id: UUID, order_type: str) -> list[TypeVersion]:
        found = [v for v in self.kept if (v.tenant_id, v.order_type) == (tenant_id, order_type)]
        return sorted(found, key=lambda v: -v.version)

    async def version(self, tenant_id: UUID, order_type: str, number: int) -> TypeVersion | None:
        return next(
            (
                v
                for v in self.kept
                if (v.tenant_id, v.order_type, v.version) == (tenant_id, order_type, number)
            ),
            None,
        )

    async def links(self, tenant_id: UUID, order_type: str) -> TypeLinks | None:
        return self.linked.get((tenant_id, order_type))

    async def save_links(self, links: TypeLinks) -> None:
        self.linked[(links.tenant_id, links.order_type)] = links


class FakeProducts:
    async def known(self, tenant_id: UUID, item_ids: Sequence[UUID]) -> set[UUID]:
        return {i for i in item_ids if i == ITEM}


def _service(versions: MemoryVersions | None) -> OrderTypeService:
    lists = EditableLists(DEFAULT_LISTS)
    return OrderTypeService(
        MemoryTypeStore(),
        MemoryOrderStore(),
        lists,
        type_list=lists,
        versions=versions,
        products=FakeProducts(),
        now=lambda: NOW,
    )


async def test_each_change_keeps_a_numbered_version_and_an_unchanged_save_keeps_none() -> None:
    versions = MemoryVersions()
    types = _service(versions)
    await types.save_record(TENANT, USER, OrderTypeRecord(TENANT, "CP", description="CPAP"))
    await types.save_diagnoses(TENANT, USER, "CP", ["G47.33"])
    await types.save_diagnoses(TENANT, USER, "CP", ["G47.33"])

    found = await types.type_versions(TENANT, "CP")
    assert [v.version for v in found] == [2, 1]
    assert found[0].changed == ("diagnoses",)
    assert found[0].by == USER and found[0].at == NOW
    first = await types.type_version(TENANT, "CP", 1)
    assert first.snapshot["record"]["description"] == "CPAP"  # type: ignore[index]
    assert first.snapshot["diagnoses"] == []
    second = await types.type_version(TENANT, "CP", 2)
    assert second.snapshot["diagnoses"] == ["G47.33"]
    with pytest.raises(NotFoundError):
        await types.type_version(TENANT, "CP", 9)


async def test_links_name_employee_capabilities_and_own_products_and_keep_a_version() -> None:
    versions = MemoryVersions()
    types = _service(versions)
    links = await types.save_links(
        TENANT,
        USER,
        "CP",
        capabilities=["Intake", "intake:doctor_request", "intake"],
        product_ids=[ITEM, ITEM],
    )
    assert links.capabilities == ("intake", "intake:doctor_request")
    assert links.product_ids == (ITEM,)
    assert (await types.links(TENANT, "CP")).capabilities == links.capabilities
    latest = (await types.type_versions(TENANT, "CP"))[0]
    assert "links" in latest.changed
    assert latest.snapshot["links"] == {
        "capabilities": ["intake", "intake:doctor_request"],
        "product_ids": [str(ITEM)],
    }
    with pytest.raises(ValidationError):
        await types.save_links(TENANT, USER, "CP", capabilities=[], product_ids=[OTHER])
    with pytest.raises(ValidationError):
        await types.save_links(TENANT, USER, "CP", capabilities=["not a key!"], product_ids=[])
    with pytest.raises(ValidationError):
        await types.save_links(TENANT, USER, "NOPE", capabilities=[], product_ids=[])


async def test_without_a_version_store_saving_works_as_before() -> None:
    types = _service(None)
    view = await types.save_record(TENANT, USER, OrderTypeRecord(TENANT, "CP", description="x"))
    assert view.record.description == "x"


def test_volatile_fields_are_left_out_and_sections_compared() -> None:
    assert plain({"id": 1, "updated_at": NOW, "name": "a"}) == {"name": "a"}
    assert changed_sections(None, {"record": {}, "lines": []}) == ("record", "lines")
    assert changed_sections({"record": {"a": 1}}, {"record": {"a": 1}}) == ()
