"""An order's policies and its completions in the tenant's database. No member id is kept:
the policy is `coverage`'s, by id. The delivery address frozen at completion is sealed."""

from __future__ import annotations

import builtins
from collections.abc import Sequence
from datetime import datetime
from typing import Any, cast
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.orders.domain.insurance import Completion, FrozenLine, OrderPolicy
from connect.modules.orders.infrastructure.models import CompletionRow, OrderPolicyRow
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place

SEALED_AT = "orders_completions"


def _policy(row: OrderPolicyRow) -> OrderPolicy:
    return OrderPolicy(
        tenant_id=row.tenant_id,
        order_id=row.order_id,
        rank=row.rank,
        policy_id=row.policy_id,
        payer_id=row.payer_id,
        payer_name=row.payer_name,
        plan_name=row.plan_name,
        chosen_at=row.chosen_at,
        chosen_by=row.chosen_by,
        defaulted=row.defaulted,
    )


def _policy_json(policy: OrderPolicy) -> dict[str, Any]:
    return {
        "rank": policy.rank,
        "policy_id": str(policy.policy_id),
        "payer_id": policy.payer_id,
        "payer_name": policy.payer_name,
        "plan_name": policy.plan_name,
        "chosen_at": policy.chosen_at.isoformat(),
        "chosen_by": str(policy.chosen_by) if policy.chosen_by else None,
        "defaulted": policy.defaulted,
    }


def _completion(row: CompletionRow, cipher: FieldCipher) -> Completion:
    policies = tuple(
        OrderPolicy(
            tenant_id=row.tenant_id,
            order_id=row.order_id,
            rank=int(entry["rank"]),
            policy_id=UUID(str(entry["policy_id"])),
            payer_id=str(entry.get("payer_id") or ""),
            payer_name=str(entry.get("payer_name") or ""),
            plan_name=str(entry.get("plan_name") or ""),
            chosen_at=datetime.fromisoformat(str(entry["chosen_at"])),
            chosen_by=UUID(str(entry["chosen_by"])) if entry.get("chosen_by") else None,
            defaulted=bool(entry.get("defaulted")),
        )
        for entry in cast(list[dict[str, Any]], row.policies)
    )
    lines = tuple(
        FrozenLine(
            code=str(entry["code"]),
            quantity=int(entry["quantity"]),
            charge_cents=int(entry["charge_cents"])
            if entry.get("charge_cents") is not None
            else None,
            price_type=str(entry.get("price_type") or ""),
            modifiers=tuple(str(m) for m in cast(list[Any], entry.get("modifiers") or [])),
        )
        for entry in cast(list[dict[str, Any]], row.lines)
    )
    return Completion(
        id=row.id,
        tenant_id=row.tenant_id,
        order_id=row.order_id,
        completed_at=row.completed_at,
        self_pay=row.self_pay,
        policies=policies,
        lines=lines,
        completed_by=row.completed_by,
        delivery_address=cipher.open(
            bytes(row.delivery_address_sealed), place(SEALED_AT, "delivery_address", row.id)
        )
        if row.delivery_address_sealed is not None
        else "",
    )


class SqlInsuranceStore:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> builtins.list[OrderPolicy]:
        rows = await self._session.scalars(
            select(OrderPolicyRow)
            .where(OrderPolicyRow.tenant_id == tenant_id, OrderPolicyRow.order_id == order_id)
            .order_by(OrderPolicyRow.rank)
            .execution_options(populate_existing=True)
        )
        return [_policy(row) for row in rows]

    async def replace(
        self, tenant_id: UUID, order_id: UUID, policies: Sequence[OrderPolicy]
    ) -> None:
        await self._session.execute(
            delete(OrderPolicyRow).where(
                OrderPolicyRow.tenant_id == tenant_id, OrderPolicyRow.order_id == order_id
            )
        )
        if policies:
            await self._session.execute(
                insert(OrderPolicyRow).values(
                    [
                        {
                            "tenant_id": tenant_id,
                            "order_id": order_id,
                            "rank": policy.rank,
                            "policy_id": policy.policy_id,
                            "payer_id": policy.payer_id,
                            "payer_name": policy.payer_name,
                            "plan_name": policy.plan_name,
                            "defaulted": policy.defaulted,
                            "chosen_at": policy.chosen_at,
                            "chosen_by": policy.chosen_by,
                        }
                        for policy in policies
                    ]
                )
            )

    async def add_completion(self, completion: Completion) -> None:
        sealed: bytes | None = None
        if completion.delivery_address:
            cipher = await field_cipher(self._session)
            sealed = cipher.seal(
                completion.delivery_address,
                place(SEALED_AT, "delivery_address", completion.id),
            )
        self._session.add(
            CompletionRow(
                id=completion.id,
                tenant_id=completion.tenant_id,
                order_id=completion.order_id,
                completed_at=completion.completed_at,
                completed_by=completion.completed_by,
                self_pay=completion.self_pay,
                policies=[_policy_json(policy) for policy in completion.policies],
                lines=[
                    {
                        "code": line.code,
                        "quantity": line.quantity,
                        "charge_cents": line.charge_cents,
                        "price_type": line.price_type,
                        "modifiers": list(line.modifiers),
                    }
                    for line in completion.lines
                ],
                total_cents=completion.total_cents,
                delivery_address_sealed=sealed,
            )
        )
        await self._session.flush()

    async def completions(self, tenant_id: UUID, order_id: UUID) -> builtins.list[Completion]:
        rows = await self._session.scalars(
            select(CompletionRow)
            .where(CompletionRow.tenant_id == tenant_id, CompletionRow.order_id == order_id)
            .order_by(CompletionRow.seq.desc())
        )
        cipher = await field_cipher(self._session)
        return [_completion(row, cipher) for row in rows]
