"""Order entry use cases (wave 3, builder H1): the organization's order entry switches with
their preview, an order's clinical reviews and supplier disclosures, and linking the
payer's contract to an order.

The switches change existing behavior, so each is off for every organization. Switching
one on is saved only after a preview of what it would change, and every change is written
to the audit log. Who may do it is decided before the call, by the route's permission
(the organization's rule approver for the switches).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid4

from connect.modules.orders.application.entry_ports import EntryHost, EntryStore
from connect.modules.orders.application.service import OrderService
from connect.modules.orders.domain.entry import (
    DISCLOSURES,
    STARTER_REVIEWED,
    Attestation,
    AttestationKind,
    EntrySwitches,
    SwitchPreview,
    clean_attestation,
    clean_switches,
    needs_value_approval,
)
from connect.modules.orders.domain.orders import Order
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

PREVIEW_LIMIT = 500
"""The most open orders a preview reads."""


class OrderEntryService:
    def __init__(
        self,
        orders: OrderService,
        store: EntryStore,
        *,
        host: EntryHost | None = None,
        audit: AuditLog | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._orders = orders
        self._store = store
        self._host = host
        self._audit = audit
        self._now = now
        self._new_id = new_id

    # ---- the switches ---------------------------------------------------------------------

    async def switches(self, tenant_id: UUID) -> EntrySwitches:
        return await self._store.switches(tenant_id)

    async def preview(self, tenant_id: UUID, proposed: EntrySwitches) -> SwitchPreview:
        """What switching on would change, read from the open orders. Nothing is changed:
        each switch acts only on orders made after it is on."""
        cleaned = clean_switches(replace(proposed, tenant_id=tenant_id))
        current = await self._store.switches(tenant_id)
        orders = [
            o
            for o in await self._orders.not_cancelled(tenant_id)
            if not o.closed and not o.deleted_at
        ][:PREVIEW_LIMIT]
        refused: list[str] = []
        pending: list[str] = []
        for order in orders:
            if (
                cleaned.intake_validation
                and not current.intake_validation
                and order.source != "person"
                and order.source != "legacy"
                and await self._orders.entry_refusal(order)
            ):
                refused.append(order.number)
            if (
                cleaned.value_approval
                and not order.approval
                and needs_value_approval(order, cleaned)
            ):
                pending.append(order.number)
        notes: list[str] = []
        if cleaned.intake_validation and not current.intake_validation:
            notes.append(
                f"{len(refused)} open order(s) made by Intake or another employee have a type, "
                "branch or rental/purchase not on your lists: new orders like them would be "
                "refused and go to a person."
            )
        if cleaned.value_approval:
            notes.append(
                f"{len(pending)} open order(s) are at or above the amount: new orders like them, "
                "Intake's included, would wait for a manager's approval. Open orders are not "
                "changed."
            )
        return SwitchPreview(tuple(refused), tuple(pending), len(orders), tuple(notes))

    async def save(
        self, tenant_id: UUID, by: UUID, proposed: EntrySwitches, *, previewed: int | None
    ) -> EntrySwitches:
        """Save the switches. Switching one on needs the preview first (`previewed`: how many
        orders the preview showed). The change is audited."""
        cleaned = clean_switches(replace(proposed, tenant_id=tenant_id))
        before = await self._store.switches(tenant_id)
        turning_on = (cleaned.intake_validation and not before.intake_validation) or (
            cleaned.value_approval
            and (not before.value_approval or cleaned.approval_cents != before.approval_cents)
        )
        if turning_on and previewed is None:
            raise ValidationError("preview first: a switch is saved on only after its preview")
        saved = replace(cleaned, updated_at=self._now(), updated_by=by)
        await self._store.save_switches(saved)
        if self._audit is not None:
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=by,
                    action="orders.entry_switches_changed",
                    target_type="orders_entry_switches",
                    target_id=str(tenant_id),
                    detail={
                        "intake_validation": saved.intake_validation,
                        "value_approval": saved.value_approval,
                        "approval_cents": saved.approval_cents,
                        "was_intake_validation": before.intake_validation,
                        "was_value_approval": before.value_approval,
                        "previewed": previewed,
                    },
                )
            )
        return saved

    # ---- clinical reviews and disclosures --------------------------------------------------

    async def _order(self, tenant_id: UUID, order_id: UUID) -> Order:
        return await self._orders.existing(tenant_id, order_id)

    async def attestations(self, tenant_id: UUID, order_id: UUID) -> list[Attestation]:
        await self._order(tenant_id, order_id)
        return await self._store.attestations(tenant_id, order_id)

    async def attest(
        self,
        tenant_id: UUID,
        order_id: UUID,
        by: UUID,
        kind: AttestationKind,
        *,
        code: str = "",
        note: str = "",
    ) -> Attestation:
        """Record a clinical review (the first, or the second by another person) or a
        disclosure given. A closed order's are read only."""
        order = await self._order(tenant_id, order_id)
        if order.closed:
            raise ConflictError("the order is closed: its reviews and disclosures are read only")
        kept = await self._store.attestations(tenant_id, order_id)
        cleaned, text = clean_attestation(kind, code, note, kept, by)
        attestation = Attestation(
            id=self._new_id(),
            tenant_id=tenant_id,
            order_id=order_id,
            kind=kind,
            code=cleaned,
            by=by,
            at=self._now(),
            note=text,
        )
        await self._store.add_attestation(attestation)
        return attestation

    async def withdraw(
        self, tenant_id: UUID, order_id: UUID, attestation_id: UUID, by: UUID
    ) -> list[Attestation]:
        """Take back a review or disclosure recorded by mistake; it stays, marked withdrawn."""
        order = await self._order(tenant_id, order_id)
        if order.closed:
            raise ConflictError("the order is closed: its reviews and disclosures are read only")
        kept = await self._store.attestations(tenant_id, order_id)
        if not any(a.id == attestation_id and a.live for a in kept):
            raise NotFoundError("that review or disclosure is not on this order")
        await self._store.withdraw(tenant_id, attestation_id, by, self._now())
        return await self._store.attestations(tenant_id, order_id)

    @staticmethod
    def disclosures() -> dict[str, str]:
        """The starter disclosures (a draft, "needs your review")."""
        return dict(DISCLOSURES)

    @staticmethod
    def starter_reviewed() -> bool:
        return STARTER_REVIEWED

    # ---- the contract ---------------------------------------------------------------------

    async def contract_candidate(self, tenant_id: UUID, order_id: UUID) -> tuple[UUID, str] | None:
        order = await self._order(tenant_id, order_id)
        if self._host is None or order.self_pay:
            return None
        return await self._host.contract_in_force(order, self._now().date())

    async def link_contract(
        self, tenant_id: UUID, order_id: UUID, by: UUID, contract_id: UUID | None
    ) -> Order:
        """Link the payer's contract in force to the order (or unlink it with None). Only
        the contract in force with the order's primary payer may be linked; a claim made
        from the order afterwards carries it (C0126)."""
        order = await self._order(tenant_id, order_id)
        if order.closed:
            raise ConflictError("a completed or cancelled order is changed only after reopening")
        if contract_id is not None:
            found = await self.contract_candidate(tenant_id, order_id)
            if found is None or found[0] != contract_id:
                raise ValidationError("link the contract in force with the order's payer")
        return await self._orders.set_contract(tenant_id, by, order_id, contract_id)
