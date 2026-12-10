"""The lists of values: the rules for a client's own values, the registry, and the service
over a store in memory. All lists and values are invented."""

from __future__ import annotations

from uuid import UUID

import pytest

from connect.modules.reference.application.lists import ListRegistry, ReferenceLists
from connect.modules.reference.domain.lists import (
    MAX_OPTIONS,
    ListDef,
    Option,
    allows,
    clean_options,
    label_of,
    merged,
    options_from,
)
from connect.modules.reference.tests.fakes import MemoryListStore
from connect.platform.common.errors import NotFoundError, PermissionDeniedError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")

COLOUR = ListDef("sample", "colour", "Colour", "Things", options_from("R=Red; G=Green; Blue"))
SIZE = ListDef("sample", "size", "Size", "Things", ())
FIXED = ListDef("sample", "fixed", "Fixed", "Things", options_from("A=Alpha"), editable=False)
# Another module may have a list with the same key.
OTHER_COLOUR = ListDef("other", "colour", "Colour", "Other", options_from("K=Black"))


def _service() -> tuple[ReferenceLists, MemoryListStore]:
    store = MemoryListStore()
    return ReferenceLists(store, ListRegistry((COLOUR, SIZE, FIXED, OTHER_COLOUR))), store


def test_options_are_read_from_text_and_a_bare_word_is_code_and_name() -> None:
    assert options_from(" R=Red ;; Blue ") == (Option("R", "Red"), Option("Blue", "Blue"))


def test_a_saved_list_is_trimmed_and_holds_each_code_once() -> None:
    assert clean_options([Option(" R ", " Rose ", active=False)]) == (
        Option("R", "Rose", active=False),
    )
    with pytest.raises(ValidationError, match="listed twice"):
        clean_options([Option("R", "Red"), Option("r", "Rose")])
    with pytest.raises(ValidationError, match="needs a code and a name"):
        clean_options([Option("R", " ")])
    with pytest.raises(ValidationError, match="too long"):
        clean_options([Option("R" * 41, "Red")])
    with pytest.raises(ValidationError, match="at most"):
        clean_options([Option(str(n), "x") for n in range(MAX_OPTIONS + 1)])


def test_values_in_use_are_checked_against_the_list() -> None:
    lists = merged((COLOUR, SIZE), {"colour": (Option("R", "Red"), Option("G", "Green", False))})
    assert allows(lists, "colour", "R") and not allows(lists, "colour", "G")
    assert allows(lists, "colour", "") and allows(lists, "size", "anything")
    assert not allows(lists, "no_such_list", "R")
    assert label_of(lists, "colour", "R") == "Red" and label_of(lists, "colour", "X") == "X"


def test_a_list_is_registered_once_and_needs_an_owner() -> None:
    registry = ListRegistry((COLOUR,))
    with pytest.raises(ValueError, match="added twice"):
        registry.add((COLOUR,))
    with pytest.raises(ValueError, match="owner"):
        registry.add((ListDef("", "x", "X", "Things", ()),))
    registry.add((OTHER_COLOUR,))
    assert registry.all() == (COLOUR, OTHER_COLOUR) and registry.all("other") == (OTHER_COLOUR,)


async def test_a_client_changes_a_list_and_goes_back() -> None:
    lists, store = _service()
    saved = await lists.save(TENANT, "sample", "colour", [Option(" R ", "Rose")])
    assert saved.changed and saved.definition.options == (Option("R", "Rose"),)
    # Another organization and another owner's list of the same key are untouched.
    assert not (await lists.one(OTHER, "sample", "colour")).changed
    assert (await lists.one(TENANT, "other", "colour")).definition.options == (
        Option("K", "Black"),
    )
    assert [item.changed for item in await lists.lists(TENANT, "sample")] == [True, False, False]
    assert len(await lists.lists(TENANT)) == 4
    back = await lists.reset(TENANT, "sample", "colour")
    assert not back.changed and back.definition == COLOUR
    assert store.rows == {}


async def test_unknown_or_fixed_lists_and_bad_values_are_refused() -> None:
    lists, store = _service()
    with pytest.raises(NotFoundError):
        await lists.one(TENANT, "sample", "no_such_list")
    with pytest.raises(NotFoundError):
        await lists.save(TENANT, "nobody", "colour", [])
    with pytest.raises(PermissionDeniedError):
        await lists.save(TENANT, "sample", "fixed", [Option("B", "Beta")])
    with pytest.raises(PermissionDeniedError):
        await lists.reset(TENANT, "sample", "fixed")
    with pytest.raises(ValidationError):
        await lists.save(TENANT, "sample", "colour", [Option("R", "Red"), Option("R", "Rose")])
    assert store.rows == {}


async def test_a_module_sees_only_its_own_lists_by_key() -> None:
    lists, store = _service()
    own = lists.for_owner("sample")
    await own.save(TENANT, "size", [Option("S", "Small")])
    # Values kept for a list the module no longer offers are left out.
    store.rows[(TENANT, "sample", "retired")] = (Option("X", "Gone"),)
    store.rows[(TENANT, "other", "colour")] = (Option("W", "White"),)
    assert await own.overrides(TENANT) == {"size": (Option("S", "Small"),)}
    await own.reset(TENANT, "size")
    assert await own.overrides(TENANT) == {}


async def test_a_module_that_shows_another_modules_lists_reaches_each_through_its_owner() -> None:
    lists, store = _service()
    extra = ListDef("other", "shape", "Shape", "Other", options_from("S=Square"))
    lists = ReferenceLists(store, ListRegistry((COLOUR, SIZE, FIXED, extra)))
    both = lists.for_owner("sample", "other")
    await both.save(TENANT, "shape", [Option("C", "Circle")])
    await both.save(TENANT, "colour", [Option("R", "Red")])
    assert set(store.rows) == {(TENANT, "other", "shape"), (TENANT, "sample", "colour")}
    assert await both.overrides(TENANT) == {
        "shape": (Option("C", "Circle"),),
        "colour": (Option("R", "Red"),),
    }
    assert [item.key for item in await both.current(TENANT)] == ["colour", "size", "fixed", "shape"]
    await both.reset(TENANT, "shape")
    assert set(store.rows) == {(TENANT, "sample", "colour")}
    with pytest.raises(NotFoundError):
        await both.save(TENANT, "nothing", [Option("A", "A")])


async def test_a_view_shows_several_owners_lists_in_its_order_with_the_clients_values() -> None:
    registry = ListRegistry((COLOUR, SIZE, OTHER_COLOUR))
    registry.add_view("screen", [("other", "colour"), ("sample", "colour")])
    with pytest.raises(ValueError, match="twice"):
        registry.add_view("screen", [])
    with pytest.raises(ValueError, match="twice"):
        registry.add_view("again", [("sample", "size"), ("sample", "size")])
    with pytest.raises(ValueError, match="not added"):
        registry.add_view("missing", [("sample", "nothing")])
    store = MemoryListStore()
    lists = ReferenceLists(store, registry)
    await lists.save(TENANT, "sample", "colour", options_from("R=Rouge"))
    shown = await lists.view(TENANT, "screen")
    assert [(item.definition.owner, item.changed) for item in shown] == [
        ("other", False),
        ("sample", True),
    ]
    assert [o.label for o in shown[1].definition.options] == ["Rouge"]
    theirs = await lists.view(OTHER, "screen")
    assert not any(item.changed for item in theirs)
    with pytest.raises(NotFoundError):
        await lists.view(TENANT, "nothing")
