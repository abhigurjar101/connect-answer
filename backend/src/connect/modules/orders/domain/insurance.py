"""An order's own insurance: the contact's policies the order bills, primary, secondary and
tertiary, and what is frozen when the order is completed.

The policies are the contact's, kept by `coverage`; the order keeps which ones it bills, by
id, with the payer and plan as they were when chosen. A new order takes the contact's
policies in force in benefit order. A person may choose others among the contact's
policies in force on the order's date, in any order of levels, but never one twice and
never a secondary without a primary. A self-pay order bills no policy.

When the order is completed, its policies, its lines with their prices and its delivery
address are frozen in a completion record, which is only ever added: reopening and
completing again adds another. Billing reads the latest one. No member id or other patient
detail is kept here.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from connect.modules.orders.domain.orders import Item
from connect.platform.common.errors import ValidationError

RANKS: tuple[int, ...] = (1, 2, 3)
RANK_LABEL: dict[int, str] = {1: "Primary", 2: "Secondary", 3: "Tertiary"}


@dataclass(frozen=True, slots=True)
class PolicyOption:
    """One of the contact's policies, as `coverage` answers for an order."""

    policy_id: UUID
    level: str
    """The policy's level code in the client's `insurance_type` list (P, S, T, W...)."""
    payer_id: str
    payer_name: str
    plan_name: str = ""
    starts: str = ""
    ends: str = ""


@dataclass(frozen=True, slots=True)
class OrderPolicy:
    """A policy the order bills, at one rank."""

    tenant_id: UUID
    order_id: UUID
    rank: int
    policy_id: UUID
    payer_id: str
    payer_name: str
    plan_name: str
    chosen_at: datetime
    chosen_by: UUID | None = None
    defaulted: bool = False
    """Taken from the contact's policies when the order was made, not chosen by a person."""


@dataclass(frozen=True, slots=True)
class FrozenLine:
    code: str
    quantity: int
    charge_cents: int | None
    price_type: str
    modifiers: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class Completion:
    """What an order billed and charged when it was completed. Only ever added."""

    id: UUID
    tenant_id: UUID
    order_id: UUID
    completed_at: datetime
    self_pay: bool
    policies: tuple[OrderPolicy, ...]
    lines: tuple[FrozenLine, ...]
    completed_by: UUID | None = None
    delivery_address: str = ""
    """Where the order went, on one line, as it was at completion. Sealed where stored."""

    @property
    def total_cents(self) -> int:
        return sum((line.charge_cents or 0) * line.quantity for line in self.lines)


def defaults(
    tenant_id: UUID,
    order_id: UUID,
    options: Sequence[PolicyOption],
    *,
    at: datetime,
    by: UUID | None,
) -> tuple[OrderPolicy, ...]:
    """The contact's policies in benefit order, the first three, as the order's."""
    return tuple(
        OrderPolicy(
            tenant_id=tenant_id,
            order_id=order_id,
            rank=rank,
            policy_id=option.policy_id,
            payer_id=option.payer_id,
            payer_name=option.payer_name,
            plan_name=option.plan_name,
            chosen_at=at,
            chosen_by=by,
            defaulted=True,
        )
        for rank, option in zip(RANKS, options, strict=False)
    )


def choose(
    tenant_id: UUID,
    order_id: UUID,
    chosen: Sequence[UUID | None],
    options: Sequence[PolicyOption],
    *,
    at: datetime,
    by: UUID | None,
) -> tuple[OrderPolicy, ...]:
    """The policies a person chose, by rank: primary first. Each must be one of the
    contact's policies in force; none twice; no rank after an empty one."""
    if len(chosen) > len(RANKS):
        raise ValidationError("an order bills at most three policies")
    by_id = {option.policy_id: option for option in options}
    kept: list[OrderPolicy] = []
    gap = False
    for rank, policy_id in zip(RANKS, chosen, strict=False):
        if policy_id is None:
            gap = True
            continue
        if gap:
            raise ValidationError(
                f"choose the {RANK_LABEL[rank - 1].lower()} policy before the "
                f"{RANK_LABEL[rank].lower()}"
            )
        option = by_id.get(policy_id)
        if option is None:
            raise ValidationError("choose one of the contact's policies in force")
        if any(policy.policy_id == policy_id for policy in kept):
            raise ValidationError("a policy is chosen twice")
        kept.append(
            OrderPolicy(
                tenant_id=tenant_id,
                order_id=order_id,
                rank=rank,
                policy_id=option.policy_id,
                payer_id=option.payer_id,
                payer_name=option.payer_name,
                plan_name=option.plan_name,
                chosen_at=at,
                chosen_by=by,
            )
        )
    return tuple(kept)


def frozen_lines(items: Sequence[Item]) -> tuple[FrozenLine, ...]:
    return tuple(
        FrozenLine(
            code=item.code,
            quantity=item.quantity,
            charge_cents=item.charge_cents,
            price_type=item.price_type,
            modifiers=item.modifiers,
        )
        for item in items
    )
