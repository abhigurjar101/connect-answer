"""Coverage's payers with storage in memory: the cleaning rules, matching the payer written
on a document, adding, searching, changing, deactivating and reactivating, saving a whole
list, and that one client never sees another's payers. All names and numbers are
invented."""

from __future__ import annotations

from dataclasses import replace
from uuid import UUID

import pytest

from connect.modules.coverage.application.payers import PayerService
from connect.modules.coverage.domain.lists import DEFAULT_LISTS, OWNER, PAYER_DETAIL_LISTS
from connect.modules.coverage.domain.payers import (
    Payer,
    clean_payer,
    clean_payers,
    match_payers,
    payer_matches,
)
from connect.modules.coverage.tests.fakes import MemoryPayerStore
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")


def _service() -> tuple[PayerService, MemoryPayerStore]:
    store = MemoryPayerStore()
    return PayerService(store), store


def test_a_payer_is_cleaned_as_intake_cleaned_it() -> None:
    payer = clean_payer(
        Payer(
            " SHP01 ",
            " Sample Health Plan ",
            (" Sample Health ", " "),
            "availity",
            phone="1 (555) 010-0500",
            fax="555.010.0501",
            auth_fax="",
            notes="  Claims within 90 days.  ",
        )
    )
    assert (payer.payer_id, payer.name, payer.aliases, payer.phone, payer.fax, payer.notes) == (
        "SHP01",
        "Sample Health Plan",
        ("Sample Health",),
        "5550100500",
        "5550100501",
        "Claims within 90 days.",
    )
    with pytest.raises(ValidationError, match="an ID and a name"):
        clean_payer(Payer("", "X"))
    with pytest.raises(ValidationError, match="unknown authorization route"):
        clean_payer(Payer("X", "X", route="pigeon"))
    with pytest.raises(ValidationError, match="website"):
        clean_payer(Payer("X", "X", website="payer.example"))
    with pytest.raises(ValidationError, match="10-digit"):
        clean_payer(Payer("X", "X", auth_fax="12"))
    with pytest.raises(ValidationError, match="between 1 and 365"):
        clean_payer(Payer("X", "X", appeal_days=0))
    with pytest.raises(ValidationError, match="listed twice"):
        clean_payers([Payer("X", "X"), Payer("X", "Y")])


def test_only_active_payers_are_matched_to_a_written_name() -> None:
    payers = [Payer("SHP01", "Sample Health Plan", ("Sample Health",)), Payer("OLD", "Old Plan")]
    assert [g.payer.payer_id for g in match_payers("Sample Health", payers)] == ["SHP01"]
    payers[1] = replace(payers[1], active=False)
    assert match_payers("Old Plan", payers) == ()
    assert payer_matches(payers[0], "sample shp")
    assert not payer_matches(payers[0], "medicare")


def test_the_payer_policy_and_eligibility_lists_belong_to_coverage() -> None:
    assert {item.owner for item in DEFAULT_LISTS} == {OWNER}
    keys = [item.key for item in DEFAULT_LISTS]
    assert keys[:4] == ["insurance_type", "subscriber_relationship", "payer_type", "insurance_plan"]
    assert keys[len(keys) - len(PAYER_DETAIL_LISTS) - 1] == "service_type"
    assert keys[-1] == "eligibility_provider_search"


async def test_payers_are_added_searched_changed_and_deactivated() -> None:
    service, store = _service()
    added = await service.add(
        TENANT, Payer("SHP01", "Sample Health Plan", ("Sample Health",), legacy_id="X1")
    )
    assert (added.source, added.legacy_id, added.active) == ("person", None, True)
    with pytest.raises(ConflictError, match="already in your payers"):
        await service.add(TENANT, Payer("SHP01", "Other Plan"))
    with pytest.raises(ConflictError, match="as SHP01"):
        await service.add(TENANT, Payer("SHP02", "sample health plan."))
    await service.add(TENANT, Payer("DEMO2", "Demo Medicare Advantage", medicare=True))

    page, total = await service.payers(TENANT, query="sample")
    assert ([p.payer_id for p in page], total) == (["SHP01"], 1)
    page, total = await service.payers(TENANT, limit=1, offset=1)
    assert ([p.payer_id for p in page], total) == (["SHP01"], 2)

    changed = await service.change(
        TENANT, "SHP01", Payer("ignored", "Sample Health Plan", website="https://p.example.test")
    )
    assert (changed.payer_id, changed.website) == ("SHP01", "https://p.example.test")
    with pytest.raises(ConflictError):
        await service.change(TENANT, "DEMO2", Payer("DEMO2", "Sample Health Plan"))

    assert (await service.set_active(TENANT, "SHP01", False)).active is False
    assert (await service.payers(TENANT))[1] == 1
    assert (await service.payers(TENANT, include_inactive=True))[1] == 2
    assert (await service.set_active(TENANT, "SHP01", True)).active is True
    with pytest.raises(NotFoundError):
        await service.set_active(TENANT, "NOPE", True)
    # Another organization has none of them.
    assert await service.all(OTHER) == []
    assert await service.payer(OTHER, "SHP01") is None
    assert len(store.lists[TENANT]) == 2


async def test_a_whole_list_keeps_where_each_payer_came_from() -> None:
    service, store = _service()
    store.lists[TENANT] = [Payer("SHP01", "Sample Health Plan", source="legacy", legacy_id="7")]
    saved = await service.replace_all(
        TENANT, [Payer("SHP01", "Sample Health Plan", phone="5550100500"), Payer("NEW", "New")]
    )
    assert [(p.payer_id, p.source, p.legacy_id) for p in saved] == [
        ("SHP01", "legacy", "7"),
        ("NEW", "person", None),
    ]
    assert [p.name for p in await service.all(TENANT)] == ["New", "Sample Health Plan"]
