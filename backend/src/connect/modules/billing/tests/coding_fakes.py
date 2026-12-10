"""In-memory stand-ins for the narrative and modifier ports. All data is invented."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any
from uuid import UUID, uuid4

from connect.modules.billing.application.coding import (
    CodingSettings,
    LineNarrative,
    Proposal,
    RuleVersion,
)
from connect.modules.billing.domain.coding import (
    MODIFIER_RULES,
    NARRATIVE_RULES,
    CodingFacts,
    FoundEquipment,
    ModifierRules,
    NarrativeRules,
    RuleRef,
    parse_modifier_rules,
    parse_narrative_rules,
)


@dataclass
class MemoryCodingStore:
    kept_settings: dict[UUID, CodingSettings] = field(default_factory=dict[UUID, CodingSettings])
    kept_facts: dict[tuple[UUID, UUID], CodingFacts] = field(
        default_factory=dict[tuple[UUID, UUID], CodingFacts]
    )
    kept: list[Proposal] = field(default_factory=list[Proposal])
    lines: dict[UUID, LineNarrative] = field(default_factory=dict[UUID, LineNarrative])

    async def settings(self, tenant_id: UUID) -> CodingSettings | None:
        return self.kept_settings.get(tenant_id)

    async def save_settings(self, settings: CodingSettings) -> None:
        self.kept_settings[settings.tenant_id] = settings

    async def facts(self, tenant_id: UUID, order_id: UUID) -> CodingFacts | None:
        return self.kept_facts.get((tenant_id, order_id))

    async def save_facts(self, facts: CodingFacts) -> None:
        self.kept_facts[(facts.tenant_id, facts.order_id)] = facts

    async def proposals(self, tenant_id: UUID, claim_id: UUID) -> list[Proposal]:
        return [p for p in self.kept if p.tenant_id == tenant_id and p.claim_id == claim_id]

    async def add_proposal(self, proposal: Proposal) -> None:
        self.kept.append(proposal)

    async def save_proposal(self, proposal: Proposal) -> None:
        self.kept = [
            replace(
                p,
                status=proposal.status,
                decided_at=proposal.decided_at,
                decided_by=proposal.decided_by,
                decided_how=proposal.decided_how,
                dismiss_reason=proposal.dismiss_reason,
            )
            if p.id == proposal.id
            else p
            for p in self.kept
        ]

    async def narratives(self, tenant_id: UUID, claim_id: UUID) -> dict[UUID, LineNarrative]:
        return {
            k: v
            for k, v in self.lines.items()
            if v.tenant_id == tenant_id and v.claim_id == claim_id
        }

    async def set_narrative(self, narrative: LineNarrative) -> None:
        self.lines[narrative.claim_line_id] = narrative

    async def clear_narrative(self, tenant_id: UUID, claim_line_id: UUID) -> None:
        self.lines.pop(claim_line_id, None)


@dataclass
class KnownCodingRules:
    """Approved bodies by kind; every code and payer gets the same set."""

    bodies: dict[str, dict[str, Any]] = field(default_factory=dict[str, dict[str, Any]])
    ids: dict[str, UUID] = field(default_factory=dict[str, UUID])
    drafts: list[RuleVersion] = field(default_factory=list[RuleVersion])

    def approve(self, kind: str, body: dict[str, Any]) -> None:
        self.bodies[kind] = body
        self.ids[kind] = uuid4()

    async def narratives(
        self, tenant_id: UUID, code: str, payer_id: str, day: date
    ) -> tuple[NarrativeRules, RuleRef] | None:
        body = self.bodies.get(NARRATIVE_RULES)
        if body is None:
            return None
        return parse_narrative_rules(body), RuleRef(self.ids[NARRATIVE_RULES], 1)

    async def modifiers(
        self, tenant_id: UUID, code: str, payer_id: str, day: date
    ) -> tuple[ModifierRules, RuleRef] | None:
        body = self.bodies.get(MODIFIER_RULES)
        if body is None:
            return None
        return parse_modifier_rules(body), RuleRef(self.ids[MODIFIER_RULES], 1)

    async def versions(self, tenant_id: UUID) -> list[RuleVersion]:
        return list(self.drafts)

    async def add_starters(self, tenant_id: UUID, by: UUID) -> list[RuleVersion]:
        if self.drafts:
            return []
        self.drafts = [
            RuleVersion(uuid4(), kind, {}, 1, "draft", starter=True)
            for kind in (NARRATIVE_RULES, MODIFIER_RULES)
        ]
        return list(self.drafts)


@dataclass
class KnownHistory:
    found: list[FoundEquipment] = field(default_factory=list[FoundEquipment])

    async def base_equipment(
        self, tenant_id: UUID, contact_id: UUID, *, before_order_id: UUID
    ) -> list[FoundEquipment]:
        return list(self.found)
