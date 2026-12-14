"""Claim line narratives and modifier proposals (workstream 15, release C): the wiring from
billing's `coding` ports to the modules around it.

- The narrative templates and the modifier rules are the rule kinds `claim_narrative` and
  `claim_modifiers` kept by `rules` (registered in `composition/rules/wiring.py`). The platform's
  starter versions are added as drafts marked "needs your review"; the organization's approver
  approves them under Rules (`rules.approve`).
- The patient's base equipment history is read from `orders`: earlier delivered orders'
  items with a serial number in their details, or rented. A person confirms it.
- An order type's service kind comes from its profile (t_0095), and the plan a claim is
  routed by from the claim routing matrix's facts (`ClaimRouter.facts`, t_0095).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.billing.depth import claim_router
from connect.composition.rules.wiring import rule_service
from connect.modules.billing.application.coding import (
    ClaimCodingService,
    RuleVersion,
)
from connect.modules.billing.application.ports import Coverage, Orders, WorkQueue
from connect.modules.billing.domain.coding import (
    MODIFIER_RULES,
    NARRATIVE_RULES,
    OWNER,
    STARTER_NOTE,
    FoundEquipment,
    ModifierRules,
    NarrativeRules,
    RuleRef,
    parse_modifier_rules,
    parse_narrative_rules,
    starter_modifiers,
    starter_narratives,
)
from connect.modules.billing.domain.pricing import RENTAL
from connect.modules.billing.infrastructure.claims_repository import SqlClaimStore
from connect.modules.billing.infrastructure.coding_repository import SqlCodingStore
from connect.modules.billing.infrastructure.pricing_repository import SqlPricingStore
from connect.modules.orders.infrastructure.delivery import SqlDeliveryStore
from connect.modules.orders.infrastructure.desk import SqlDeskStore
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.modules.orders.infrastructure.type_profiles import SqlTypeProfileStore
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.domain.rules import Actor, RuleSet

MAX_FOUND = 20
STARTER_NAMES = {
    NARRATIVE_RULES: "Starter narratives (needs your review)",
    MODIFIER_RULES: "Starter modifier rules (needs your review)",
}


def _version(found: RuleSet) -> RuleVersion:
    return RuleVersion(
        id=found.id,
        kind=found.kind,
        scope=dict(found.scope),
        version=found.version,
        state=found.state,
        name=found.name,
        note=found.note,
        starter=bool(found.body.get("starter")),
        effective_from=found.effective_from,
        approved_at=found.approved_at,
    )


class BillingCodingRules:
    """`CodingRules`: the approved `claim_narrative` and `claim_modifiers` sets in force."""

    def __init__(self, rules: RuleService) -> None:
        self._rules = rules

    async def _resolve(
        self, tenant_id: UUID, kind: str, code: str, payer_id: str, day: date
    ) -> RuleSet | None:
        return await self._rules.resolve(
            tenant_id, OWNER, kind, {"code": code, "payer_id": payer_id}, day
        )

    async def narratives(
        self, tenant_id: UUID, code: str, payer_id: str, day: date
    ) -> tuple[NarrativeRules, RuleRef] | None:
        found = await self._resolve(tenant_id, NARRATIVE_RULES, code, payer_id, day)
        if found is None:
            return None
        return parse_narrative_rules(found.body), RuleRef(found.id, found.version)

    async def modifiers(
        self, tenant_id: UUID, code: str, payer_id: str, day: date
    ) -> tuple[ModifierRules, RuleRef] | None:
        found = await self._resolve(tenant_id, MODIFIER_RULES, code, payer_id, day)
        if found is None:
            return None
        return parse_modifier_rules(found.body), RuleRef(found.id, found.version)

    async def versions(self, tenant_id: UUID) -> list[RuleVersion]:
        found: list[RuleVersion] = []
        for kind in (NARRATIVE_RULES, MODIFIER_RULES):
            sets, _total = await self._rules.page(tenant_id, owner=OWNER, kind=kind, limit=200)
            found.extend(_version(s) for s in sets)
        return found

    async def add_starters(self, tenant_id: UUID, by: UUID) -> list[RuleVersion]:
        made: list[RuleVersion] = []
        starters: Mapping[str, dict[str, Any]] = {
            NARRATIVE_RULES: starter_narratives(),
            MODIFIER_RULES: starter_modifiers(),
        }
        for kind, body in starters.items():
            existing, total = await self._rules.page(tenant_id, owner=OWNER, kind=kind, limit=1)
            if total or existing:
                continue
            draft = await self._rules.draft(
                tenant_id,
                Actor.person(by),
                OWNER,
                kind,
                {},
                body,
                name=STARTER_NAMES[kind],
                note=STARTER_NOTE,
            )
            made.append(_version(draft))
        return made


class BillingEquipmentHistory:
    """`EquipmentHistory`: earlier delivered orders' items with a serial, or rented."""

    def __init__(self, session: AsyncSession) -> None:
        self._orders = SqlOrderStore(session)
        self._deliveries = SqlDeliveryStore(session)
        self._desk = SqlDeskStore(session)

    async def base_equipment(
        self, tenant_id: UUID, contact_id: UUID, *, before_order_id: UUID
    ) -> list[FoundEquipment]:
        found: list[FoundEquipment] = []
        for order in reversed(await self._orders.of_contact(tenant_id, contact_id)):
            if order.id == before_order_id or order.purpose != "delivery":
                continue
            delivery = await self._deliveries.get(tenant_id, order.id)
            if delivery is None or delivery.status != "delivered":
                continue
            details = await self._desk.details(tenant_id, order.id)
            for item in order.items:
                serial = details.items.get(str(item.id), {}).get("serial", "")
                if not serial and item.price_type.upper() != RENTAL:
                    continue
                found.append(
                    FoundEquipment(
                        order_id=order.id,
                        order_number=order.number,
                        code=item.code,
                        serial=serial,
                        delivered_on=delivery.delivered_at.date()
                        if delivery.delivered_at
                        else None,
                    )
                )
                if len(found) >= MAX_FOUND:
                    return found
        return found


class BillingServiceKinds:
    """`ServiceKinds`: the order type's profile (t_0095)."""

    def __init__(self, session: AsyncSession) -> None:
        self._profiles = SqlTypeProfileStore(session)

    async def service_kind(self, tenant_id: UUID, order_type: str) -> str:
        found = await self._profiles.profile(tenant_id, order_type)
        return found.service_kind if found is not None else ""


def coding_service(
    session: AsyncSession,
    *,
    orders: Orders,
    coverage: Coverage | None = None,
    work: WorkQueue | None = None,
) -> ClaimCodingService:
    """Narratives and modifier proposals on a tenant's session. Off until the organization
    switches them on."""
    return ClaimCodingService(
        SqlCodingStore(session),
        SqlClaimStore(session),
        orders=orders,
        rules=BillingCodingRules(rule_service(session)),
        fee_notes=SqlPricingStore(session),
        history=BillingEquipmentHistory(session),
        service_kinds=BillingServiceKinds(session),
        route_facts=claim_router(session, coverage=coverage, orders=orders),
        work=work,
    )
