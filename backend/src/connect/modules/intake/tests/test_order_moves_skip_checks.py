"""Intake moves an order through `orders` without running the order's own status checks."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import pytest

from connect.modules.intake.infrastructure import repository
from connect.modules.intake.infrastructure.repository import SqlStore


class _Orders:
    def __init__(self, status: str) -> None:
        self.status = status
        self.moves: list[dict[str, Any]] = []

    async def get(self, tenant_id: Any, order_id: Any) -> Any:
        return SimpleNamespace(status=self.status)

    async def update(self, order: Any) -> None:
        return None

    async def move(self, *args: Any, **kwargs: Any) -> None:
        self.moves.append(kwargs)


def _store(orders: _Orders, monkeypatch: pytest.MonkeyPatch) -> SqlStore:
    store = object.__new__(SqlStore)
    store._orders = cast(Any, orders)  # pyright: ignore[reportPrivateUsage]

    async def no_facts(order: Any) -> None:
        return None

    monkeypatch.setattr(store, "_save_facts", no_facts)
    monkeypatch.setattr(repository, "shared_order", lambda order, before: before)
    return store


async def test_a_state_change_is_moved_without_running_the_checks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    orders = _Orders("open")
    store = _store(orders, monkeypatch)
    order = cast(Any, SimpleNamespace(tenant_id=uuid4(), id=uuid4(), state="done"))
    await store.save_order(order)
    assert len(orders.moves) == 1
    assert orders.moves[0]["run_checks"] is False


async def test_an_unchanged_state_makes_no_move(monkeypatch: pytest.MonkeyPatch) -> None:
    orders = _Orders("on_hold")
    store = _store(orders, monkeypatch)
    order = cast(Any, SimpleNamespace(tenant_id=uuid4(), id=uuid4(), state="open"))
    await store.save_order(order)
    assert orders.moves == []
