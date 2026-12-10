"""Claim line narratives and modifier suggestions: the service (workstream 15, release C).

See `billing.domain.coding` for the rules. This keeps the organization's mode, an order's
recorded facts, the proposals made for each claim line and what a person (or, switched on,
the organization's own rules) decided, and the narrative each line sends.

Wired into `ClaimService` through its `ClaimCoding` port: told of a claim made or about to be
made ready it refreshes the proposals (applying complete ones in `auto` on a draft claim),
and the scrub reads each line's state for its two warning checks. Off, it does nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Literal, Protocol, get_args
from uuid import UUID, uuid4

from connect.modules.billing.application.ports import (
    ClaimStore,
    Narratives,
    Orders,
    WorkQueue,
)
from connect.modules.billing.domain.claims import EDITABLE, Claim, ClaimLine
from connect.modules.billing.domain.coding import (
    MAX_NOTE,
    CodingFacts,
    FoundEquipment,
    LineCheck,
    LineContext,
    LineProposals,
    Mode,
    ModifierRules,
    NarrativeRules,
    RuleRef,
    clean_facts,
    line_check,
    mode_of,
    propose,
)
from connect.modules.billing.domain.orders import BillingOrder
from connect.modules.billing.domain.pricing import clean_modifiers
from connect.modules.billing.domain.routing import RouteFacts
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

ProposalKind = Literal["narrative", "modifier"]
ProposalStatus = Literal["open", "accepted", "applied", "dismissed", "superseded"]
PROPOSAL_STATUSES: tuple[ProposalStatus, ...] = get_args(ProposalStatus)
DecidedHow = Literal["", "person", "auto"]

FACTS_TASK = "billing_coding_facts"
"""The "Needs you" kind raised when a narrative or a modifier needs a fact nobody recorded."""
MAX_DISMISS_REASON = 300
PREVIEW_CLAIMS = 200


@dataclass(frozen=True, slots=True)
class Proposal:
    """One proposal kept for a claim line, and what was decided. Only its status changes."""

    id: UUID
    tenant_id: UUID
    claim_id: UUID
    claim_line_id: UUID
    kind: ProposalKind
    created_at: datetime
    modifier: str = ""
    narrative: str = ""
    """Sealed where it is kept."""
    reason: str = ""
    source: str = ""
    """`built_in`, `rule` or `template`."""
    rule_set_id: UUID | None = None
    rule_version: int | None = None
    template_key: str = ""
    missing: tuple[str, ...] = ()
    conflict: str = ""
    status: ProposalStatus = "open"
    decided_at: datetime | None = None
    decided_by: UUID | None = None
    decided_how: DecidedHow = ""
    dismiss_reason: str = ""

    @property
    def key(self) -> tuple[UUID, str, str]:
        """What makes two proposals the same: the line and the modifier or the text."""
        return (self.claim_line_id, self.kind, self.modifier or self.narrative)

    @property
    def complete(self) -> bool:
        if self.kind == "modifier":
            return bool(self.modifier) and not self.conflict
        return bool(self.narrative) and not self.missing and len(self.narrative) <= MAX_NOTE


@dataclass(frozen=True, slots=True)
class LineNarrative:
    """The narrative a claim line sends as its note, once a person accepted it (or the
    organization's `auto` mode applied it)."""

    tenant_id: UUID
    claim_id: UUID
    claim_line_id: UUID
    text: str
    set_at: datetime
    set_by: UUID | None = None
    set_how: DecidedHow = "person"
    proposal_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class CodingSettings:
    tenant_id: UUID
    mode: Mode = "off"
    updated_at: datetime | None = None
    updated_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class RuleVersion:
    """A version of a narrative or modifier rule set, as the screens show it."""

    id: UUID
    kind: str
    scope: Mapping[str, str]
    version: int
    state: str
    name: str = ""
    note: str = ""
    starter: bool = False
    effective_from: date | None = None
    approved_at: datetime | None = None


class CodingStore(Protocol):
    async def settings(self, tenant_id: UUID) -> CodingSettings | None: ...

    async def save_settings(self, settings: CodingSettings) -> None: ...

    async def facts(self, tenant_id: UUID, order_id: UUID) -> CodingFacts | None: ...

    async def save_facts(self, facts: CodingFacts) -> None: ...

    async def proposals(self, tenant_id: UUID, claim_id: UUID) -> list[Proposal]:
        """Every proposal of the claim, oldest first."""
        ...

    async def add_proposal(self, proposal: Proposal) -> None: ...

    async def save_proposal(self, proposal: Proposal) -> None:
        """Only the status and the decision change."""
        ...

    async def narratives(self, tenant_id: UUID, claim_id: UUID) -> dict[UUID, LineNarrative]:
        """By claim line id."""
        ...

    async def set_narrative(self, narrative: LineNarrative) -> None:
        """Added, or the line's narrative replaced."""
        ...

    async def clear_narrative(self, tenant_id: UUID, claim_line_id: UUID) -> None: ...


class CodingRules(Protocol):
    """The organization's approved narrative and modifier rule sets, kept by `rules`."""

    async def narratives(
        self, tenant_id: UUID, code: str, payer_id: str, day: date
    ) -> tuple[NarrativeRules, RuleRef] | None: ...

    async def modifiers(
        self, tenant_id: UUID, code: str, payer_id: str, day: date
    ) -> tuple[ModifierRules, RuleRef] | None: ...

    async def versions(self, tenant_id: UUID) -> list[RuleVersion]:
        """Every version of both kinds, newest first."""
        ...

    async def add_starters(self, tenant_id: UUID, by: UUID) -> list[RuleVersion]:
        """The platform's starter versions as drafts marked "needs your review", for a kind
        that has no version yet. Never approved here."""
        ...


class EquipmentHistory(Protocol):
    """The patient's earlier delivered orders' items, asked of `orders`."""

    async def base_equipment(
        self, tenant_id: UUID, contact_id: UUID, *, before_order_id: UUID
    ) -> list[FoundEquipment]: ...


class ServiceKinds(Protocol):
    """An order type's profile (t_0095): `equipment`, `service` or empty."""

    async def service_kind(self, tenant_id: UUID, order_type: str) -> str: ...


class RouteFactsSource(Protocol):
    """What the claim routing matrix routes a claim by (t_0095, `ClaimRouter.facts`)."""

    async def facts(self, claim: Claim, day: date) -> RouteFacts: ...


@dataclass(frozen=True, slots=True)
class LinePreview:
    line_id: UUID
    number: int
    code: str
    modifiers: tuple[str, ...]
    proposals: LineProposals
    note: str = ""
    """What the line sends as its note today."""
    note_source: Literal["", "accepted", "fee_schedule"] = ""
    rental_month: int | None = None
    price_type: str = ""


@dataclass(frozen=True, slots=True)
class CodingView:
    """A claim's (or an order's) narratives and modifiers, as proposed now. Reading it
    writes nothing."""

    mode: Mode
    order_id: UUID
    lines: tuple[LinePreview, ...] = ()
    kept: tuple[Proposal, ...] = ()
    facts: CodingFacts | None = None
    found: tuple[FoundEquipment, ...] = ()
    claim_id: UUID | None = None
    editable: bool = False


@dataclass(frozen=True, slots=True)
class ModePreview:
    mode: Mode
    draft_claims: int
    """Draft claims looked at (at most `PREVIEW_CLAIMS`)."""
    would_change: int
    """Of them, claims a complete proposal would change in `auto`."""
    lines: int


@dataclass(frozen=True, slots=True)
class _Rules:
    narratives: tuple[NarrativeRules, RuleRef] | None = None
    modifiers: tuple[ModifierRules, RuleRef] | None = None


@dataclass
class _Cache:
    rules: dict[tuple[str, str], _Rules] = field(default_factory=dict[tuple[str, str], _Rules])


class ClaimCodingService:
    def __init__(
        self,
        store: CodingStore,
        claims: ClaimStore,
        *,
        orders: Orders | None = None,
        rules: CodingRules | None = None,
        fee_notes: Narratives | None = None,
        history: EquipmentHistory | None = None,
        service_kinds: ServiceKinds | None = None,
        route_facts: RouteFactsSource | None = None,
        work: WorkQueue | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._claims = claims
        self._orders = orders
        self._rules = rules
        self._fee_notes = fee_notes
        self._history = history
        self._kinds = service_kinds
        self._route_facts = route_facts
        self._work = work
        self._now = now
        self._new_id = new_id

    def today(self) -> date:
        return self._now().date()

    # ---- the switch -----------------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> CodingSettings:
        return await self._store.settings(tenant_id) or CodingSettings(tenant_id)

    async def mode(self, tenant_id: UUID) -> Mode:
        return (await self.settings(tenant_id)).mode

    async def save_mode(self, tenant_id: UUID, by: UUID, mode: str) -> CodingSettings:
        settings = CodingSettings(tenant_id, mode_of(mode), self._now(), by)
        await self._store.save_settings(settings)
        return settings

    async def rule_versions(self, tenant_id: UUID) -> list[RuleVersion]:
        return await self._rules.versions(tenant_id) if self._rules is not None else []

    async def add_starters(self, tenant_id: UUID, by: UUID) -> list[RuleVersion]:
        """The platform's starter templates and modifier rules, as drafts that need the
        organization's review. Never approved here."""
        return await self._rules.add_starters(tenant_id, by) if self._rules is not None else []

    async def preview_mode(self, tenant_id: UUID, mode: str) -> ModePreview:
        """What switching to `mode` would do to today's draft claims, before it is saved:
        how many a complete proposal would change in `auto`. Writes nothing."""
        chosen = mode_of(mode)
        drafts, _total = await self._claims.claims(
            tenant_id,
            status="draft",
            contact_id=None,
            order_id=None,
            payer_id=None,
            limit=PREVIEW_CLAIMS,
            offset=0,
        )
        changed = lines = 0
        if chosen == "auto":
            cache = _Cache()
            for claim in drafts:
                view = await self._claim_view(claim, cache)
                touched = sum(1 for line in view.lines if self._complete(line))
                if touched:
                    changed += 1
                    lines += touched
        return ModePreview(chosen, len(drafts), changed, lines)

    @staticmethod
    def _complete(line: LinePreview) -> bool:
        proposals = line.proposals
        narrative = proposals.narrative
        return bool(
            (narrative is not None and narrative.complete and narrative.text != line.note)
            or any(p.complete for p in proposals.modifiers)
        )

    # ---- an order's facts -----------------------------------------------------------------

    async def _order(self, tenant_id: UUID, order_id: UUID) -> BillingOrder:
        found = await self._orders.order(tenant_id, order_id) if self._orders else None
        if found is None:
            raise NotFoundError("order not found")
        return found

    async def found_equipment(self, tenant_id: UUID, order_id: UUID) -> list[FoundEquipment]:
        """Base equipment in the patient's history, for a person to confirm."""
        if self._history is None:
            return []
        order = await self._order(tenant_id, order_id)
        return await self._history.base_equipment(
            tenant_id, order.contact_id, before_order_id=order.id
        )

    async def facts(self, tenant_id: UUID, order_id: UUID) -> CodingFacts:
        await self._order(tenant_id, order_id)
        return await self._store.facts(tenant_id, order_id) or CodingFacts(tenant_id, order_id)

    async def save_facts(self, tenant_id: UUID, by: UUID, facts: CodingFacts) -> CodingFacts:
        await self._order(tenant_id, facts.order_id)
        cleaned = clean_facts(
            replace(facts, tenant_id=tenant_id, updated_at=self._now(), updated_by=by),
            self.today(),
        )
        await self._store.save_facts(cleaned)
        return cleaned

    # ---- proposing ------------------------------------------------------------------------

    async def _rules_for(self, tenant_id: UUID, code: str, payer_id: str, cache: _Cache) -> _Rules:
        key = (code, payer_id)
        if key not in cache.rules:
            if self._rules is None:
                cache.rules[key] = _Rules()
            else:
                day = self.today()
                cache.rules[key] = _Rules(
                    await self._rules.narratives(tenant_id, code, payer_id, day),
                    await self._rules.modifiers(tenant_id, code, payer_id, day),
                )
        return cache.rules[key]

    async def _context(self, order: BillingOrder) -> tuple[CodingFacts | None, str]:
        """The order's recorded facts and its type's service kind (the type profile)."""
        facts = await self._store.facts(order.tenant_id, order.id)
        kind = (
            await self._kinds.service_kind(order.tenant_id, order.order_type)
            if self._kinds is not None and order.order_type
            else ""
        )
        return facts, kind

    def _propose(self, line: LineContext, rules: _Rules) -> LineProposals:
        narratives, narrative_ref = rules.narratives or (None, None)
        modifiers, modifier_ref = rules.modifiers or (None, None)
        return propose(
            line,
            narratives,
            modifiers,
            narrative_rule=narrative_ref,
            modifier_rule=modifier_ref,
        )

    async def _claim_view(self, claim: Claim, cache: _Cache | None = None) -> CodingView:
        cache = cache or _Cache()
        tenant_id = claim.tenant_id
        order = await self._order(tenant_id, claim.order_id)
        lines = await self._claims.lines(tenant_id, claim.id)
        day = min((line.service_from for line in lines), default=self.today())
        plan = ""
        if self._route_facts is not None:
            plan = (await self._route_facts.facts(claim, day)).plan
        facts, kind = await self._context(order)
        kept = await self._store.narratives(tenant_id, claim.id)
        charges = {
            line.charge_id: await self._claims.get_charge(tenant_id, line.charge_id)
            for line in lines
        }
        fee = (
            await self._fee_notes.narratives(tenant_id, [line.charge_id for line in lines])
            if self._fee_notes is not None
            else {}
        )
        previews: list[LinePreview] = []
        for line in lines:
            charge = charges.get(line.charge_id)
            price_type = charge.price_type if charge is not None else ""
            context = LineContext(
                line_id=line.id,
                number=line.number,
                code=line.code,
                price_type=price_type,
                modifiers=line.modifiers,
                service_from=line.service_from,
                rental_month=line.rental_month,
                payer_id=claim.payer_id,
                plan=plan,
                order_type=order.order_type,
                service_kind=kind,
                facts=facts,
            )
            rules = await self._rules_for(tenant_id, line.code, claim.payer_id, cache)
            accepted = kept.get(line.id)
            note, source = (
                (accepted.text, "accepted")
                if accepted is not None
                else (fee.get(line.charge_id, ""), "fee_schedule" if line.charge_id in fee else "")
            )
            previews.append(
                LinePreview(
                    line_id=line.id,
                    number=line.number,
                    code=line.code,
                    modifiers=line.modifiers,
                    proposals=self._propose(context, rules),
                    note=note,
                    note_source=source,
                    rental_month=line.rental_month,
                    price_type=price_type,
                )
            )
        return CodingView(
            mode=await self.mode(tenant_id),
            order_id=order.id,
            lines=tuple(previews),
            kept=tuple(await self._store.proposals(tenant_id, claim.id)),
            facts=facts,
            claim_id=claim.id,
            editable=claim.status in EDITABLE,
        )

    async def _claim(self, tenant_id: UUID, claim_id: UUID) -> Claim:
        found = await self._claims.get_claim(tenant_id, claim_id)
        if found is None:
            raise NotFoundError("claim not found")
        return found

    async def claim_view(self, tenant_id: UUID, claim_id: UUID) -> CodingView:
        """The preview on a claim: what each line would be proposed now, what it sends today
        and every proposal kept with its decision. Writes nothing."""
        view = await self._claim_view(await self._claim(tenant_id, claim_id))
        found = await self.found_equipment(tenant_id, view.order_id)
        return replace(view, found=tuple(found))

    async def order_view(self, tenant_id: UUID, order_id: UUID) -> CodingView:
        """The preview on an order, before any claim: the order's items as lines, for the
        payer named (none: only the built-in modifiers and code-wide templates)."""
        order = await self._order(tenant_id, order_id)
        facts, kind = await self._context(order)
        cache = _Cache()
        previews: list[LinePreview] = []
        for number, item in enumerate(order.items, start=1):
            context = LineContext(
                line_id=item.id,
                number=number,
                code=item.code,
                price_type=item.price_type,
                modifiers=item.modifiers,
                service_from=order.delivered_on or order.order_date,
                order_type=order.order_type,
                service_kind=kind,
                facts=facts,
            )
            rules = await self._rules_for(tenant_id, item.code, "", cache)
            previews.append(
                LinePreview(
                    line_id=item.id,
                    number=number,
                    code=item.code,
                    modifiers=item.modifiers,
                    proposals=self._propose(context, rules),
                    price_type=item.price_type,
                )
            )
        return CodingView(
            mode=await self.mode(tenant_id),
            order_id=order.id,
            lines=tuple(previews),
            facts=facts,
            found=tuple(await self.found_equipment(tenant_id, order_id)),
        )

    # ---- keeping proposals ----------------------------------------------------------------

    def _records(self, claim: Claim, view: CodingView) -> list[Proposal]:
        now = self._now()
        found: list[Proposal] = []
        for line in view.lines:
            narrative = line.proposals.narrative
            if narrative is not None and (narrative.text != line.note or narrative.missing):
                found.append(
                    Proposal(
                        id=self._new_id(),
                        tenant_id=claim.tenant_id,
                        claim_id=claim.id,
                        claim_line_id=line.line_id,
                        kind="narrative",
                        created_at=now,
                        narrative=narrative.text,
                        reason=narrative.reason,
                        source="template",
                        rule_set_id=narrative.rule.rule_set_id if narrative.rule else None,
                        rule_version=narrative.rule.version if narrative.rule else None,
                        template_key=narrative.template_key,
                        missing=narrative.missing,
                        conflict="too long" if narrative.too_long else "",
                    )
                )
            for modifier in line.proposals.modifiers:
                found.append(
                    Proposal(
                        id=self._new_id(),
                        tenant_id=claim.tenant_id,
                        claim_id=claim.id,
                        claim_line_id=line.line_id,
                        kind="modifier",
                        created_at=now,
                        modifier=modifier.modifier,
                        reason=modifier.reason,
                        source=modifier.source,
                        rule_set_id=modifier.rule.rule_set_id if modifier.rule else None,
                        rule_version=modifier.rule.version if modifier.rule else None,
                        conflict=modifier.conflict,
                    )
                )
        return found

    async def refresh(
        self, tenant_id: UUID, claim_id: UUID, *, by: UUID | None, by_module: str = ""
    ) -> CodingView:
        """The claim's proposals made again from today's facts and rules: a new one is kept,
        an open one no longer proposed is superseded, a decided one stays decided. In `auto`
        a complete proposal on a draft claim is applied. Off: nothing happens."""
        claim = await self._claim(tenant_id, claim_id)
        await self._refresh(claim, by=by, by_module=by_module)
        return await self.claim_view(tenant_id, claim_id)

    async def _refresh(self, claim: Claim, *, by: UUID | None, by_module: str) -> None:
        mode = await self.mode(claim.tenant_id)
        if mode == "off":
            return
        view = await self._claim_view(claim)
        existing = list(view.kept)
        first_time = not existing
        fresh = self._records(claim, view)
        fresh_keys = {p.key for p in fresh}
        now = self._now()
        for old in existing:
            if old.status == "open" and old.key not in fresh_keys:
                await self._store.save_proposal(replace(old, status="superseded", decided_at=now))
        known = {p.key for p in existing if p.status != "superseded"}
        added: list[Proposal] = []
        for proposal in fresh:
            if proposal.key in known:
                continue
            await self._store.add_proposal(proposal)
            added.append(proposal)
        if mode == "auto" and claim.status in EDITABLE:
            for proposal in await self._store.proposals(claim.tenant_id, claim.id):
                if proposal.status == "open" and proposal.complete:
                    await self._apply(claim, proposal, by=None, how="auto")
        missing = sorted(
            {m for line in view.lines for m in line.proposals.missing}
            | {m for p in added for m in p.missing}
        )
        if first_time and missing and self._work is not None:
            await self._work.raise_item(
                claim.tenant_id,
                kind=FACTS_TASK,
                record_type="order",
                record_id=claim.order_id,
                summary=f"Claim {claim.number}: record the facts its narrative or modifiers need",
                details={"claim": claim.number, "facts": ", ".join(missing)},
            )
        del by, by_module

    # ---- deciding -------------------------------------------------------------------------

    async def _decidable(
        self, tenant_id: UUID, claim_id: UUID, proposal_id: UUID
    ) -> tuple[Claim, Proposal]:
        claim = await self._claims.lock_claim(tenant_id, claim_id)
        if claim is None:
            raise NotFoundError("claim not found")
        proposal = next(
            (p for p in await self._store.proposals(tenant_id, claim_id) if p.id == proposal_id),
            None,
        )
        if proposal is None:
            raise NotFoundError("proposal not found")
        if proposal.status != "open":
            raise ConflictError("this proposal is already decided")
        return claim, proposal

    async def _apply(
        self, claim: Claim, proposal: Proposal, *, by: UUID | None, how: DecidedHow
    ) -> None:
        line = next(
            (
                x
                for x in await self._claims.lines(claim.tenant_id, claim.id)
                if x.id == proposal.claim_line_id
            ),
            None,
        )
        if line is None:
            raise NotFoundError("claim line not found")
        now = self._now()
        if proposal.kind == "modifier":
            if proposal.modifier not in line.modifiers:
                changed: ClaimLine = replace(
                    line, modifiers=clean_modifiers((*line.modifiers, proposal.modifier), line.code)
                )
                await self._claims.save_line(changed)
        else:
            await self._store.set_narrative(
                LineNarrative(
                    tenant_id=claim.tenant_id,
                    claim_id=claim.id,
                    claim_line_id=line.id,
                    text=proposal.narrative,
                    set_at=now,
                    set_by=by,
                    set_how=how,
                    proposal_id=proposal.id,
                )
            )
        await self._store.save_proposal(
            replace(
                proposal,
                status="accepted" if how == "person" else "applied",
                decided_at=now,
                decided_by=by,
                decided_how=how,
            )
        )
        await self._claims.save_claim(replace(claim, updated_at=now, findings=()))

    async def accept(
        self, tenant_id: UUID, by: UUID, claim_id: UUID, proposal_id: UUID
    ) -> CodingView:
        """A person accepts a proposal: the modifier is added to the line, or the narrative
        becomes the line's note. Only on a draft claim, and only a complete proposal."""
        claim, proposal = await self._decidable(tenant_id, claim_id, proposal_id)
        if claim.status not in EDITABLE:
            raise ConflictError("only a draft claim's lines change: move it back to draft")
        if not proposal.complete:
            raise ConflictError(
                "this proposal is not complete: record the missing facts or fix the conflict"
            )
        await self._apply(claim, proposal, by=by, how="person")
        return await self.claim_view(tenant_id, claim_id)

    async def dismiss(
        self, tenant_id: UUID, by: UUID, claim_id: UUID, proposal_id: UUID, reason: str
    ) -> CodingView:
        """A person sets a proposal aside, with the reason. The line does not change."""
        cleaned = " ".join(reason.split())
        if not cleaned:
            raise ValidationError("say why the proposal is set aside")
        if len(cleaned) > MAX_DISMISS_REASON:
            raise ValidationError(f"the reason is at most {MAX_DISMISS_REASON} characters")
        _claim, proposal = await self._decidable(tenant_id, claim_id, proposal_id)
        await self._store.save_proposal(
            replace(
                proposal,
                status="dismissed",
                decided_at=self._now(),
                decided_by=by,
                decided_how="person",
                dismiss_reason=cleaned,
            )
        )
        return await self.claim_view(tenant_id, claim_id)

    async def clear_narrative(
        self, tenant_id: UUID, by: UUID, claim_id: UUID, line_id: UUID
    ) -> CodingView:
        """The accepted narrative taken off a draft claim's line: it sends the fee
        schedule's note again, if any."""
        claim = await self._claims.lock_claim(tenant_id, claim_id)
        if claim is None:
            raise NotFoundError("claim not found")
        if claim.status not in EDITABLE:
            raise ConflictError("only a draft claim's lines change: move it back to draft")
        await self._store.clear_narrative(tenant_id, line_id)
        await self._claims.save_claim(replace(claim, updated_at=self._now(), findings=()))
        del by
        return await self.claim_view(tenant_id, claim_id)

    # ---- the ports ClaimService and the claim file read -----------------------------------

    async def prepare(self, claim: Claim, *, by: UUID | None, by_module: str = "") -> None:
        """`ClaimCoding`: a claim was made, or is about to be scrubbed to be made ready."""
        await self._refresh(claim, by=by, by_module=by_module)

    async def scrub_facts(
        self, claim: Claim, lines: Sequence[ClaimLine]
    ) -> Mapping[UUID, LineCheck] | None:
        """`ClaimCoding`: each line's state for the scrub. None while the mode is off."""
        if await self.mode(claim.tenant_id) == "off":
            return None
        view = await self._claim_view(claim)
        dismissed: dict[UUID, set[str]] = {}
        for proposal in view.kept:
            if proposal.kind == "modifier" and proposal.status == "dismissed":
                dismissed.setdefault(proposal.claim_line_id, set()).add(proposal.modifier)
        wanted = {line.id for line in lines}
        return {
            line.line_id: line_check(
                line.proposals,
                narrative=line.note,
                dismissed=frozenset(dismissed.get(line.line_id, set())),
            )
            for line in view.lines
            if line.line_id in wanted
        }

    async def line_narratives(self, tenant_id: UUID, claim_id: UUID) -> dict[UUID, str]:
        """`ClaimLineNotes`: the narrative each line of the claim sends, by line id, where a
        person accepted one (or `auto` applied one)."""
        return {
            line_id: kept.text
            for line_id, kept in (await self._store.narratives(tenant_id, claim_id)).items()
        }
