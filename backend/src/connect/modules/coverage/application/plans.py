"""A payer's plans and groups: listing, adding, changing and switching one off (t_0095).

The payer must be one of the client's; the payer record itself is never changed here. Who
may do it is decided by the route's permission (`coverage.see` to look, `coverage.change`
to change)."""

from __future__ import annotations

import builtins
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Protocol
from uuid import UUID, uuid4

from connect.modules.coverage.application.master import (
    HistoryRecorder,
    PartyStore,
    plan_fields,
)
from connect.modules.coverage.application.ports import PayerStore
from connect.modules.coverage.domain.master import HistoryAction
from connect.modules.coverage.domain.plans import PayerPlan, PlanKind, clean_payer_plan
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow


class PlanStore(Protocol):
    async def of_payer(self, tenant_id: UUID, payer_id: str) -> builtins.list[PayerPlan]:
        """Every plan and group of the payer, active or not."""
        ...

    async def get(self, tenant_id: UUID, plan_id: UUID) -> PayerPlan | None: ...

    async def add(self, plan: PayerPlan) -> None: ...

    async def save(self, plan: PayerPlan) -> None: ...


def _sorted(plans: builtins.list[PayerPlan]) -> builtins.list[PayerPlan]:
    return sorted(plans, key=lambda p: (p.kind, not p.active, p.code))


class PlanService:
    def __init__(
        self,
        store: PlanStore,
        payers: PayerStore,
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
        history: HistoryRecorder | None = None,
        parties: PartyStore | None = None,
    ) -> None:
        self._store = store
        self._payers = payers
        self._history = history
        self._parties = parties
        self._now = now
        self._new_id = new_id

    async def _payer(self, tenant_id: UUID, payer_id: str) -> str:
        found = await self._payers.get(tenant_id, payer_id.strip())
        if found is None:
            raise NotFoundError("that payer is not in your payers")
        return found.payer_id

    async def plans(
        self, tenant_id: UUID, payer_id: str, *, kind: PlanKind | None = None
    ) -> builtins.list[PayerPlan]:
        payer = await self._payer(tenant_id, payer_id)
        found = await self._store.of_payer(tenant_id, payer)
        return _sorted([p for p in found if kind is None or p.kind == kind])

    async def plan(self, tenant_id: UUID, plan_id: UUID) -> PayerPlan:
        found = await self._store.get(tenant_id, plan_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that plan or group is not in your records")
        return found

    async def _check(self, plan: PayerPlan, others: builtins.list[PayerPlan]) -> None:
        if any(o.id != plan.id and o.kind == plan.kind and o.code == plan.code for o in others):
            raise ConflictError(f"the payer already has a {plan.kind} with code {plan.code}")
        if plan.plan_id is not None:
            parent = next((o for o in others if o.id == plan.plan_id), None)
            if parent is None or parent.kind != "plan":
                raise ValidationError("choose one of this payer's plans")
        for party_id, kind in (
            (plan.administrator_id, "administrator"),
            (plan.network_id, "network"),
        ):
            if party_id is None:
                continue
            party = await self._parties.get(plan.tenant_id, party_id) if self._parties else None
            if party is None or party.tenant_id != plan.tenant_id or party.kind != kind:
                raise ValidationError(f"choose one of your {kind}s")

    async def _record(
        self,
        plan: PayerPlan,
        *,
        by: UUID | None,
        action: HistoryAction,
        before: PayerPlan | None,
    ) -> None:
        if self._history is None:
            return
        await self._history.record(
            plan.tenant_id,
            "plan",
            str(plan.id),
            by=by,
            action=action,
            before=plan_fields(before) if before else None,
            after=plan_fields(plan),
        )

    async def add(self, tenant_id: UUID, by: UUID | None, plan: PayerPlan) -> PayerPlan:
        payer = await self._payer(tenant_id, plan.payer_id)
        now = self._now()
        cleaned = clean_payer_plan(
            replace(
                plan,
                id=self._new_id(),
                tenant_id=tenant_id,
                payer_id=payer,
                created_at=now,
                updated_at=now,
                created_by=by,
                updated_by=by,
                active=True,
            )
        )
        await self._check(cleaned, await self._store.of_payer(tenant_id, payer))
        await self._store.add(cleaned)
        await self._record(cleaned, by=by, action="added", before=None)
        return cleaned

    async def change(self, tenant_id: UUID, by: UUID, plan_id: UUID, plan: PayerPlan) -> PayerPlan:
        """Its payer, kind, source and when it was added stay as they were."""
        before = await self.plan(tenant_id, plan_id)
        cleaned = clean_payer_plan(
            replace(
                plan,
                id=before.id,
                tenant_id=tenant_id,
                payer_id=before.payer_id,
                kind=before.kind,
                source=before.source,
                created_at=before.created_at,
                created_by=before.created_by,
                updated_at=self._now(),
                updated_by=by,
            )
        )
        await self._check(cleaned, await self._store.of_payer(tenant_id, before.payer_id))
        await self._store.save(cleaned)
        action: HistoryAction = "changed"
        if before.active != cleaned.active:
            action = "reactivated" if cleaned.active else "deactivated"
        await self._record(cleaned, by=by, action=action, before=before)
        return cleaned
