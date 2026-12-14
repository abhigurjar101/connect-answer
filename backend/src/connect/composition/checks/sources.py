"""Wave 2 checks (master prompt v4, workstream 15): the wiring from orders', rules' and
billing's new ports to the modules around them.

- `OrderRecalls`: the units held for or delivered on an order (inventory) against the
  device recalls in the knowledge library's published FDA list (the platform database).
- `OrderSafetyChecklists`: orders' own safety checklist store.
- `OrderSetup`: "setup missing" from Healthcare Core readiness (`tenants`), for medical
  organizations only, at the level the Check Studio keeps (`rules`).
- `OrderCustomChecks`: the organization's approved custom checks (`rules`) as order check
  results, on the move each names.
- `revenue_review`: billing's revenue review, with delivered items from `orders`, resupply
  enrolments from `resupply` and the review levels from `rules`.

Whether an organization is medical is its organization type, kept on the control plane; it
is read once and kept for a few minutes. When it cannot be read the organization is taken
as outside healthcare: "setup missing" is then not shown, never shown by mistake.
"""

from __future__ import annotations

import time
from datetime import date, datetime
from datetime import time as day_time
from uuid import UUID

import structlog
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.billing.application.revenue import RevenueReview
from connect.modules.billing.domain.revenue import DeliveredItem, ResupplyDue
from connect.modules.billing.infrastructure.depth_repository import SqlContractStore
from connect.modules.billing.infrastructure.pricing_repository import SqlPricingStore
from connect.modules.billing.infrastructure.revenue_repository import SqlRevenueFacts
from connect.modules.inventory.infrastructure.models import (
    AllocationRow,
    ItemRow,
    LotRow,
    SerialRow,
)
from connect.modules.orders.domain.checks import Result, Severity
from connect.modules.orders.domain.orders import Order, OrderStatus
from connect.modules.orders.domain.safety import (
    RecallNotice,
    UnitOnOrder,
    describe_hits,
    match_recalls,
)
from connect.modules.orders.infrastructure.delivery import DeliveryRow
from connect.modules.orders.infrastructure.models import OrderItemRow
from connect.modules.resupply.infrastructure.models import CycleRow, EnrolmentRow
from connect.modules.rules.domain.studio import SETUP_CHECK, level_of
from connect.modules.rules.infrastructure.checks_repository import SqlStudioStore
from connect.modules.tenants.domain.onboarding import Feature
from connect.platform.common.time import utcnow
from connect.platform.config.settings import load_settings
from connect.platform.persistence.databases import get_databases
from connect.platform.tenancy.context import apply_session_context

log = structlog.get_logger(__name__)

RECALL_SOURCE = "fda_recalls"
_MEDICAL_SECONDS = 300.0
_medical: dict[UUID, tuple[float, bool]] = {}


async def tenant_is_medical(tenant_id: UUID) -> bool:
    """Whether the organization works in healthcare (every type but a plain business).
    False when the control plane cannot be read."""
    now = time.monotonic()
    kept = _medical.get(tenant_id)
    if kept is not None and now - kept[0] < _MEDICAL_SECONDS:
        return kept[1]
    found = False
    try:
        session = get_databases(load_settings()).control_plane()
        try:
            await apply_session_context(
                session, principal_kind="staff", tenant_id=None, tenant_ids=frozenset()
            )
            kind = (
                await session.execute(
                    text("SELECT organization_type FROM tenants WHERE id = :id"),
                    {"id": tenant_id},
                )
            ).scalar_one_or_none()
            found = kind is not None and str(kind) != "business"
        finally:
            await session.rollback()
            await session.close()
    except Exception:  # The control plane cannot say: not shown, never shown by mistake.
        log.warning("checks.medical_unknown", tenant_id=str(tenant_id))
        found = False
    _medical[tenant_id] = (now, found)
    return found


def forget_medical() -> None:
    """For tests: read the organization type again."""
    _medical.clear()


# ---- recalls --------------------------------------------------------------------------------


async def _units(session: AsyncSession, order: Order) -> list[UnitOnOrder]:
    rows = await session.execute(
        select(AllocationRow, ItemRow, SerialRow.serial, LotRow.number)
        .join(ItemRow, ItemRow.id == AllocationRow.item_id)
        .outerjoin(SerialRow, SerialRow.id == AllocationRow.serial_id)
        .outerjoin(LotRow, LotRow.id == AllocationRow.lot_id)
        .where(
            AllocationRow.tenant_id == order.tenant_id,
            AllocationRow.order_id == order.id,
            AllocationRow.status != "released",
        )
    )
    codes = {item.id: item.code for item in order.items}
    return [
        UnitOnOrder(
            item_code=codes.get(allocation.order_item_id, item.billing_code or item.code),
            item_name=item.name,
            manufacturer=item.manufacturer,
            serial=serial or "",
            lot=lot or "",
        )
        for allocation, item, serial, lot in rows.tuples()
    ]


class OrderRecalls:
    """orders' `Recalls`: inventory's units on the order against FDA's recalls."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def recalled(self, order: Order) -> tuple[str, ...] | None:
        units = await _units(self._session, order)
        if not units:
            return ()
        makers = sorted({w for u in units for w in u.manufacturer.split() if len(w) >= 3})
        if not makers:
            return ()
        try:
            notices = await _notices(makers)
        except Exception:  # The library cannot be read: not checked, never passed.
            log.warning("checks.recalls_unreadable", order_id=str(order.id))
            return None
        if notices is None:
            return None
        return describe_hits(match_recalls(units, notices, utcnow().date()))


async def _notices(makers: list[str]) -> list[RecallNotice] | None:
    """The recalls in the published FDA list whose firm names one of the makers. None when
    no list is published yet."""
    from connect.modules.knowledge.infrastructure.library_repository import SqlLibraryStore

    async with get_databases(load_settings()).platform() as platform:
        store = SqlLibraryStore(platform)
        release = await store.published(RECALL_SOURCE)
        if release is None:
            return None
        items = await store.items_with_body_words(release.id, "firm", makers[:20], limit=500)
    found: list[RecallNotice] = []
    for item in items:
        body = dict(item.body)
        found.append(
            RecallNotice(
                key=item.key,
                title=item.title,
                firm=str(body.get("firm") or ""),
                product_description=str(body.get("product_description") or ""),
                code_info=str(body.get("code_info") or ""),
                status=str(body.get("status") or ""),
                ended_on=item.effective_to,
            )
        )
    return found


# ---- setup missing --------------------------------------------------------------------------


class OrderSetup:
    """orders' `SetupFacts`: Healthcare Core readiness for the order's features."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def medical(self, tenant_id: UUID) -> bool:
        return await tenant_is_medical(tenant_id)

    async def default(self, tenant_id: UUID) -> Severity | None:
        if not await self.medical(tenant_id):
            return None
        level = level_of(SETUP_CHECK, await SqlStudioStore(self._session).levels(tenant_id))
        if level == "information":
            return "information"
        if level == "warning":
            return "warning"
        if level == "error":
            return "error"
        return None

    async def missing(self, order: Order) -> tuple[str, ...]:
        from connect.composition.tenants.healthcare_setup import SetupReadiness

        if not await self.medical(order.tenant_id):
            return ()
        readiness = SetupReadiness(self._session)
        features: list[Feature] = (
            ["orders"] if order.self_pay else ["orders", "eligibility", "billing"]
        )
        found: list[str] = []
        for feature in features:
            answer = await readiness.readiness(order.tenant_id, feature, medical=True)
            found.extend(f"{item.title} ({item.link})" for item in answer.missing)
        return tuple(dict.fromkeys(found))


# ---- custom checks --------------------------------------------------------------------------


class OrderCustomChecks:
    """orders' `CustomChecks`: the approved custom checks (kept by `rules`) as results."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def results(self, order: Order, status: OrderStatus | None) -> tuple[Result, ...]:
        from connect.composition.checks.wiring import studio_service

        found = await studio_service(self._session).custom_for_move(
            order.tenant_id, order.id, status
        )
        return tuple(
            Result(
                key=f"custom.{r.key}",
                label=r.label,
                severity="error" if r.severity == "error" else "warning",
                state="passed" if r.outcome == "pass" else "failed",
                detail=("needs review: " + r.detail) if r.outcome == "needs_review" else r.detail,
            )
            for r in found
        )


# ---- the revenue review ---------------------------------------------------------------------


class DeliveredOrderItems:
    """billing's `DeliveredItems`: the items of orders delivered since a day (orders)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def delivered(self, tenant_id: UUID, since: date) -> list[DeliveredItem]:
        start = datetime.combine(since, day_time.min).replace(tzinfo=utcnow().tzinfo)
        rows = await self._session.execute(
            select(OrderItemRow, DeliveryRow.delivered_at)
            .join(
                DeliveryRow,
                (DeliveryRow.order_id == OrderItemRow.order_id)
                & (DeliveryRow.tenant_id == OrderItemRow.tenant_id),
            )
            .where(
                OrderItemRow.tenant_id == tenant_id,
                DeliveryRow.status == "delivered",
                DeliveryRow.delivered_at >= start,
            )
            .limit(5000)
        )
        return [
            DeliveredItem(
                order_id=item.order_id,
                order_item_id=item.id,
                code=item.code,
                delivered_on=at.date() if at is not None else since,
            )
            for item, at in rows.tuples()
        ]


class ResupplyDueEnrolments:
    """billing's `ResupplyFacts`: active enrolments due before a day, and whether a cycle
    of that due date has an order (resupply)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def due(self, tenant_id: UUID, before: date) -> list[ResupplyDue]:
        enrolments = await self._session.scalars(
            select(EnrolmentRow).where(
                EnrolmentRow.tenant_id == tenant_id,
                EnrolmentRow.status == "active",
                EnrolmentRow.next_due_on.is_not(None),
                EnrolmentRow.next_due_on < before,
            )
        )
        found: list[ResupplyDue] = []
        for enrolment in enrolments:
            due_on = enrolment.next_due_on
            if due_on is None:
                continue
            ordered = await self._session.scalar(
                select(CycleRow.id)
                .where(
                    CycleRow.tenant_id == tenant_id,
                    CycleRow.enrolment_id == enrolment.id,
                    CycleRow.due_on >= due_on,
                    CycleRow.order_id.is_not(None),
                )
                .limit(1)
            )
            found.append(ResupplyDue(enrolment.id, due_on, ordered is not None))
        return found


class RulesReviewLevels:
    """billing's `ReviewLevels`: what the Check Studio set (rules)."""

    def __init__(self, session: AsyncSession) -> None:
        self._store = SqlStudioStore(session)

    async def levels(self, tenant_id: UUID) -> dict[str, str]:
        return await self._store.levels(tenant_id)


def revenue_review(session: AsyncSession) -> RevenueReview:
    return RevenueReview(
        SqlRevenueFacts(session),
        SqlContractStore(session),
        SqlPricingStore(session),
        delivered=DeliveredOrderItems(session),
        resupply=ResupplyDueEnrolments(session),
        levels=RulesReviewLevels(session),
    )
