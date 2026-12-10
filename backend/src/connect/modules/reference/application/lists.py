"""The lists of values: which exist, and a client's own values for them.

Modules add their lists to a `ListRegistry` when the process starts; the host does it for
them, so this module imports none of them. `ReferenceLists` reads and changes one client's
values. A module reaches its own lists through `OwnerLists`, which its host wires to the
port the module declares.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from uuid import UUID

from connect.modules.reference.application.ports import ListStore
from connect.modules.reference.domain.lists import ListDef, Option, clean_options
from connect.platform.common.errors import NotFoundError, PermissionDeniedError


class ListRegistry:
    """Every list a module offers, in the order the modules added them."""

    def __init__(self, definitions: Iterable[ListDef] = ()) -> None:
        self._lists: dict[tuple[str, str], ListDef] = {}
        self._views: dict[str, tuple[tuple[str, str], ...]] = {}
        self.add(definitions)

    def add_view(self, name: str, lists: Iterable[tuple[str, str]]) -> None:
        """Name an ordered set of lists of several owners, as one screen shows them (a
        module's settings that show other modules' lists beside its own). Each list must
        be in the registry, and once."""
        found = tuple(lists)
        if not name or name in self._views:
            raise ValueError(f"the view {name!r} is empty or added twice")
        if len(set(found)) != len(found):
            raise ValueError(f"the view {name!r} names a list twice")
        for owner, key in found:
            if (owner, key) not in self._lists:
                raise ValueError(f"the view {name!r} names {owner}/{key}, which is not added")
        self._views[name] = found

    def view(self, name: str) -> tuple[ListDef, ...] | None:
        found = self._views.get(name)
        return None if found is None else tuple(self._lists[ref] for ref in found)

    def add(self, definitions: Iterable[ListDef]) -> None:
        for item in definitions:
            if not item.owner or not item.key:
                raise ValueError("a list needs an owner and a key")
            if (item.owner, item.key) in self._lists:
                raise ValueError(f"the list {item.owner}/{item.key} is added twice")
            self._lists[(item.owner, item.key)] = item

    def get(self, owner: str, key: str) -> ListDef | None:
        return self._lists.get((owner, key))

    def all(self, owner: str | None = None) -> tuple[ListDef, ...]:
        return tuple(item for item in self._lists.values() if owner in (None, item.owner))


@dataclass(frozen=True, slots=True)
class CurrentList:
    """A list with the values the client sees, and whether the client changed them."""

    definition: ListDef
    changed: bool


class ReferenceLists:
    def __init__(self, store: ListStore, registry: ListRegistry) -> None:
        self._store = store
        self._registry = registry

    async def lists(self, tenant_id: UUID, owner: str | None = None) -> tuple[CurrentList, ...]:
        """Every list, or one owner's, with this client's values."""
        saved = await self._store.saved(tenant_id, owner)
        return tuple(_current(item, saved) for item in self._registry.all(owner))

    async def view(self, tenant_id: UUID, name: str) -> tuple[CurrentList, ...]:
        """The lists of a named view, in its order, with this client's values."""
        definitions = self._registry.view(name)
        if definitions is None:
            raise NotFoundError("there is no such view of the lists")
        saved = await self._store.saved(tenant_id)
        return tuple(_current(item, saved) for item in definitions)

    async def one(self, tenant_id: UUID, owner: str, key: str) -> CurrentList:
        item = self._definition(owner, key)
        return _current(item, await self._store.saved(tenant_id, owner))

    async def save(
        self, tenant_id: UUID, owner: str, key: str, options: Sequence[Option]
    ) -> CurrentList:
        """Replace a list's values with the client's own."""
        item = self._editable(owner, key)
        await self._store.save(tenant_id, owner, key, clean_options(options))
        return await self.one(tenant_id, owner, item.key)

    async def reset(self, tenant_id: UUID, owner: str, key: str) -> CurrentList:
        """Go back to the values the list starts with."""
        item = self._editable(owner, key)
        await self._store.reset(tenant_id, owner, key)
        return await self.one(tenant_id, owner, item.key)

    def for_owner(self, *owners: str) -> OwnerLists:
        """One module's lists by key. A module that also shows lists another module owns
        names both; their keys must not repeat."""
        return OwnerLists(self, owners)

    def offers(self, owner: str, key: str) -> bool:
        return self._registry.get(owner, key) is not None

    async def overrides(self, tenant_id: UUID, owner: str) -> dict[str, tuple[Option, ...]]:
        """One owner's lists this client changed, by key. Values saved for a list the
        owner no longer offers are left out."""
        saved = await self._store.saved(tenant_id, owner)
        return {
            key: options
            for (found, key), options in saved.items()
            if found == owner and self._registry.get(owner, key) is not None
        }

    def _definition(self, owner: str, key: str) -> ListDef:
        item = self._registry.get(owner, key)
        if item is None:
            raise NotFoundError("there is no such list")
        return item

    def _editable(self, owner: str, key: str) -> ListDef:
        item = self._definition(owner, key)
        if not item.editable:
            raise PermissionDeniedError("this list cannot be changed")
        return item


class OwnerLists:
    """One module's lists, by key: what the module's own port is wired to. With several
    owners, a key belongs to the first owner that offers it."""

    def __init__(self, lists: ReferenceLists, owners: str | Sequence[str]) -> None:
        self._lists = lists
        self._owners: tuple[str, ...] = (owners,) if isinstance(owners, str) else tuple(owners)
        if not self._owners:
            raise ValueError("name at least one owner")

    async def overrides(self, tenant_id: UUID) -> dict[str, tuple[Option, ...]]:
        found: dict[str, tuple[Option, ...]] = {}
        for owner in reversed(self._owners):
            found.update(await self._lists.overrides(tenant_id, owner))
        return found

    async def current(self, tenant_id: UUID) -> tuple[ListDef, ...]:
        """Every list of these owners, with this client's values."""
        found: list[ListDef] = []
        for owner in self._owners:
            found.extend(item.definition for item in await self._lists.lists(tenant_id, owner))
        return tuple(found)

    async def save(self, tenant_id: UUID, key: str, options: Sequence[Option]) -> None:
        await self._lists.save(tenant_id, self._owner_of(key), key, options)

    async def reset(self, tenant_id: UUID, key: str) -> None:
        await self._lists.reset(tenant_id, self._owner_of(key), key)

    def _owner_of(self, key: str) -> str:
        # A key no owner offers goes to the first, which refuses it as not found.
        return next((o for o in self._owners if self._lists.offers(o, key)), self._owners[0])


def _current(item: ListDef, saved: dict[tuple[str, str], tuple[Option, ...]]) -> CurrentList:
    own = saved.get((item.owner, item.key))
    if own is None:
        return CurrentList(item, changed=False)
    return CurrentList(replace(item, options=own), changed=True)
