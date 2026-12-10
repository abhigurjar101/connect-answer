"""The claim routing matrix: its versions, the spreadsheet import, the legacy label list, and
routing a claim when it is made ready (t_0095).

The matrix is kept by `rules` as the kind `claim_routing`, reached through the
`RoutingRules` port the host wires; billing imports no other module. An import makes a
draft; the organization's rule approver approves it through the rule sets (`rules.approve`),
never here. While no approved version with rows is current the matrix is off and a claim is
made ready and sent exactly as before.

Routing a claim (`ClaimRouter.route`) only reads and adds: it records the decision, and an
unknown, expired or conflicting route (or a manual review row) adds a route review hold and
a "Needs you" item. It never sends, never releases a hold and never clears a check.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any, Protocol
from uuid import UUID, uuid4

from connect.modules.billing.application.ports import Coverage, Orders, WorkQueue, WorkStore
from connect.modules.billing.domain.claim_work import ClaimHold
from connect.modules.billing.domain.claims import Claim
from connect.modules.billing.domain.routing import (
    STARTER_LABELS,
    RouteDecision,
    RouteFacts,
    RouteLabel,
    RouteRow,
    RoutingPreview,
    clean_label,
    confirmed_routes,
    decide,
    idempotency_key,
    label_key,
    preview,
    read_rows,
    required_fields,
    row_data,
    rows_of,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow


@dataclass(frozen=True, slots=True)
class MatrixVersion:
    """One version of the routing matrix as `rules` keeps it."""

    id: UUID
    version: int
    state: str
    """draft, approved or retired."""
    body: Mapping[str, Any]
    created_at: datetime
    effective_from: date | None = None
    approved_at: datetime | None = None
    note: str = ""

    @property
    def rows(self) -> tuple[RouteRow, ...]:
        return rows_of(self.body)


class RoutingRules(Protocol):
    async def current(self, tenant_id: UUID, day: date) -> MatrixVersion | None:
        """The approved version current on the day, or None."""
        ...

    async def versions(self, tenant_id: UUID) -> builtins.list[MatrixVersion]:
        """Every version, drafts too, newest first."""
        ...

    async def draft(
        self,
        tenant_id: UUID,
        by: UUID,
        body: Mapping[str, Any],
        *,
        effective_from: date | None,
        note: str,
    ) -> MatrixVersion:
        """A new draft of the matrix, for the organization's approver."""
        ...


@dataclass(frozen=True, slots=True)
class RouteRecord:
    """One routing decision for a claim. Only added."""

    id: UUID
    tenant_id: UUID
    claim_id: UUID
    decided_at: datetime
    outcome: str
    route: str = ""
    rule_set_id: UUID | None = None
    rule_version: int | None = None
    row_keys: tuple[str, ...] = ()
    reason: str = ""
    facts: Mapping[str, str] = field(default_factory=dict[str, str])
    by_user: UUID | None = None
    by_module: str = ""
    required_fields: tuple[str, ...] = ()
    """What the route needs filled before the claim goes out that way (wave 3)."""
    authorization_ref: str = ""
    """The claim's authorization numbers, as its lines carry them."""
    idempotency_key: str = ""
    """Stable per claim, route and matrix version: sending again is another attempt."""


@dataclass(frozen=True, slots=True)
class RouteSend:
    """A claim sent by its route (wave 3): one per idempotency key, with each attempt and the
    payer's acknowledgement."""

    id: UUID
    tenant_id: UUID
    claim_id: UUID
    route_id: UUID
    route: str
    idempotency_key: str
    how: str
    first_at: datetime
    last_at: datetime
    attempts: int = 1
    required_fields: tuple[str, ...] = ()
    authorization_ref: str = ""
    acknowledgement: str = ""
    """accepted, rejected, or empty while none came."""
    acknowledgement_note: str = ""
    acknowledged_at: datetime | None = None
    by_user: UUID | None = None

    @property
    def retries(self) -> int:
        return max(0, self.attempts - 1)


class RouteStore(Protocol):
    async def labels(self, tenant_id: UUID) -> builtins.list[RouteLabel]: ...

    async def get_label(self, tenant_id: UUID, label_id: UUID) -> RouteLabel | None: ...

    async def add_label(self, label: RouteLabel) -> None:
        """Raises `ConflictError` for a label already in the list."""
        ...

    async def save_label(self, label: RouteLabel) -> None: ...

    async def add_decision(self, record: RouteRecord) -> None: ...

    async def decisions(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[RouteRecord]:
        """Newest first."""
        ...

    async def send_of(self, tenant_id: UUID, key: str) -> RouteSend | None: ...

    async def save_send(self, send: RouteSend) -> None:
        """Added, or changed when its id is kept."""
        ...

    async def sends(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[RouteSend]:
        """Newest first."""
        ...


class RoutingService:
    def __init__(
        self,
        rules: RoutingRules,
        store: RouteStore,
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._rules = rules
        self._store = store
        self._now = now
        self._new_id = new_id

    def today(self) -> date:
        return self._now().date()

    async def current(self, tenant_id: UUID, day: date | None = None) -> MatrixVersion | None:
        return await self._rules.current(tenant_id, day or self.today())

    async def current_rows(self, tenant_id: UUID, day: date) -> tuple[RouteRow, ...]:
        found = await self._rules.current(tenant_id, day)
        return found.rows if found is not None else ()

    async def versions(self, tenant_id: UUID) -> list[MatrixVersion]:
        return await self._rules.versions(tenant_id)

    async def _base_rows(self, tenant_id: UUID) -> tuple[RouteRow, ...]:
        """What an import merges into: the newest draft, else the current approved one."""
        versions = await self._rules.versions(tenant_id)
        drafts = [v for v in versions if v.state == "draft"]
        if drafts:
            return max(drafts, key=lambda v: v.version).rows
        current = await self._rules.current(tenant_id, self.today())
        return current.rows if current is not None else ()

    async def preview(self, tenant_id: UUID, text: str, *, merge: bool) -> RoutingPreview:
        """What a spreadsheet would save as the next draft, row by row, and what changes."""
        labels = confirmed_routes(await self._store.labels(tenant_id))
        read, errors = read_rows(text, labels)
        return preview(read, errors, await self._base_rows(tenant_id), merge=merge)

    async def import_rows(
        self,
        tenant_id: UUID,
        by: UUID,
        text: str,
        *,
        merge: bool,
        effective_from: date | None = None,
        note: str = "",
    ) -> MatrixVersion:
        """The spreadsheet saved as a new draft of the matrix; nothing is saved while a row
        has a problem. The draft applies only once the organization's approver approves it."""
        found = await self.preview(tenant_id, text, merge=merge)
        if found.errors:
            first = found.errors[0]
            where = f"row {first.row}: " if first.row else ""
            raise ValidationError(
                f"{len(found.errors)} row(s) have problems; {where}{first.problem}"
            )
        if not found.rows:
            raise ValidationError("the file has no rows")
        return await self._rules.draft(
            tenant_id,
            by,
            {"rows": [row_data(r) for r in found.rows]},
            effective_from=effective_from,
            note=" ".join(note.split())[:500] or "Imported from a spreadsheet",
        )

    async def save_rows(
        self,
        tenant_id: UUID,
        by: UUID,
        rows: Sequence[RouteRow],
        *,
        effective_from: date | None = None,
        note: str = "",
    ) -> MatrixVersion:
        """Rows typed on the screen saved as a new draft of the matrix."""
        return await self._rules.draft(
            tenant_id,
            by,
            {"rows": [row_data(r) for r in rows]},
            effective_from=effective_from,
            note=" ".join(note.split())[:500],
        )

    # ---- the legacy labels -------------------------------------------------------------------

    async def labels(self, tenant_id: UUID) -> list[RouteLabel]:
        """The label list. The starter labels are listed unmapped until a person maps them;
        they are saved only when someone does."""
        found = await self._store.labels(tenant_id)
        keys = {label.key for label in found}
        now = self._now()
        for text in STARTER_LABELS:
            if label_key(text) not in keys:
                found.append(
                    RouteLabel(
                        id=UUID(int=0),
                        tenant_id=tenant_id,
                        label=text,
                        created_at=now,
                        updated_at=now,
                    )
                )
        return sorted(found, key=lambda label: label.key)

    async def save_label(
        self, tenant_id: UUID, by: UUID, label: RouteLabel, *, label_id: UUID | None = None
    ) -> RouteLabel:
        """A label added, or changed when `label_id` names one. Confirming it records who and
        when; changing a confirmed label's route makes it unconfirmed again unless it is
        confirmed in the same change."""
        now = self._now()
        if label_id is None:
            cleaned = clean_label(
                replace(
                    label,
                    id=self._new_id(),
                    tenant_id=tenant_id,
                    created_at=now,
                    updated_at=now,
                    updated_by=by,
                    confirmed_at=now if label.confirmed else None,
                    confirmed_by=by if label.confirmed else None,
                )
            )
            if any(o.key == cleaned.key for o in await self._store.labels(tenant_id)):
                raise ConflictError("that label is already in the list")
            await self._store.add_label(cleaned)
            return cleaned
        before = await self._store.get_label(tenant_id, label_id)
        if before is None or before.tenant_id != tenant_id:
            raise NotFoundError("that label is not in the list")
        confirmed = label.confirmed
        newly = confirmed and (not before.confirmed or before.route != label.route)
        cleaned = clean_label(
            replace(
                label,
                id=before.id,
                tenant_id=tenant_id,
                label=before.label,
                created_at=before.created_at,
                updated_at=now,
                updated_by=by,
                confirmed=confirmed,
                confirmed_at=(now if newly else before.confirmed_at) if confirmed else None,
                confirmed_by=(by if newly else before.confirmed_by) if confirmed else None,
            )
        )
        await self._store.save_label(cleaned)
        return cleaned

    async def decisions(self, tenant_id: UUID, claim_id: UUID) -> list[RouteRecord]:
        return await self._store.decisions(tenant_id, claim_id)

    async def sends(self, tenant_id: UUID, claim_id: UUID) -> list[RouteSend]:
        return await self._store.sends(tenant_id, claim_id)


class ClaimRouter:
    """Routes a claim made ready, when the matrix is on. Wired into `ClaimService`."""

    def __init__(
        self,
        routing: RoutingService,
        store: RouteStore,
        holds: WorkStore,
        *,
        coverage: Coverage | None = None,
        orders: Orders | None = None,
        work: WorkQueue | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._routing = routing
        self._store = store
        self._holds = holds
        self._coverage = coverage
        self._orders = orders
        self._work = work
        self._now = now
        self._new_id = new_id

    async def facts(self, claim: Claim, day: date) -> RouteFacts:
        plan = group = ""
        if self._coverage is not None and claim.policy_id is not None:
            policy = await self._coverage.policy(claim.tenant_id, claim.policy_id)
            if policy is not None:
                plan, group = policy.plan_number, policy.group_number
        order_type = ""
        if self._orders is not None:
            order = await self._orders.order(claim.tenant_id, claim.order_id)
            order_type = order.order_type if order is not None else ""
        return RouteFacts(
            day=day,
            payer_id=claim.payer_id,
            plan=plan,
            group=group,
            branch_id=str(claim.billing_branch_id) if claim.billing_branch_id else "",
            order_type=order_type,
        )

    async def route(
        self,
        claim: Claim,
        day: date,
        *,
        by: UUID | None = None,
        by_module: str = "",
        authorization: str = "",
    ) -> RouteDecision:
        """The claim's route on its date of service. The matrix off: nothing is recorded and
        nothing changes."""
        current = await self._routing.current(claim.tenant_id, self._now().date())
        rows = current.rows if current is not None else ()
        if not rows:
            return RouteDecision("off", reason="the routing matrix is off")
        facts = await self.facts(claim, day)
        decision = replace(
            decide(rows, facts),
            rule_set_id=current.id if current is not None else None,
            rule_version=current.version if current is not None else None,
        )
        await self._store.add_decision(
            RouteRecord(
                id=self._new_id(),
                tenant_id=claim.tenant_id,
                claim_id=claim.id,
                decided_at=self._now(),
                outcome=decision.outcome,
                route=decision.route or "",
                rule_set_id=decision.rule_set_id,
                rule_version=decision.rule_version,
                row_keys=tuple(r.key for r in decision.rows),
                reason=decision.reason[:500],
                facts=facts.data(),
                by_user=by,
                by_module=by_module,
                required_fields=(
                    required_fields(
                        decision.route, next((r.destination for r in decision.rows), "")
                    )
                    if decision.route
                    else ()
                ),
                authorization_ref=" ".join(authorization.split())[:200],
                idempotency_key=(
                    idempotency_key(
                        claim.id, decision.route, decision.rule_set_id, decision.rule_version
                    )
                    if decision.outcome == "routed" and decision.route
                    else ""
                ),
            )
        )
        if decision.needs_review:
            await self._hold(claim, decision)
        return decision

    async def _hold(self, claim: Claim, decision: RouteDecision) -> None:
        holds = await self._holds.holds(claim.tenant_id, claim.id)
        if any(h.active and h.kind == "route_review" for h in holds):
            return
        reason = f"{decision.label}: {decision.reason}"[:500]
        await self._holds.add_hold(
            ClaimHold(
                id=self._new_id(),
                tenant_id=claim.tenant_id,
                claim_id=claim.id,
                kind="route_review",
                reason=reason,
                placed_at=self._now(),
                placed_by=None,
                by_module="billing",
            )
        )
        if self._work is not None:
            await self._work.raise_item(
                claim.tenant_id,
                kind="billing_claim_route_review",
                record_type="billing_claim",
                record_id=claim.id,
                summary=f"Claim {claim.number}: review its route ({decision.label.lower()})",
                details={
                    "outcome": decision.outcome,
                    "route": decision.route or "",
                    "reason": decision.reason[:300],
                },
            )

    # ---- the route driving the send (wave 3) -------------------------------------------

    async def latest(self, tenant_id: UUID, claim_id: UUID) -> RouteRecord | None:
        found = await self._store.decisions(tenant_id, claim_id)
        return found[0] if found else None

    async def sent(self, claim: Claim, how: str, *, by: UUID | None) -> RouteSend | None:
        """The claim sent (or released for sending) while its newest decision routes it: the
        transmission by its idempotency key, one more attempt when it was sent before. With
        no routed decision nothing is kept."""
        latest = await self.latest(claim.tenant_id, claim.id)
        if latest is None or latest.outcome != "routed" or not latest.idempotency_key:
            return None
        now = self._now()
        before = await self._store.send_of(claim.tenant_id, latest.idempotency_key)
        if before is not None:
            saved = replace(before, attempts=before.attempts + 1, last_at=now, how=how, by_user=by)
        else:
            saved = RouteSend(
                id=self._new_id(),
                tenant_id=claim.tenant_id,
                claim_id=claim.id,
                route_id=latest.id,
                route=latest.route,
                idempotency_key=latest.idempotency_key,
                how=how,
                first_at=now,
                last_at=now,
                required_fields=latest.required_fields,
                authorization_ref=latest.authorization_ref,
                by_user=by,
            )
        await self._store.save_send(saved)
        return saved

    async def answered(self, claim: Claim, state: str, note: str) -> RouteSend | None:
        """The payer's acknowledgement (accepted or rejected) on the newest transmission."""
        found = await self._store.sends(claim.tenant_id, claim.id)
        if not found or state not in ("accepted", "rejected"):
            return None
        saved = replace(
            found[0],
            acknowledgement=state,
            acknowledgement_note=" ".join(note.split())[:500],
            acknowledged_at=self._now(),
        )
        await self._store.save_send(saved)
        return saved
