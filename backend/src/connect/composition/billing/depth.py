"""Billing's payer contracts, readiness list and claim routing matrix (t_0095), and the
wiring from their ports to the modules around billing.

The routing matrix is the rule kind `claim_routing`, kept by `rules` with no scope (one
matrix per organization), read and drafted here through `BillingRoutingRules`. The
readiness list reads the client's payers and the eligibility provider's settings from
`coverage` and the newest open orders from `orders`. Billing imports none of them.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.rules.wiring import BILLING, rule_service
from connect.modules.billing.application.edi import EdiHouses
from connect.modules.billing.application.ports import Coverage, Orders, WorkQueue
from connect.modules.billing.application.routing import (
    ClaimRouter,
    MatrixVersion,
    RoutingService,
)
from connect.modules.billing.domain.contracts import ReadinessPayer
from connect.modules.billing.domain.routing import ROUTING_RULES
from connect.modules.billing.infrastructure.depth_repository import SqlRouteStore
from connect.modules.billing.infrastructure.work_repository import SqlClaimWorkStore
from connect.modules.coverage.infrastructure.eligibility_payers_repository import (
    SqlEligibilityPayerStore,
)
from connect.modules.coverage.infrastructure.repository import SqlPayerStore
from connect.modules.orders.infrastructure.models import OrderRow
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.domain.rules import Actor, RuleSet

MATRIX_NAME = "Claim routing matrix"


def _version(found: RuleSet) -> MatrixVersion:
    return MatrixVersion(
        id=found.id,
        version=found.version,
        state=found.state,
        body=found.body,
        created_at=found.created_at,
        effective_from=found.effective_from,
        approved_at=found.approved_at,
        note=found.note,
    )


class BillingRoutingRules:
    """`RoutingRules`: the matrix as the rule kind `claim_routing`, with no scope."""

    def __init__(self, rules: RuleService) -> None:
        self._rules = rules

    async def current(self, tenant_id: UUID, day: date) -> MatrixVersion | None:
        found = await self._rules.resolve(tenant_id, BILLING, ROUTING_RULES, {}, day)
        return _version(found) if found is not None and not found.scope else None

    async def versions(self, tenant_id: UUID) -> list[MatrixVersion]:
        found, _total = await self._rules.page(
            tenant_id, owner=BILLING, kind=ROUTING_RULES, limit=50
        )
        return [_version(s) for s in found if not s.scope]

    async def draft(
        self,
        tenant_id: UUID,
        by: UUID,
        body: Mapping[str, Any],
        *,
        effective_from: date | None,
        note: str,
    ) -> MatrixVersion:
        made = await self._rules.draft(
            tenant_id,
            Actor.person(by),
            BILLING,
            ROUTING_RULES,
            {},
            body,
            name=MATRIX_NAME,
            effective_from=effective_from,
            note=note,
        )
        return _version(made)


def routing_service(session: AsyncSession) -> RoutingService:
    return RoutingService(BillingRoutingRules(rule_service(session)), SqlRouteStore(session))


def claim_router(
    session: AsyncSession,
    *,
    coverage: Coverage | None = None,
    orders: Orders | None = None,
    work: WorkQueue | None = None,
) -> ClaimRouter:
    """Routes a claim made ready, when the matrix is on; off, it does nothing."""
    return ClaimRouter(
        routing_service(session),
        SqlRouteStore(session),
        SqlClaimWorkStore(session),
        coverage=coverage,
        orders=orders,
        work=work,
    )


class BillingReadinessPayers:
    """`ReadinessPayers`: the client's payers asked of `coverage`, with whether each can be
    asked for eligibility (an eligibility payer id, or an eligibility provider setting for
    it) and whether it says where its claims go (a claims id or a claims address)."""

    def __init__(self, session: AsyncSession) -> None:
        self._payers = SqlPayerStore(session)
        self._settings = SqlEligibilityPayerStore(session)

    async def payers(self, tenant_id: UUID) -> list[ReadinessPayer]:
        settings = {s.payer_id for s in await self._settings.settings(tenant_id) if s.active}
        found: list[ReadinessPayer] = []
        for payer in await self._payers.all(tenant_id):
            found.append(
                ReadinessPayer(
                    payer_id=payer.payer_id,
                    name=payer.name,
                    active=payer.active,
                    eligibility_route=bool(payer.eligibility_payer_id)
                    or payer.source_payer_id in settings,
                    claims_route=bool(dict(payer.route_ids).get("claims") or payer.claims_address),
                    medicare=payer.medicare,
                )
            )
        return found

    async def exists(self, tenant_id: UUID, payer_id: str) -> bool:
        return await self._payers.get(tenant_id, payer_id.strip()) is not None


class BillingOpenOrderIds:
    """`OpenOrderIds`: the newest orders that are not done or cancelled, read from `orders`'
    table (ids only)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def recent_open(self, tenant_id: UUID, *, limit: int) -> list[UUID]:
        rows = await self._session.scalars(
            select(OrderRow.id)
            .where(OrderRow.tenant_id == tenant_id, OrderRow.status.not_in(("done", "cancelled")))
            .order_by(OrderRow.created_at.desc())
            .limit(limit)
        )
        return list(rows)


class BillingClaimChannels:
    """`ClaimChannels`: the organization sends every payer's claims one way (a connected
    clearinghouse, or claim files made by hand)."""

    def __init__(self, chooser: EdiHouses) -> None:
        self._chooser = chooser

    async def organization_route(self, tenant_id: UUID) -> bool:
        name, house = await self._chooser.house_for(tenant_id)
        return house is not None or name == "files"
