"""The order grid's extra columns: one row per order asked for, in order, empty when the
host found nothing. Made-up orders."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from uuid import UUID

import pytest

from connect.modules.orders.application.grid import grid_facts
from connect.modules.orders.domain.grid import GridFacts, comment_text, payer_text
from connect.platform.common.errors import ValidationError

TENANT = UUID(int=1)
ONE, TWO = UUID(int=11), UUID(int=12)


class Found:
    def __init__(self, facts: Mapping[UUID, GridFacts]) -> None:
        self._facts = facts
        self.asked: list[UUID] = []

    async def facts(self, tenant_id: UUID, order_ids: Sequence[UUID]) -> Mapping[UUID, GridFacts]:
        self.asked = list(order_ids)
        return self._facts


async def test_each_order_once_in_the_order_asked() -> None:
    source = Found({TWO: GridFacts(TWO, primary_insurance="Example Health")})
    rows = await grid_facts(source, TENANT, [TWO, ONE, TWO])
    assert [r.order_id for r in rows] == [TWO, ONE]
    assert rows[0].primary_insurance == "Example Health"
    assert rows[1] == GridFacts(ONE)
    assert source.asked == [TWO, ONE]


async def test_no_source_and_too_many() -> None:
    assert await grid_facts(None, TENANT, [ONE]) == [GridFacts(ONE)]
    assert await grid_facts(None, TENANT, []) == []
    with pytest.raises(ValidationError):
        await grid_facts(None, TENANT, [UUID(int=n) for n in range(201)])


def test_payer_and_comment_text() -> None:
    assert payer_text("Example Health", "Gold") == "Example Health (Gold)"
    assert payer_text("Example Health", "example health") == "Example Health"
    assert payer_text("", "Gold") == "Gold"
    assert comment_text("  call   back  ") == "call back"
    assert len(comment_text("x" * 500)) == 300
