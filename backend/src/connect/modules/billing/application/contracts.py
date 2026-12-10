"""Contracts with payers and the billing readiness list (t_0095).

Who may do it is decided by the route: `billing.see` to look, `billing.pricing.change` to
add or change a contract. A restricted contract's terms and document are given only to a
caller who may see contract rates (`billing.contracts.rates`); the route says whether the
caller may. Nothing here changes a price, a claim or a hold: the readiness list only reads.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Protocol
from uuid import UUID, uuid4

from connect.modules.billing.application.ports import PricingStore
from connect.modules.billing.application.pricing import PricingService
from connect.modules.billing.domain.contracts import (
    Contract,
    ReadinessIssue,
    ReadinessPayer,
    clean_contract,
    contract_issues,
    overlapping,
    route_issues,
)
from connect.modules.billing.domain.routing import RouteRow
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_UNMAPPED_ORDERS = 100


class ContractStore(Protocol):
    async def contracts(
        self, tenant_id: UUID, *, payer_id: str | None = None
    ) -> builtins.list[Contract]:
        """Every version, of one payer when named."""
        ...

    async def get(self, tenant_id: UUID, contract_id: UUID) -> Contract | None: ...

    async def add(self, contract: Contract) -> None: ...

    async def save(self, contract: Contract) -> None: ...


class ReadinessPayers(Protocol):
    async def payers(self, tenant_id: UUID) -> builtins.list[ReadinessPayer]:
        """The client's payers as the readiness list reads them, asked of `coverage`."""
        ...

    async def exists(self, tenant_id: UUID, payer_id: str) -> bool: ...


class OpenOrderIds(Protocol):
    async def recent_open(self, tenant_id: UUID, *, limit: int) -> builtins.list[UUID]:
        """The newest orders that are not done or cancelled, asked of `orders`."""
        ...


class ClaimChannels(Protocol):
    async def organization_route(self, tenant_id: UUID) -> bool:
        """The organization sends claims one way for every payer (a clearinghouse, or claim
        files made by hand)."""
        ...


class RoutingRows(Protocol):
    async def current_rows(self, tenant_id: UUID, day: date) -> tuple[RouteRow, ...]:
        """The approved routing matrix's rows current on the day; empty when it is off."""
        ...


@dataclass(frozen=True, slots=True)
class ContractView:
    contract: Contract
    overlaps: tuple[Contract, ...] = ()


@dataclass(frozen=True, slots=True)
class Readiness:
    day: date
    issues: tuple[ReadinessIssue, ...]
    payers_checked: int
    orders_checked: int


class ContractService:
    def __init__(
        self,
        store: ContractStore,
        pricing_store: PricingStore,
        *,
        payers: ReadinessPayers | None = None,
        pricing: PricingService | None = None,
        orders: OpenOrderIds | None = None,
        channels: ClaimChannels | None = None,
        routing: RoutingRows | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._pricing_store = pricing_store
        self._payers = payers
        self._pricing = pricing
        self._orders = orders
        self._channels = channels
        self._routing = routing
        self._now = now
        self._new_id = new_id

    def today(self) -> date:
        return self._now().date()

    # ---- contracts ---------------------------------------------------------------------------

    async def contracts(
        self, tenant_id: UUID, *, payer_id: str | None = None, sees_rates: bool
    ) -> list[Contract]:
        found = await self._store.contracts(tenant_id, payer_id=payer_id)
        found.sort(key=lambda c: (c.payer_id, c.name.casefold(), c.family_id, -c.version))
        return [c if sees_rates else c.masked() for c in found]

    async def contract(self, tenant_id: UUID, contract_id: UUID, *, sees_rates: bool) -> Contract:
        found = await self._store.get(tenant_id, contract_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that contract is not in your records")
        return found if sees_rates else found.masked()

    async def _check(self, tenant_id: UUID, contract: Contract) -> None:
        if self._payers is not None and not await self._payers.exists(tenant_id, contract.payer_id):
            raise ValidationError("choose one of your payers")
        if contract.fee_schedule_id is not None:
            schedule = await self._pricing_store.get_schedule(tenant_id, contract.fee_schedule_id)
            if schedule is None:
                raise ValidationError("choose one of your fee schedules")
            if schedule.payer_id and schedule.payer_id != contract.payer_id:
                raise ValidationError("the fee schedule is another payer's")

    async def _view(self, contract: Contract, *, sees_rates: bool) -> ContractView:
        others = await self._store.contracts(contract.tenant_id, payer_id=contract.payer_id)
        shown = contract if sees_rates else contract.masked()
        return ContractView(
            shown,
            tuple(o if sees_rates else o.masked() for o in overlapping(contract, others)),
        )

    async def add(
        self, tenant_id: UUID, by: UUID, contract: Contract, *, sees_rates: bool
    ) -> ContractView:
        """A new contract, version 1 of its own family. Restricted terms are written only by
        someone who may see contract rates."""
        if contract.restricted and not sees_rates:
            raise ValidationError("only someone who may see contract rates adds a restricted one")
        now = self._now()
        new_id = self._new_id()
        cleaned = clean_contract(
            replace(
                contract,
                id=new_id,
                tenant_id=tenant_id,
                family_id=new_id,
                version=1,
                created_at=now,
                updated_at=now,
                created_by=by,
                updated_by=by,
            )
        )
        await self._check(tenant_id, cleaned)
        await self._store.add(cleaned)
        return await self._view(cleaned, sees_rates=sees_rates)

    async def new_version(
        self, tenant_id: UUID, by: UUID, contract_id: UUID, contract: Contract, *, sees_rates: bool
    ) -> ContractView:
        """A renegotiated contract: the next version of the same family, with its own dates.
        The payer stays. Without the rates permission, a restricted contract's terms and
        document are carried over unseen."""
        before = await self.contract(tenant_id, contract_id, sees_rates=True)
        family = await self._store.contracts(tenant_id, payer_id=before.payer_id)
        number = max(c.version for c in family if c.family_id == before.family_id) + 1
        hidden = before.restricted and not sees_rates
        now = self._now()
        cleaned = clean_contract(
            replace(
                contract,
                id=self._new_id(),
                tenant_id=tenant_id,
                family_id=before.family_id,
                version=number,
                payer_id=before.payer_id,
                restricted=True if hidden else contract.restricted,
                terms=before.terms if hidden else contract.terms,
                document_id=before.document_id if hidden else contract.document_id,
                created_at=now,
                updated_at=now,
                created_by=by,
                updated_by=by,
            )
        )
        await self._check(tenant_id, cleaned)
        await self._store.add(cleaned)
        return await self._view(cleaned, sees_rates=sees_rates)

    async def change(
        self, tenant_id: UUID, by: UUID, contract_id: UUID, contract: Contract, *, sees_rates: bool
    ) -> ContractView:
        """A version's details corrected. Its family, number and payer stay; a restricted
        version is changed only by someone who may see contract rates."""
        before = await self.contract(tenant_id, contract_id, sees_rates=True)
        if (before.restricted or contract.restricted) and not sees_rates:
            raise ValidationError(
                "only someone who may see contract rates changes a restricted one"
            )
        cleaned = clean_contract(
            replace(
                contract,
                id=before.id,
                tenant_id=tenant_id,
                family_id=before.family_id,
                version=before.version,
                payer_id=before.payer_id,
                created_at=before.created_at,
                created_by=before.created_by,
                updated_at=self._now(),
                updated_by=by,
            )
        )
        await self._check(tenant_id, cleaned)
        await self._store.save(cleaned)
        return await self._view(cleaned, sees_rates=sees_rates)

    # ---- readiness ---------------------------------------------------------------------------

    async def _claim_route(self, tenant_id: UUID, payer: ReadinessPayer, day: date) -> bool:
        rows = await self._routing.current_rows(tenant_id, day) if self._routing else ()
        if rows:
            return any(
                r.live(day) and (not r.payer_id or r.payer_id == payer.payer_id) for r in rows
            )
        if self._channels is not None and await self._channels.organization_route(tenant_id):
            return True
        return payer.claims_route

    async def _unmapped(self, tenant_id: UUID) -> tuple[list[ReadinessIssue], int]:
        if self._pricing is None or self._orders is None:
            return [], 0
        ids = await self._orders.recent_open(tenant_id, limit=MAX_UNMAPPED_ORDERS)
        names = (
            {p.payer_id: p.name for p in await self._payers.payers(tenant_id)}
            if (self._payers)
            else {}
        )
        seen: set[tuple[str, str]] = set()
        found: list[ReadinessIssue] = []
        for order_id in ids:
            try:
                order, payer, priced = await self._pricing.quote_order(tenant_id, order_id)
            except NotFoundError, ValidationError:
                continue
            if order.cancelled:
                continue
            for item in priced:
                if item.quote.found or (payer, item.quote.code) in seen:
                    continue
                seen.add((payer, item.quote.code))
                found.append(
                    ReadinessIssue(
                        "unmapped_code",
                        payer,
                        names.get(payer, payer or "Self pay"),
                        f"{item.quote.code} is ordered but no fee schedule prices it"
                        + (" for this payer or the default" if payer else ""),
                        code=item.quote.code,
                    )
                )
        return found, len(ids)

    async def readiness(self, tenant_id: UUID) -> Readiness:
        """What stands between each active payer and a clean claim, today. Read only."""
        day = self.today()
        payers = [p for p in await self._payers.payers(tenant_id)] if self._payers else []
        contracts = await self._store.contracts(tenant_id)
        issues: list[ReadinessIssue] = []
        for payer in sorted(payers, key=lambda p: p.name.casefold()):
            if not payer.active:
                continue
            issues += contract_issues(payer, contracts, day)
            issues += route_issues(
                payer, claim_route=await self._claim_route(tenant_id, payer, day)
            )
        unmapped, checked = await self._unmapped(tenant_id)
        return Readiness(
            day=day,
            issues=tuple(issues + unmapped),
            payers_checked=len([p for p in payers if p.active]),
            orders_checked=checked,
        )
