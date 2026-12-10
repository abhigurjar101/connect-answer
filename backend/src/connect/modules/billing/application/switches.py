"""Billing's safety switches (wave 3, t_0103): reading them, previewing what each would
change, and switching one, written to the organization's audit log.

Each switch is off for every organization until a person switches it on. Switching one on
needs the preview's count (`previewed`), so the person saw what would change, and the
count must still be right; switching one off needs nothing. The preview only reads.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from typing import Protocol
from uuid import UUID

from connect.modules.billing.application.ports import ClaimStore, PricingStore
from connect.modules.billing.application.routing import RouteRecord
from connect.modules.billing.domain.claims import LIVE
from connect.modules.billing.domain.pricing import share_unknown
from connect.modules.billing.domain.routing import ROUTE_TEXT, route_stop_text
from connect.modules.billing.domain.switches import (
    PREVIEW_LIMIT,
    SWITCH_LABEL,
    AffectedRecord,
    BillingSwitches,
    SwitchName,
    SwitchPreview,
)
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import ConflictError, ValidationError
from connect.platform.common.time import utcnow


class SwitchReader(Protocol):
    async def switches(self, tenant_id: UUID) -> BillingSwitches | None:
        """The organization's switches, or None when it never set any (all off)."""
        ...


class SwitchStore(SwitchReader, Protocol):
    async def save_switches(self, switches: BillingSwitches) -> None: ...


class DeliveryProofs(Protocol):
    """Asked of `orders`: delivered orders whose delivery has no proof."""

    async def delivered_without_proof(self, tenant_id: UUID, *, limit: int) -> builtins.list[UUID]:
        """Newest delivery first."""
        ...


class RouteReader(Protocol):
    async def latest(self, tenant_id: UUID, claim_id: UUID) -> RouteRecord | None:
        """The claim's newest routing decision, or None."""
        ...


async def switches_of(reader: SwitchReader | None, tenant_id: UUID) -> BillingSwitches:
    """The organization's switches; with no reader or none set, all off."""
    found = await reader.switches(tenant_id) if reader is not None else None
    return found or BillingSwitches(tenant_id=tenant_id)


class BillingSwitchService:
    def __init__(
        self,
        store: SwitchStore,
        *,
        estimates: PricingStore | None = None,
        claims: ClaimStore | None = None,
        routes: RouteReader | None = None,
        proofs: DeliveryProofs | None = None,
        audit: AuditLog | None = None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._estimates = estimates
        self._claims = claims
        self._routes = routes
        self._proofs = proofs
        self._audit = audit
        self._now = now

    async def switches(self, tenant_id: UUID) -> BillingSwitches:
        return await switches_of(self._store, tenant_id)

    # ---- previews ----------------------------------------------------------------------

    async def preview(self, tenant_id: UUID, name: SwitchName) -> SwitchPreview:
        """What switching it on would change, now. Reads only."""
        if name == "deductible_unknown":
            return await self._preview_estimates(tenant_id)
        if name == "proof_before_claim":
            return await self._preview_proof(tenant_id)
        return await self._preview_routes(tenant_id)

    async def _preview_estimates(self, tenant_id: UUID) -> SwitchPreview:
        affected: list[AffectedRecord] = []
        scanned = 0
        limited = False
        if self._estimates is not None:
            found, total = await self._estimates.estimates(
                tenant_id, contact_id=None, limit=PREVIEW_LIMIT, offset=0
            )
            scanned, limited = len(found), total > len(found)
            for estimate in found:
                if estimate.result.unknown:
                    continue
                why = share_unknown(estimate.inputs, estimate.rule)
                if why:
                    affected.append(
                        AffectedRecord(
                            "share_estimate",
                            estimate.id,
                            f"Estimate of {estimate.created_at.date().isoformat()}",
                            why,
                        )
                    )
        return SwitchPreview("deductible_unknown", tuple(affected), scanned, limited)

    async def _preview_proof(self, tenant_id: UUID) -> SwitchPreview:
        affected: list[AffectedRecord] = []
        ids: list[UUID] = []
        if self._proofs is not None:
            ids = await self._proofs.delivered_without_proof(tenant_id, limit=PREVIEW_LIMIT + 1)
        for order_id in ids[:PREVIEW_LIMIT]:
            if self._claims is not None:
                claims, _total = await self._claims.claims(
                    tenant_id,
                    status=None,
                    contact_id=None,
                    order_id=order_id,
                    payer_id=None,
                    limit=50,
                    offset=0,
                )
                if any(c.status in LIVE for c in claims):
                    continue
            affected.append(
                AffectedRecord(
                    "order", order_id, "Delivered order", "The delivery has no proof yet."
                )
            )
        return SwitchPreview(
            "proof_before_claim",
            tuple(affected),
            min(len(ids), PREVIEW_LIMIT),
            len(ids) > PREVIEW_LIMIT,
        )

    async def _preview_routes(self, tenant_id: UUID) -> SwitchPreview:
        affected: list[AffectedRecord] = []
        scanned = 0
        limited = False
        if self._claims is not None and self._routes is not None:
            found, total = await self._claims.claims(
                tenant_id,
                status="ready",
                contact_id=None,
                order_id=None,
                payer_id=None,
                limit=PREVIEW_LIMIT,
                offset=0,
            )
            scanned, limited = len(found), total > len(found)
            for claim in found:
                latest = await self._routes.latest(tenant_id, claim.id)
                if latest is None or latest.outcome != "routed":
                    continue
                if not route_stop_text(latest.route):
                    continue
                label = ROUTE_TEXT.get(latest.route, latest.route)
                queued = " (already released for sending)" if claim.queued_at else ""
                affected.append(
                    AffectedRecord(
                        "billing_claim", claim.id, f"Claim {claim.number}{queued}", label
                    )
                )
        return SwitchPreview("route_enforced", tuple(affected), scanned, limited)

    # ---- switching ---------------------------------------------------------------------

    async def set(
        self, tenant_id: UUID, by: UUID, name: SwitchName, on: bool, *, previewed: int | None
    ) -> BillingSwitches:
        """Switch one on or off. On needs the preview's count, still right now."""
        before = await self.switches(tenant_id)
        was = before.on(name)
        if on and not was:
            if previewed is None:
                raise ValidationError("look at the preview of what would change first")
            preview = await self.preview(tenant_id, name)
            if len(preview.affected) != previewed:
                raise ConflictError("the records changed since the preview: look at it again")
        saved = replace(before, updated_at=self._now(), updated_by=by)
        if name == "deductible_unknown":
            saved = replace(saved, deductible_unknown=on)
        elif name == "proof_before_claim":
            saved = replace(saved, proof_before_claim=on)
        else:
            saved = replace(saved, route_enforced=on)
        await self._store.save_switches(saved)
        if self._audit is not None:
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=by,
                    action="billing.switches.switched",
                    target_type="billing_switch",
                    target_id=name,
                    detail={
                        "switch": name,
                        "label": SWITCH_LABEL[name],
                        "on": on,
                        "was": was,
                        "previewed": previewed,
                    },
                )
            )
        return saved
