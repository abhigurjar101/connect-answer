"""Saved views of the order board, on the server (owner decision of 1 December 2026).

A person sees their own views and the views others shared with the team. Only the owner
renames, changes, shares or deletes a view. Views once kept in a browser are moved here
once with `bring_in`, which skips names already taken and stops at the limit.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol
from uuid import UUID, uuid4

from connect.modules.intake.domain.board_views import (
    MAX_VIEWS,
    BoardView,
    check_owner,
    check_room,
    check_unique,
    clean_filters,
    clean_name,
)
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.time import utcnow


class BoardViewStore(Protocol):
    async def visible(self, tenant_id: UUID, user_id: UUID) -> builtins.list[BoardView]:
        """The person's own views and every shared view."""
        ...

    async def get(self, tenant_id: UUID, view_id: UUID) -> BoardView | None: ...

    async def add(self, view: BoardView) -> None: ...

    async def save(self, view: BoardView) -> None: ...

    async def delete(self, tenant_id: UUID, view_id: UUID) -> None: ...


@dataclass(frozen=True, slots=True)
class ViewDraft:
    name: str
    filters: Mapping[str, object]
    shared: bool = False


def _order(view: BoardView, me: UUID) -> tuple[int, str]:
    return (0 if view.mine(me) else 1, view.name.casefold())


class BoardViews:
    def __init__(self, store: BoardViewStore, *, now: Callable[[], datetime] = utcnow) -> None:
        self._store = store
        self._now = now

    async def list(self, tenant_id: UUID, user_id: UUID) -> builtins.list[BoardView]:
        """Mine first, then the team's shared views, each by name."""
        found = await self._store.visible(tenant_id, user_id)
        return sorted(found, key=lambda view: _order(view, user_id))

    async def _mine(self, tenant_id: UUID, user_id: UUID) -> builtins.list[BoardView]:
        return [v for v in await self._store.visible(tenant_id, user_id) if v.mine(user_id)]

    async def create(self, tenant_id: UUID, user_id: UUID, draft: ViewDraft) -> BoardView:
        name = clean_name(draft.name)
        filters = clean_filters(draft.filters)
        mine = await self._mine(tenant_id, user_id)
        check_room(len(mine))
        check_unique(name, mine)
        at = self._now()
        view = BoardView(uuid4(), tenant_id, user_id, name, filters, draft.shared, at, at)
        await self._store.add(view)
        return view

    async def _owned(self, tenant_id: UUID, user_id: UUID, view_id: UUID) -> BoardView:
        view = await self._store.get(tenant_id, view_id)
        if view is None or not (view.mine(user_id) or view.shared):
            raise NotFoundError("no such view")
        check_owner(view, user_id)
        return view

    async def update(
        self,
        tenant_id: UUID,
        user_id: UUID,
        view_id: UUID,
        *,
        name: str | None = None,
        filters: Mapping[str, object] | None = None,
        shared: bool | None = None,
    ) -> BoardView:
        """Rename, change the filters of, or share or stop sharing one of my views."""
        view = await self._owned(tenant_id, user_id, view_id)
        changed = view
        if name is not None:
            cleaned = clean_name(name)
            others = [v for v in await self._mine(tenant_id, user_id) if v.id != view.id]
            check_unique(cleaned, others)
            changed = replace(changed, name=cleaned)
        if filters is not None:
            changed = replace(changed, filters=clean_filters(filters))
        if shared is not None:
            changed = replace(changed, shared=shared)
        if changed == view:
            return view
        changed = replace(changed, updated_at=self._now())
        await self._store.save(changed)
        return changed

    async def delete(self, tenant_id: UUID, user_id: UUID, view_id: UUID) -> None:
        await self._owned(tenant_id, user_id, view_id)
        await self._store.delete(tenant_id, view_id)

    async def bring_in(
        self, tenant_id: UUID, user_id: UUID, drafts: Sequence[ViewDraft]
    ) -> builtins.list[BoardView]:
        """Views kept in a browser before, moved to the server once. A name the person
        already uses, a view that does not clean, or one past the limit is skipped; the
        rest are kept, not shared. Returns every view the person sees afterwards."""
        mine = await self._mine(tenant_id, user_id)
        for draft in drafts:
            if len(mine) >= MAX_VIEWS:
                break
            try:
                name = clean_name(draft.name)
                filters = clean_filters(draft.filters)
                check_unique(name, mine)
            except ValidationError:
                continue
            at = self._now()
            view = BoardView(uuid4(), tenant_id, user_id, name, filters, False, at, at)
            await self._store.add(view)
            mine.append(view)
        return await self.list(tenant_id, user_id)
