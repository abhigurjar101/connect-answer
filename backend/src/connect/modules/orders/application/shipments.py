"""An order's shipments: rates, a label from a carrier (out to the contact, or a return
label back to one of the client's locations), an order sent to a fulfilment partner and
cancelled there, voiding, tracking, proof of delivery, and the shipping defaults of each
order type.

The carrier and the partner are reached through the `Shipper` and `Fulfilment` ports of
`connect.integrations.ports`, in a worker thread (D28); with none connected the answer is
"not connected". A label is kept as a document through the `LabelFiles` port. A shipment's
status moves only by `SHIPMENT_MOVES`, with a history line; an outbound shipment delivered
marks the order's delivery (consuming its stock) through `DeliveryService`; an inbound one
coming back does not. A shipment that needs a person (a backorder or a hold at the partner,
a carrier's exception) raises a "Needs you" item through `ShipmentQueue`. Cancelling at
the partner is a person's step with a reason; a partner's refusal is kept on the shipment
and in its history, plainly, and nothing else changes. No health detail is sent out: the
partner gets the order number, the address and the item codes and quantities.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from connect.integrations.ports import (
    Fulfilment,
    FulfilmentLine,
    FulfilmentOrder,
    FulfilmentStatus,
    NotConnected,
    OutsideSystemError,
    Parcel,
    ShipAddress,
    Shipper,
    ShipRate,
)
from connect.modules.orders.application.delivery import DeliveryService
from connect.modules.orders.application.ports import (
    LabelFiles,
    OrderStore,
    PaperDocuments,
    Schedule,
    ShipFrom,
    ShipmentQueue,
    ShipmentStore,
    ShippingDefaultsStore,
)
from connect.modules.orders.domain.delivery import Delivery, DeliveryMethod
from connect.modules.orders.domain.orders import Order
from connect.modules.orders.domain.shipments import (
    CANCELLABLE,
    LIVE,
    MAX_TRACK_FAILURES,
    Direction,
    Package,
    Shipment,
    ShipmentMove,
    ShipmentStatus,
    ShippingDefaults,
    ShipTo,
    Signature,
    check_defaults,
    check_packages,
    check_ship_to,
    check_shipment_move,
    defaults_for,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

TRACK_EVERY = timedelta(hours=1)
_PARTNER: dict[str, ShipmentStatus] = {
    "accepted": "sent_to_partner",
    "backordered": "exception",
    "on_hold": "exception",
    "shipped": "in_transit",
    "delivered": "delivered",
    "cancelled": "cancelled",
}
_PARTNER_WORDS = {
    "backordered": "Backordered at the partner",
    "on_hold": "On hold at the partner",
}


@dataclass(frozen=True, slots=True)
class CancelOutcome:
    shipment: Shipment
    cancelled: bool
    refusal: str = ""
    """The partner's words when it would not cancel."""


def _address(to: ShipTo) -> ShipAddress:
    return ShipAddress(
        name=to.name,
        line1=to.line1,
        line2=to.line2,
        city=to.city,
        state=to.state,
        postal_code=to.postal_code,
        country=to.country,
        phone=to.phone,
    )


def _parcels(packages: tuple[Package, ...]) -> list[Parcel]:
    return [
        Parcel(p.weight_grams, p.length_mm, p.width_mm, p.height_mm, p.declared_cents)
        for p in packages
    ]


class ShipmentService:
    def __init__(
        self,
        store: ShipmentStore,
        orders: OrderStore,
        deliveries: DeliveryService,
        *,
        shipper: Shipper | None = None,
        fulfilment: Fulfilment | None = None,
        labels: LabelFiles | None = None,
        ship_from: ShipFrom | None = None,
        documents: PaperDocuments | None = None,
        schedule: Schedule | None = None,
        defaults: ShippingDefaultsStore | None = None,
        queue: ShipmentQueue | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._orders = orders
        self._deliveries = deliveries
        self._shipper = shipper
        self._fulfilment = fulfilment
        self._labels = labels
        self._ship_from = ship_from
        self._documents = documents
        self._schedule = schedule
        self._defaults = defaults
        self._queue = queue
        self._now = now
        self._new_id = new_id

    async def _order(self, tenant_id: UUID, order_id: UUID) -> Order:
        found = await self._orders.get(tenant_id, order_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that order is not in your records")
        return found

    async def _open_order(
        self, tenant_id: UUID, order_id: UUID, direction: Direction = "outbound"
    ) -> Order:
        order = await self._order(tenant_id, order_id)
        if order.status == "cancelled":
            raise ConflictError("a cancelled order is not shipped")
        if direction == "outbound":
            delivery = await self._deliveries.delivery(tenant_id, order_id)
            if delivery is not None and delivery.status == "delivered":
                raise ConflictError("the order is already delivered")
        if await self._store.live_for_order(tenant_id, order_id) is not None:
            raise ConflictError("the order already has a shipment on its way: void it first")
        return order

    def _carrier(self) -> Shipper:
        if self._shipper is None:
            raise NotConnected("no carrier is connected yet")
        return self._shipper

    def _partner(self) -> Fulfilment:
        if self._fulfilment is None:
            raise NotConnected("no fulfilment partner is connected yet")
        return self._fulfilment

    async def _from(self, tenant_id: UUID, branch_id: UUID | None = None) -> ShipAddress:
        found = await self._ship_from.address(tenant_id, branch_id) if self._ship_from else None
        if found is None:
            if branch_id is not None:
                raise ValidationError("give that branch a whole address to ship from")
            raise ValidationError("give the organization's default branch an address to ship from")
        return found

    async def _ends(
        self, tenant_id: UUID, to: ShipTo, direction: Direction, branch_id: UUID | None
    ) -> tuple[ShipAddress, ShipAddress]:
        """(from, to) as the carrier sees them: an inbound label goes from the contact to
        the client's location."""
        ours = await self._from(tenant_id, branch_id)
        theirs = _address(check_ship_to(to))
        return (theirs, ours) if direction == "inbound" else (ours, theirs)

    async def shipment(self, tenant_id: UUID, shipment_id: UUID) -> Shipment:
        found = await self._store.get(tenant_id, shipment_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("shipment not found")
        return found

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> list[Shipment]:
        await self._order(tenant_id, order_id)
        return await self._store.of_order(tenant_id, order_id)

    async def history(self, tenant_id: UUID, shipment_id: UUID) -> list[ShipmentMove]:
        await self.shipment(tenant_id, shipment_id)
        return await self._store.moves(tenant_id, shipment_id)

    async def rates(
        self,
        tenant_id: UUID,
        order_id: UUID,
        ship_to: ShipTo,
        packages: tuple[Package, ...],
        *,
        direction: Direction = "outbound",
        ship_from_branch_id: UUID | None = None,
    ) -> list[ShipRate]:
        await self._order(tenant_id, order_id)
        carrier = self._carrier()
        start, end = await self._ends(tenant_id, ship_to, direction, ship_from_branch_id)
        found = await asyncio.to_thread(
            carrier.rates,
            ship_from=start,
            ship_to=end,
            parcels=_parcels(check_packages(packages)),
        )
        return sorted(found, key=lambda r: r.amount_cents)

    async def _record(
        self,
        shipment: Shipment,
        before: ShipmentStatus | None,
        *,
        by: UUID | None,
        by_module: str = "",
        detail: str = "",
    ) -> None:
        await self._store.add_move(
            ShipmentMove(
                id=self._new_id(),
                tenant_id=shipment.tenant_id,
                shipment_id=shipment.id,
                at=self._now(),
                from_status=before,
                to_status=shipment.status,
                detail=detail[:500],
                by_user=by,
                by_module=by_module,
            )
        )

    async def create_label(
        self,
        tenant_id: UUID,
        order_id: UUID,
        *,
        carrier: str,
        service: str,
        ship_to: ShipTo,
        packages: tuple[Package, ...],
        by: UUID,
        signature: Signature = "none",
        direction: Direction = "outbound",
        ship_from_branch_id: UUID | None = None,
    ) -> Shipment:
        """Buy a label from the carrier; it is kept as a document on the order. An outbound
        label is how the order will be delivered. An inbound one is a return label: the
        contact sends the equipment back to the client's location, and the order's
        delivery is left as it is."""
        order = await self._open_order(tenant_id, order_id, direction)
        shipper = self._carrier()
        to = check_ship_to(ship_to)
        boxes = check_packages(packages)
        start, end = await self._ends(tenant_id, to, direction, ship_from_branch_id)
        shipment_id = self._new_id()
        inbound = direction == "inbound"
        label = await asyncio.to_thread(
            shipper.create_label,
            ship_from=start,
            ship_to=end,
            parcels=_parcels(boxes),
            carrier=carrier,
            service=service,
            reference=order.number,
            idempotency_key=f"shipment:{shipment_id}",
            signature=signature,
            return_label=inbound,
        )
        document_id = None
        if self._labels is not None:
            what = "Return label" if inbound else "Shipping label"
            document_id = await self._labels.keep(
                tenant_id,
                order_id,
                f"{what} {label.tracking_number}",
                label.label_pdf,
                by=by,
            )
        now = self._now()
        shipment = Shipment(
            id=shipment_id,
            tenant_id=tenant_id,
            order_id=order_id,
            via="carrier",
            status="label_created",
            ship_to=to,
            packages=boxes,
            carrier=label.carrier,
            service=label.service,
            tracking_number=label.tracking_number,
            rate_cents=label.amount_cents,
            label_document_id=document_id,
            created_at=now,
            updated_at=now,
            created_by=by,
            direction=direction,
            signature=signature,
            ship_from_branch_id=ship_from_branch_id,
        )
        await self._store.add(shipment)
        await self._record(shipment, None, by=by, detail="Return label" if inbound else "")
        if not inbound:
            await self._deliveries.plan(
                tenant_id, order_id, "shipment", by=by, shipment_id=shipment.id
            )
        return shipment

    async def add_tracking(
        self,
        tenant_id: UUID,
        order_id: UUID,
        *,
        carrier: str,
        tracking_number: str,
        ship_to: ShipTo,
        by: UUID,
        service: str = "",
    ) -> Shipment:
        """A parcel shipped outside the app (a label bought elsewhere, a courier) entered by
        hand with its carrier and tracking number. It is on its way: the tracking job asks
        the carrier about it like any other, and it is how the order will be delivered."""
        carrier_name = " ".join(carrier.split())
        number = "".join(tracking_number.split()).upper()
        if not 2 <= len(carrier_name) <= 40:
            raise ValidationError("name the carrier")
        if not 4 <= len(number) <= 40 or not number.isalnum():
            raise ValidationError("a tracking number is 4 to 40 letters and digits")
        await self._open_order(tenant_id, order_id)
        to = check_ship_to(ship_to)
        now = self._now()
        shipment = Shipment(
            id=self._new_id(),
            tenant_id=tenant_id,
            order_id=order_id,
            via="carrier",
            status="in_transit",
            ship_to=to,
            packages=(),
            carrier=carrier_name,
            service=" ".join(service.split())[:60],
            tracking_number=number,
            detail="Tracking number added by hand",
            created_at=now,
            updated_at=now,
            created_by=by,
        )
        await self._store.add(shipment)
        await self._record(shipment, None, by=by, detail=shipment.detail)
        await self._deliveries.plan(tenant_id, order_id, "shipment", by=by, shipment_id=shipment.id)
        return shipment

    async def send_to_partner(
        self,
        tenant_id: UUID,
        order_id: UUID,
        *,
        ship_to: ShipTo,
        by: UUID | None,
    ) -> Shipment:
        """The order goes to the fulfilment partner, who ships it."""
        partner = self._partner()
        order = await self._open_order(tenant_id, order_id)
        if not order.items:
            raise ValidationError("the order has no items to send")
        to = check_ship_to(ship_to)
        shipment_id = self._new_id()
        answer = await asyncio.to_thread(
            partner.submit,
            FulfilmentOrder(
                reference=order.number,
                ship_to=_address(to),
                lines=tuple(FulfilmentLine(i.code, i.quantity) for i in order.items),
            ),
            idempotency_key=f"shipment:{shipment_id}",
        )
        if answer.state == "rejected":
            raise ConflictError(f"the partner refused the order: {answer.detail or 'no reason'}")
        now = self._now()
        detail = answer.detail or _PARTNER_WORDS.get(answer.state, "")
        shipment = Shipment(
            id=shipment_id,
            tenant_id=tenant_id,
            order_id=order_id,
            via="partner",
            status=_PARTNER.get(answer.state, "sent_to_partner"),
            ship_to=to,
            packages=(),
            partner_ref=answer.partner_ref,
            carrier=answer.carrier,
            tracking_number=answer.tracking_number,
            detail=detail,
            created_at=now,
            updated_at=now,
            created_by=by,
        )
        await self._store.add(shipment)
        await self._record(shipment, None, by=by, detail=detail)
        await self._deliveries.plan(tenant_id, order_id, "shipment", by=by, shipment_id=shipment.id)
        if shipment.status == "exception":
            await self._needs_person(shipment, detail)
        return shipment

    async def cancel_at_partner(
        self, tenant_id: UUID, shipment_id: UUID, *, reason: str, by: UUID | None
    ) -> CancelOutcome:
        """A person asks the partner to cancel an order it has not shipped. When the
        partner cancels, the shipment is cancelled with the reason in its history; when it
        refuses, the shipment stays as it is and the refusal is kept, in plain words."""
        why = " ".join(reason.split())
        if len(why) < 3:
            raise ValidationError("say why the order is cancelled at the partner")
        found = await self._locked(tenant_id, shipment_id)
        if found.via != "partner":
            raise ConflictError("only an order sent to the fulfilment partner is cancelled there")
        if found.status not in CANCELLABLE:
            raise ConflictError(f"a shipment that is {found.status} cannot be cancelled")
        answer = await asyncio.to_thread(
            self._partner().cancel, partner_ref=found.partner_ref, reason=why[:300]
        )
        now = self._now()
        if answer.state == "cancelled":
            check_shipment_move(found.status, "cancelled")
            cancelled = replace(
                found, status="cancelled", updated_at=now, detail=f"Cancelled: {why}"[:500]
            )
            await self._store.save(cancelled)
            await self._record(cancelled, found.status, by=by, detail=f"Cancelled: {why}")
            return CancelOutcome(cancelled, True)
        refusal = answer.detail or f"the partner says the order is {answer.state}"
        kept = replace(found, updated_at=now, detail=f"The partner would not cancel: {refusal}")
        await self._store.save(kept)
        await self._record(kept, found.status, by=by, detail=kept.detail)
        return CancelOutcome(kept, False, refusal)

    async def void(self, tenant_id: UUID, shipment_id: UUID, *, by: UUID | None) -> Shipment:
        """A label not scanned yet is voided at the carrier and kept, marked voided."""
        found = await self._locked(tenant_id, shipment_id)
        if found.via != "carrier":
            raise ConflictError("only a carrier's label is voided")
        check_shipment_move(found.status, "voided")
        if not await asyncio.to_thread(
            self._carrier().void, carrier=found.carrier, tracking_number=found.tracking_number
        ):
            raise ConflictError("the carrier would not void the label: it was already scanned")
        voided = replace(found, status="voided", updated_at=self._now())
        await self._store.save(voided)
        await self._record(voided, found.status, by=by)
        return voided

    async def _locked(self, tenant_id: UUID, shipment_id: UUID) -> Shipment:
        found = await self._store.lock(tenant_id, shipment_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("shipment not found")
        return found

    async def _needs_person(self, shipment: Shipment, detail: str) -> None:
        if self._queue is None:
            return
        what = "Return" if shipment.direction == "inbound" else "Shipment"
        summary = f"{what} needs attention: {detail or 'the carrier reported a problem'}"
        await self._queue.raise_exception(shipment.tenant_id, shipment, summary[:300])

    async def refresh(
        self, tenant_id: UUID, shipment_id: UUID, *, by: UUID | None = None, by_module: str = ""
    ) -> Shipment:
        """Ask the carrier or the partner where it is, and move it on. An outbound shipment
        delivered marks the order's delivery; one that needs a person raises an item."""
        found = await self._locked(tenant_id, shipment_id)
        if found.status not in LIVE:
            return found
        now = self._now()
        try:
            if found.via == "partner":
                answer: FulfilmentStatus = await asyncio.to_thread(
                    self._partner().status, partner_ref=found.partner_ref
                )
                to = _PARTNER.get(answer.state, found.status)
                changes = {
                    "carrier": answer.carrier or found.carrier,
                    "tracking_number": answer.tracking_number or found.tracking_number,
                    "detail": answer.detail or _PARTNER_WORDS.get(answer.state, ""),
                }
                delivered_at, signed_by = (now if to == "delivered" else None), ""
            else:
                tracking = await asyncio.to_thread(
                    self._carrier().track,
                    carrier=found.carrier,
                    tracking_number=found.tracking_number,
                )
                to = tracking.status if tracking.status != "label_created" else found.status
                last = tracking.events[-1] if tracking.events else None
                changes = {"detail": last.detail} if last is not None and last.detail else {}
                delivered_at, signed_by = tracking.delivered_at, tracking.signed_by
        except OutsideSystemError, LookupError, ValueError:
            failed = replace(found, track_failures=found.track_failures + 1, last_tracked_at=now)
            await self._store.save(failed)
            return failed
        moved = replace(found, last_tracked_at=now, track_failures=0, **changes)
        if to != found.status:
            check_shipment_move(found.status, to)
            moved = replace(
                moved,
                status=to,
                updated_at=now,
                delivered_at=(delivered_at or now) if to == "delivered" else None,
                signed_by=signed_by,
            )
        await self._store.save(moved)
        if to != found.status:
            await self._record(moved, found.status, by=by, by_module=by_module, detail=moved.detail)
            if to == "exception":
                await self._needs_person(moved, moved.detail)
            if to == "delivered" and moved.direction == "outbound":
                delivery = await self._deliveries.delivery(tenant_id, found.order_id)
                if delivery is None or delivery.status != "delivered":
                    await self._deliveries.deliver(
                        tenant_id,
                        found.order_id,
                        by=by,
                        method="shipment",
                        note=f"Delivered by {moved.carrier or 'the partner'}",
                        by_module=by_module or "orders",
                    )
        return moved

    async def refresh_due(self, tenant_id: UUID) -> int:
        """The tracking job: every shipment on its way not asked about in the last hour,
        until it has failed three times in a row. Returns how many moved."""
        moved = 0
        for found in await self._store.to_track(
            tenant_id, self._now() - TRACK_EVERY, MAX_TRACK_FAILURES
        ):
            after = await self.refresh(tenant_id, found.id, by_module="tracking")
            if after.status != found.status:
                moved += 1
        return moved

    # ---- shipping defaults per order type ------------------------------------------------

    def _defaults_store(self) -> ShippingDefaultsStore:
        if self._defaults is None:
            raise NotConnected("shipping defaults are not set up")
        return self._defaults

    async def list_defaults(self, tenant_id: UUID) -> list[ShippingDefaults]:
        found = await self._defaults_store().list(tenant_id)
        return sorted(found, key=lambda d: d.order_type)

    async def save_defaults(
        self, defaults: ShippingDefaults, *, by: UUID | None
    ) -> ShippingDefaults:
        if defaults.ship_from_branch_id is not None:
            await self._from(defaults.tenant_id, defaults.ship_from_branch_id)
        saved = check_defaults(replace(defaults, updated_at=self._now(), updated_by=by))
        await self._defaults_store().save(saved)
        return saved

    async def remove_defaults(self, tenant_id: UUID, order_type: str) -> None:
        if not await self._defaults_store().remove(tenant_id, order_type):
            raise NotFoundError("no shipping defaults for that order type")

    async def defaults_of_order(self, tenant_id: UUID, order_id: UUID) -> ShippingDefaults | None:
        """What a new label of this order starts with: its type's, else every type's."""
        order = await self._order(tenant_id, order_id)
        if self._defaults is None:
            return None
        return defaults_for(await self._defaults.list(tenant_id), order.order_type or "")

    # ---- the order's delivery ------------------------------------------------------------

    async def plan_delivery(
        self,
        tenant_id: UUID,
        order_id: UUID,
        method: DeliveryMethod,
        *,
        appointment_id: UUID | None,
        shipment_id: UUID | None,
        note: str,
        by: UUID | None,
    ) -> Delivery:
        """A courier names a delivery appointment of the order (kept by `scheduling`); a
        shipment names one of the order's outbound shipments."""
        if method == "courier" and (
            appointment_id is None
            or self._schedule is None
            or not await self._schedule.delivery_appointment(tenant_id, order_id, appointment_id)
        ):
            raise ValidationError("name a delivery appointment booked for this order")
        if method == "shipment":
            found = await self._store.get(tenant_id, shipment_id) if shipment_id else None
            if found is None or found.order_id != order_id or found.direction != "outbound":
                raise ValidationError("name a shipment of this order going to the contact")
        return await self._deliveries.plan(
            tenant_id,
            order_id,
            method,
            by=by,
            appointment_id=appointment_id,
            shipment_id=shipment_id,
            note=note,
        )

    async def proof(
        self, tenant_id: UUID, order_id: UUID, document_id: UUID, *, note: str, by: UUID | None
    ) -> Delivery:
        """Proof of delivery: the document (kept by `documents`) is linked, and the order is
        marked delivered when it was not yet (consuming its stock)."""
        if self._documents is None or not await self._documents.exists(tenant_id, document_id):
            raise ValidationError("that document is not one of the organization's")
        current = await self._deliveries.delivery(tenant_id, order_id)
        if current is not None and current.status == "delivered":
            return await self._deliveries.attach_proof(tenant_id, order_id, document_id, by=by)
        delivered, _units = await self._deliveries.deliver(
            tenant_id, order_id, by=by, proof_document_id=document_id, note=note
        )
        return delivered
