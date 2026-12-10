"""An order's own insurance: which of the contact's policies it bills, and what is frozen
when it is completed.

A new order takes the contact's policies in force on its date (today when it has none) in
benefit order (`started`, told by `OrderService` for each order a person makes). A person
may choose others, or take the contact's again, while the order is open or on hold. When
the order moves to Completed, its policies and its lines with their prices are frozen in a
completion record (`order_moved`, told in the same transaction as every status move);
an order completed with no policy chosen and not self pay takes the contact's first.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID, uuid4

from connect.modules.orders.application.ports import (
    DeliveryAddresses,
    InsuranceStore,
    OrderPolicies,
    OrderStore,
)
from connect.modules.orders.domain.insurance import (
    Completion,
    OrderPolicy,
    PolicyOption,
    choose,
    defaults,
    frozen_lines,
)
from connect.modules.orders.domain.orders import Order, OrderStatus
from connect.platform.common.errors import ConflictError, NotFoundError
from connect.platform.common.time import utcnow


@dataclass(frozen=True, slots=True)
class OrderInsurance:
    order: Order
    policies: tuple[OrderPolicy, ...]
    options: tuple[PolicyOption, ...]
    """The contact's policies in force on the order's date, to choose from."""
    completions: tuple[Completion, ...]
    """Newest first."""


class InsuranceService:
    def __init__(
        self,
        store: InsuranceStore,
        orders: OrderStore,
        policies: OrderPolicies | None,
        *,
        addresses: DeliveryAddresses | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._orders = orders
        # The contact's policies, kept by `coverage`. None: no policy can be chosen.
        self._policies = policies
        # Where the order goes, frozen at completion. None: no address is kept.
        self._addresses = addresses
        self._now = now
        self._new_id = new_id

    def _day(self, order: Order) -> date:
        if order.order_date:
            try:
                return date.fromisoformat(order.order_date)
            except ValueError:
                pass
        return self._now().date()

    async def _options(self, order: Order) -> list[PolicyOption]:
        if self._policies is None:
            return []
        return await self._policies.options(order.tenant_id, order.contact_id, self._day(order))

    async def _order(self, tenant_id: UUID, order_id: UUID, *, lock: bool = False) -> Order:
        found = await (self._orders.lock if lock else self._orders.get)(tenant_id, order_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that order is not in your records")
        return found

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> OrderInsurance:
        order = await self._order(tenant_id, order_id)
        return OrderInsurance(
            order=order,
            policies=tuple(await self._store.of_order(tenant_id, order_id)),
            options=tuple(await self._options(order)),
            completions=tuple(await self._store.completions(tenant_id, order_id)),
        )

    async def started(self, order: Order, *, by: UUID | None) -> None:
        """A person made the order, or it is someone else's now: it bills the contact's
        policies in force, unless it is self pay."""
        found = () if order.self_pay else await self._options(order)
        await self._store.replace(
            order.tenant_id,
            order.id,
            defaults(order.tenant_id, order.id, found, at=self._now(), by=by),
        )

    async def choose(
        self, tenant_id: UUID, by: UUID, order_id: UUID, policy_ids: Sequence[UUID | None]
    ) -> OrderInsurance:
        """A person chooses the policies the order bills, primary first. An empty list
        bills none."""
        order = await self._order(tenant_id, order_id, lock=True)
        self._check_open(order)
        if order.self_pay and any(policy_ids):
            raise ConflictError("a self-pay order bills no policy")
        chosen = choose(
            tenant_id, order_id, policy_ids, await self._options(order), at=self._now(), by=by
        )
        await self._store.replace(tenant_id, order_id, chosen)
        return await self.of_order(tenant_id, order_id)

    async def reset(self, tenant_id: UUID, by: UUID, order_id: UUID) -> OrderInsurance:
        """The order bills the contact's policies in force again, in benefit order."""
        order = await self._order(tenant_id, order_id, lock=True)
        self._check_open(order)
        await self.started(order, by=by)
        return await self.of_order(tenant_id, order_id)

    @staticmethod
    def _check_open(order: Order) -> None:
        if order.closed:
            raise ConflictError(
                "a completed or cancelled order's insurance is changed only after reopening"
            )

    async def order_moved(
        self, order: Order, from_status: OrderStatus, to_status: OrderStatus
    ) -> None:
        """On completion, freeze the policies, the lines with their prices and the delivery
        address."""
        if to_status != "done":
            return
        policies = await self._store.of_order(order.tenant_id, order.id)
        if not policies and not order.self_pay:
            await self.started(order, by=order.updated_by)
            policies = await self._store.of_order(order.tenant_id, order.id)
        address = await self._addresses.delivery_address(order) if self._addresses else ""
        await self._store.add_completion(
            Completion(
                id=self._new_id(),
                tenant_id=order.tenant_id,
                order_id=order.id,
                completed_at=order.status_changed_at or self._now(),
                self_pay=order.self_pay,
                policies=() if order.self_pay else tuple(policies),
                lines=frozen_lines(order.items),
                completed_by=order.updated_by,
                delivery_address=" ".join(address.split())[:300],
            )
        )

    async def latest(self, tenant_id: UUID, order_id: UUID) -> Completion | None:
        """What the order was last completed with: what billing reads."""
        found = await self._store.completions(tenant_id, order_id)
        return found[0] if found else None
