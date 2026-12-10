"""The order's safety checklist: what the person who delivers or sets up the equipment
confirms (home safety checked, set up and working, the patient taught). The home safety,
setup and education order checks read it.

Who may do it is decided before the call, by the route's permission. A completed or
cancelled order's checklist is read only: what it was completed with stands.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from uuid import UUID

from connect.modules.orders.application.ports import ChecklistStore, OrderStore
from connect.modules.orders.domain.safety import (
    EDUCATION_TOPICS,
    SafetyChecklist,
    confirm,
)
from connect.platform.common.errors import ConflictError, NotFoundError
from connect.platform.common.time import utcnow


class SafetyChecklistService:
    def __init__(
        self,
        orders: OrderStore,
        store: ChecklistStore,
        *,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._orders = orders
        self._store = store
        self._now = now

    async def _order_status(self, tenant_id: UUID, order_id: UUID) -> str:
        found = await self._orders.get(tenant_id, order_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that order is not in your records")
        return found.status

    async def checklist(self, tenant_id: UUID, order_id: UUID) -> SafetyChecklist | None:
        await self._order_status(tenant_id, order_id)
        return await self._store.get(tenant_id, order_id)

    async def save(
        self,
        tenant_id: UUID,
        order_id: UUID,
        by: UUID,
        *,
        home_safety_checked: bool,
        setup_completed: bool,
        education_given: bool,
        education_topics: Sequence[str],
        note: str = "",
    ) -> SafetyChecklist:
        """Confirm (or take back) the parts of the checklist. Each part that changes is
        stamped with who and when."""
        status = await self._order_status(tenant_id, order_id)
        if status in ("done", "cancelled"):
            raise ConflictError("the order is closed: its safety checklist is read only")
        saved = confirm(
            await self._store.get(tenant_id, order_id),
            tenant_id=tenant_id,
            order_id=order_id,
            by=by,
            at=self._now(),
            home_safety_checked=home_safety_checked,
            setup_completed=setup_completed,
            education_given=education_given,
            education_topics=education_topics,
            note=note,
        )
        await self._store.save(saved)
        return saved

    @staticmethod
    def topics() -> dict[str, str]:
        """The starter education topics (a draft, "needs your review")."""
        return dict(EDUCATION_TOPICS)
