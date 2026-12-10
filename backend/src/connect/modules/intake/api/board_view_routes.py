"""Saved views of the order board over HTTP: `/tenants/{id}/intake/board/views`.

A person lists their own views and the ones the team shared, saves a view, renames it,
changes its filters, shares it or stops, and deletes it. Only the owner changes or deletes
a view; a shared view is read-only for others. Views once kept in a browser are brought in
once with `POST /board/views/import`.

Every route needs Intake's orders read permission, as the board does: a view is the
person's own way of looking at the board, not a change to any order. No patient data: the
search text is never kept in a view.
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from connect.modules.intake.api.dependencies import ClientIntake, get_client_intake
from connect.modules.intake.api.permissions import SEE_ORDERS
from connect.modules.intake.application.board_views import BoardViews, ViewDraft
from connect.modules.intake.domain.board_views import MAX_NAME, MAX_VIEWS, BoardView
from connect.platform.common.errors import ServiceUnavailableError

router = APIRouter(prefix="/tenants/{tenant_id}/intake", tags=["intake-board-views"])

Viewer = Annotated[ClientIntake, Depends(get_client_intake)]

FilterValue = str | list[str]


def _views(client: ClientIntake) -> BoardViews:
    if client.views is None:
        raise ServiceUnavailableError("saved views are not set up here")
    return client.views


class BoardViewModel(BaseModel):
    id: UUID
    name: str
    filters: dict[str, FilterValue]
    """The board's filters, in the keys of the board's query (`status`, `tag`, `payer`,
    `order_type` are lists). Never the search text."""
    shared: bool
    """The whole team sees it. Read-only for everyone but its owner."""
    mine: bool
    """You saved it: you may change or delete it."""
    created_at: datetime
    updated_at: datetime

    @classmethod
    def of(cls, view: BoardView, me: UUID) -> BoardViewModel:
        return cls(
            id=view.id,
            name=view.name,
            filters={
                key: list(value) if isinstance(value, tuple) else value
                for key, value in view.filters.items()
            },
            shared=view.shared,
            mine=view.mine(me),
            created_at=view.created_at,
            updated_at=view.updated_at,
        )


class BoardViewsResponse(BaseModel):
    views: list[BoardViewModel]
    """Yours first, then the team's shared views, each by name."""
    max_views: int = MAX_VIEWS
    max_name: int = MAX_NAME


def _listed(found: list[BoardView], me: UUID) -> BoardViewsResponse:
    return BoardViewsResponse(views=[BoardViewModel.of(view, me) for view in found])


@router.get("/board/views", **SEE_ORDERS)
async def list_intake_board_views(client: Viewer) -> BoardViewsResponse:
    """Your saved views of the board and the ones your team shared."""
    me = client.actor.user_id
    return _listed(await _views(client).list(client.tenant_id, me), me)


class BoardViewBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    filters: dict[str, FilterValue] = Field(default_factory=dict[str, FilterValue])
    shared: bool = False


@router.post("/board/views", **SEE_ORDERS)
async def create_intake_board_view(body: BoardViewBody, client: Viewer) -> BoardViewModel:
    """Save the board's filters as a view. At most 30 views a person, names unique."""
    me = client.actor.user_id
    view = await _views(client).create(
        client.tenant_id, me, ViewDraft(body.name, body.filters, body.shared)
    )
    return BoardViewModel.of(view, me)


class BoardViewChange(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    filters: dict[str, FilterValue] | None = None
    shared: bool | None = None


@router.patch("/board/views/{view_id}", **SEE_ORDERS)
async def update_intake_board_view(
    view_id: UUID, body: BoardViewChange, client: Viewer
) -> BoardViewModel:
    """Rename one of your views, change its filters, or share it with the team or stop.
    Only the person who saved it may."""
    me = client.actor.user_id
    view = await _views(client).update(
        client.tenant_id, me, view_id, name=body.name, filters=body.filters, shared=body.shared
    )
    return BoardViewModel.of(view, me)


@router.delete("/board/views/{view_id}", **SEE_ORDERS)
async def delete_intake_board_view(view_id: UUID, client: Viewer) -> BoardViewsResponse:
    """Delete one of your views. Only the person who saved it may. Returns what is left."""
    me = client.actor.user_id
    views = _views(client)
    await views.delete(client.tenant_id, me, view_id)
    return _listed(await views.list(client.tenant_id, me), me)


class ImportViewModel(BaseModel):
    name: str = Field(max_length=200)
    filters: dict[str, FilterValue] = Field(default_factory=dict[str, FilterValue])


class ImportViewsBody(BaseModel):
    views: list[ImportViewModel] = Field(max_length=100)


@router.post("/board/views/import", **SEE_ORDERS)
async def import_intake_board_views(body: ImportViewsBody, client: Viewer) -> BoardViewsResponse:
    """Views kept in this browser before, moved to the server once. A name you already use,
    a view that does not fit, or one past the limit is skipped. None are shared."""
    me = client.actor.user_id
    found = await _views(client).bring_in(
        client.tenant_id, me, [ViewDraft(view.name, view.filters) for view in body.views]
    )
    return _listed(found, me)
