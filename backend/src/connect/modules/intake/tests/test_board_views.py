"""Saved views of the order board, on the server (owner decision of 1 December 2026): names,
filters, the limit, sharing, and only the owner changing a view. All data is invented."""

from __future__ import annotations

import builtins
from uuid import UUID

import pytest

from connect.modules.intake.application.board_views import BoardViews, ViewDraft
from connect.modules.intake.domain.board_views import (
    MAX_VIEWS,
    BoardView,
    clean_filters,
    clean_name,
)
from connect.modules.intake.tests.fakes import NOW, TENANT, USER
from connect.platform.common.errors import NotFoundError, PermissionDeniedError, ValidationError

OTHER = UUID("55555555-5555-4555-8555-555555555555")


class MemoryViews:
    def __init__(self) -> None:
        self.kept: dict[UUID, BoardView] = {}

    async def visible(self, tenant_id: UUID, user_id: UUID) -> builtins.list[BoardView]:
        return [
            v
            for v in self.kept.values()
            if v.tenant_id == tenant_id and (v.owner_id == user_id or v.shared)
        ]

    async def get(self, tenant_id: UUID, view_id: UUID) -> BoardView | None:
        found = self.kept.get(view_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def add(self, view: BoardView) -> None:
        self.kept[view.id] = view

    async def save(self, view: BoardView) -> None:
        self.kept[view.id] = view

    async def delete(self, tenant_id: UUID, view_id: UUID) -> None:
        self.kept.pop(view_id, None)


def _views() -> tuple[BoardViews, MemoryViews]:
    store = MemoryViews()
    return BoardViews(store, now=lambda: NOW), store


def test_names_are_trimmed_and_limited() -> None:
    assert clean_name("  My   new  orders ") == "My new orders"
    with pytest.raises(ValidationError):
        clean_name("   ")
    with pytest.raises(ValidationError):
        clean_name("x" * 61)


def test_filters_keep_known_keys_and_never_the_search() -> None:
    cleaned = clean_filters(
        {
            "patient": "new",
            "status": ["qualification", "docs_missing", "qualification"],
            "tag": "urgent",
            "q": "Testa Sampleton",
            "assignee": "",
        }
    )
    assert cleaned == {
        "patient": "new",
        "status": ("qualification", "docs_missing"),
        "tag": ("urgent",),
    }
    with pytest.raises(ValidationError):
        clean_filters({"nope": "x"})
    with pytest.raises(ValidationError):
        clean_filters({"status": [str(n) for n in range(51)]})
    with pytest.raises(ValidationError):
        clean_filters({"patient": ["new"]})


async def test_mine_and_the_teams_shared_views_are_listed() -> None:
    views, _store = _views()
    await views.create(TENANT, OTHER, ViewDraft("Their private", {"patient": "new"}))
    await views.create(TENANT, OTHER, ViewDraft("Team qualification", {}, shared=True))
    await views.create(TENANT, USER, ViewDraft("zz mine", {"assignee": "me"}))
    await views.create(TENANT, USER, ViewDraft("Aa mine", {}))
    listed = await views.list(TENANT, USER)
    assert [(v.name, v.mine(USER)) for v in listed] == [
        ("Aa mine", True),
        ("zz mine", True),
        ("Team qualification", False),
    ]


async def test_a_shared_view_is_read_only_for_others() -> None:
    views, store = _views()
    shared = await views.create(TENANT, OTHER, ViewDraft("Team", {}, shared=True))
    private = await views.create(TENANT, OTHER, ViewDraft("Private", {}))
    with pytest.raises(PermissionDeniedError):
        await views.update(TENANT, USER, shared.id, name="Taken over")
    with pytest.raises(PermissionDeniedError):
        await views.delete(TENANT, USER, shared.id)
    # Someone else's private view does not exist for me.
    with pytest.raises(NotFoundError):
        await views.delete(TENANT, USER, private.id)
    assert set(store.kept) == {shared.id, private.id}


async def test_the_owner_renames_shares_and_deletes() -> None:
    views, store = _views()
    view = await views.create(TENANT, USER, ViewDraft("Mine", {"patient": "new"}))
    await views.create(TENANT, USER, ViewDraft("Other", {}))
    with pytest.raises(ValidationError):
        await views.update(TENANT, USER, view.id, name="other")
    changed = await views.update(
        TENANT, USER, view.id, name="Renamed", shared=True, filters={"status": ["closed"]}
    )
    assert (changed.name, changed.shared, dict(changed.filters)) == (
        "Renamed",
        True,
        {"status": ("closed",)},
    )
    assert store.kept[view.id] == changed
    await views.delete(TENANT, USER, view.id)
    assert view.id not in store.kept


async def test_names_are_unique_and_a_person_keeps_at_most_thirty() -> None:
    views, _store = _views()
    await views.create(TENANT, USER, ViewDraft("One", {}))
    with pytest.raises(ValidationError):
        await views.create(TENANT, USER, ViewDraft("ONE", {}))
    # Someone else may use the same name.
    await views.create(TENANT, OTHER, ViewDraft("One", {}, shared=True))
    for n in range(MAX_VIEWS - 1):
        await views.create(TENANT, USER, ViewDraft(f"View {n}", {}))
    with pytest.raises(ValidationError):
        await views.create(TENANT, USER, ViewDraft("One too many", {}))


async def test_browser_views_are_brought_in_once_skipping_what_does_not_fit() -> None:
    views, _store = _views()
    await views.create(TENANT, USER, ViewDraft("Kept", {}))
    found = await views.bring_in(
        TENANT,
        USER,
        [
            ViewDraft("Kept", {"patient": "new"}),
            ViewDraft("New ones", {"patient": "new", "q": "Testa"}),
            ViewDraft("   ", {}),
            ViewDraft("Bad", {"nope": "x"}),
        ],
    )
    assert [(v.name, dict(v.filters), v.shared) for v in found] == [
        ("Kept", {}, False),
        ("New ones", {"patient": "new"}, False),
    ]
    many = [ViewDraft(f"View {n}", {}) for n in range(40)]
    assert len(await views.bring_in(TENANT, USER, many)) == MAX_VIEWS
