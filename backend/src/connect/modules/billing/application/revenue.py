"""The revenue review (wave 2): underpayments against contracted rates, revenue leakage and
denial suggestions. Read only: it changes no claim, charge or ledger and sends nothing.

Each review check runs only when the Check Studio switched it on (`ReviewLevels`, kept by
`rules`); all three are off until a person switches one on. The contracted amount of a paid
line comes from the fee schedule named by the payer's contract in force on the service day
(billing's own contracts and fee schedules). The delivered items come from `orders` and the
resupply enrolments from `resupply`, through the host.

Who may look is decided before the call, by the route's permission.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Protocol
from uuid import UUID

from connect.modules.billing.application.contracts import ContractStore
from connect.modules.billing.application.ports import PricingStore
from connect.modules.billing.domain.contracts import Contract
from connect.modules.billing.domain.pricing import FeeLine, PriceAsk, pick_line, version_on
from connect.modules.billing.domain.revenue import (
    REVIEW_CHECKS,
    DeliveredItem,
    DenialSuggestion,
    Leak,
    OpenCharge,
    PaidLine,
    RentalState,
    ResupplyDue,
    ReviewReport,
    Underpayment,
    leaks,
    suggest,
    underpayments,
)
from connect.platform.common.errors import NotFoundError
from connect.platform.common.time import utcnow

LOOKBACK_DAYS = 365
"""How far back the review reads payments and deliveries."""


class RevenueFacts(Protocol):
    """Billing's own records, read for the review."""

    async def paid_lines(self, tenant_id: UUID, since: date) -> builtins.list[PaidLine]:
        """Posted or denied remittance lines matched to a claim line, serviced since the day.
        The contracted amount is left empty: the review fills it in."""
        ...

    async def charged_items(
        self, tenant_id: UUID, order_item_ids: Sequence[UUID]
    ) -> frozenset[UUID]:
        """Of these order items, the ones with a charge that is not void."""
        ...

    async def open_charges(self, tenant_id: UUID) -> builtins.list[OpenCharge]: ...

    async def rentals(self, tenant_id: UUID) -> builtins.list[RentalState]: ...

    async def claim_codes(self, tenant_id: UUID, claim_id: UUID) -> tuple[str, ...] | None:
        """The reason and remark codes on the claim's denied lines and rejections, as they
        came (`CO-197`, `N290`). None when the claim is not the organization's."""
        ...


class DeliveredItems(Protocol):
    """The order items delivered since a day, kept by `orders`."""

    async def delivered(self, tenant_id: UUID, since: date) -> builtins.list[DeliveredItem]: ...


class ResupplyFacts(Protocol):
    """Resupply enrolments due before a day, kept by `resupply`."""

    async def due(self, tenant_id: UUID, before: date) -> builtins.list[ResupplyDue]: ...


class ReviewLevels(Protocol):
    """The levels the Check Studio set for the review checks, kept by `rules`."""

    async def levels(self, tenant_id: UUID) -> dict[str, str]:
        """By review check: off or warning. A check not set is off."""
        ...


@dataclass(frozen=True, slots=True)
class DenialAdvice:
    claim_id: UUID
    switched_on: bool
    """False: the Check Studio has denial suggestions off; none is given."""
    suggestions: tuple[DenialSuggestion, ...]


class RevenueReview:
    def __init__(
        self,
        facts: RevenueFacts,
        contracts: ContractStore,
        pricing: PricingStore,
        *,
        delivered: DeliveredItems | None = None,
        resupply: ResupplyFacts | None = None,
        levels: ReviewLevels | None = None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._facts = facts
        self._contracts = contracts
        self._pricing = pricing
        self._delivered = delivered
        self._resupply = resupply
        self._levels = levels
        self._now = now

    async def levels(self, tenant_id: UUID) -> dict[str, str]:
        kept = await self._levels.levels(tenant_id) if self._levels is not None else {}
        return {key: kept.get(key, "off") for key in REVIEW_CHECKS}

    async def review(self, tenant_id: UUID) -> ReviewReport:
        """Every finding of the review checks switched on. A check switched off reads
        nothing."""
        levels = await self.levels(tenant_id)
        today = self._now().date()
        since = today - timedelta(days=LOOKBACK_DAYS)
        contracted = uncontracted = 0
        report_under: tuple[Underpayment, ...] = ()
        if levels["underpayments"] != "off":
            lines = await self._with_contracts(
                tenant_id, await self._facts.paid_lines(tenant_id, since)
            )
            judged = [line for line in lines if not line.denied]
            contracted = sum(1 for line in judged if line.contracted_allowed_cents is not None)
            uncontracted = len(judged) - contracted
            report_under = tuple(underpayments(lines))
        report_leaks: tuple[Leak, ...] = ()
        if levels["revenue_leakage"] != "off":
            delivered = (
                await self._delivered.delivered(tenant_id, since)
                if self._delivered is not None
                else []
            )
            charged = await self._facts.charged_items(
                tenant_id, [item.order_item_id for item in delivered]
            )
            due = await self._resupply.due(tenant_id, today) if self._resupply is not None else []
            report_leaks = tuple(
                leaks(
                    delivered=delivered,
                    charged_items=charged,
                    open_charges=await self._facts.open_charges(tenant_id),
                    rentals=await self._facts.rentals(tenant_id),
                    resupply=due,
                    today=today,
                )
            )
        return ReviewReport(
            levels=levels,
            underpayments=report_under,
            leaks=report_leaks,
            contracted_lines=contracted,
            uncontracted_lines=uncontracted,
        )

    async def denial_advice(self, tenant_id: UUID, claim_id: UUID) -> DenialAdvice:
        """Suggestions for the reason codes on one claim. A suggestion only."""
        codes = await self._facts.claim_codes(tenant_id, claim_id)
        if codes is None:
            raise NotFoundError("that claim is not in your records")
        levels = await self.levels(tenant_id)
        if levels["denial_recommendations"] == "off":
            return DenialAdvice(claim_id, False, ())
        return DenialAdvice(claim_id, True, tuple(suggest(codes)))

    # ---- contracted amounts --------------------------------------------------------------

    async def _with_contracts(self, tenant_id: UUID, lines: Sequence[PaidLine]) -> list[PaidLine]:
        by_payer: dict[str, list[Contract]] = {}
        schedule_lines: dict[tuple[UUID, date], list[FeeLine]] = {}
        out: list[PaidLine] = []
        for line in lines:
            if line.denied or not line.payer_id:
                out.append(line)
                continue
            if line.payer_id not in by_payer:
                by_payer[line.payer_id] = await self._contracts.contracts(
                    tenant_id, payer_id=line.payer_id
                )
            contract = _contract_on(by_payer[line.payer_id], line.service_from)
            if contract is None or contract.fee_schedule_id is None:
                out.append(line)
                continue
            mark = (contract.fee_schedule_id, line.service_from)
            if mark not in schedule_lines:
                versions = await self._pricing.versions(tenant_id, contract.fee_schedule_id)
                version = version_on(versions, line.service_from)
                schedule_lines[mark] = (
                    await self._pricing.lines(tenant_id, version.id) if version else []
                )
            fee = pick_line(
                schedule_lines[mark],
                PriceAsk(code=line.code, day=line.service_from, modifiers=line.modifiers),
            )
            allowed = fee.allowed_cents if fee is not None else None
            out.append(
                replace(
                    line,
                    contract_id=contract.id,
                    contracted_allowed_cents=allowed,
                    restricted=contract.restricted,
                )
            )
        return out


def _contract_on(contracts: Sequence[Contract], day: date) -> Contract | None:
    """The contract in force on the day with a fee schedule: the newest version, the one
    for every plan before a narrower one."""
    found = [c for c in contracts if c.covers(day) and c.fee_schedule_id is not None]
    if not found:
        return None
    found.sort(key=lambda c: (c.plan_id != "", c.branch_id is not None, -c.version))
    return found[0]
