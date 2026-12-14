"""Routes and technicians, and the wiring between scheduling and orders.

`scheduling` imports no other module. Here its ports meet the rest:

- `OrderMoves`: a booking event moves the appointment's order to the status the client
  chose, through orders' own `OrderService.move` (and so the order workflow and its
  checks), in a savepoint. An order that cannot move is left as it is, logged by ids only,
  and a "Needs you" item on the order says why.
- `BranchDepots`: where a branch's routes start, from `tenants`.
- `OrderStopDetails`: the contact's name and phone (`contacts`) and the order number
  (`orders`) a technician's stop shows, and an order found by its number for the route
  feed.
- `OrderDeliveries`: a delivered stop delivers its order through orders' own
  `DeliveryService` with the signed ticket as proof (its stock leaves, an exchange takes
  back what it swapped); a stop not delivered raises a "Needs you" item to book again.
- `StopPhotos`: a photo taken at a stop is kept by `documents` on the order.
- `InventoryTransfers`: a transfer carried on a route is shipped when picked up and
  received when dropped off, through inventory's own `InventoryService`; one not carried
  raises a "Needs you" item on the transfer.
- `InventoryServiceAreas`: which stock locations serve a queued delivery's ZIP code, from
  inventory's service areas (a suggestion only).
- `RoutePushNotices`: a technician's phones get a push notice when their route is given
  to them, changed or cancelled, sent only after the change is committed. The words name
  the day and the number of stops, never a person or a place.
- Maps, routing and the route feed: the local fakes on a developer's machine
  (`CONNECT_ENV=local`); elsewhere Azure Maps when the secret `platform/azure-maps/key` is
  set, and each client's own Omnitracs account (`tenants/{id}/scheduling/omnitracs`).
  Push notices: the local fake on a developer's machine; elsewhere Expo's push service
  when the secret `platform/expo/push-access-token` is set. Without a secret that part is
  "not set up" and the rest works.

This file imports both hosts, so `composition/orders/wiring.py` and
`composition/scheduling/wiring.py` need not import each other.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from functools import cache
from typing import Any
from uuid import UUID, uuid4

import structlog
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.documents.wiring import document_service, object_store
from connect.composition.integrations.events import AppointmentHl7Feed
from connect.composition.inventory.wiring import inventory_service
from connect.composition.messaging.wiring import messaging_services
from connect.composition.orders.wiring import ORDER_OWNER, delivery_service, order_service
from connect.composition.scheduling.wiring import (
    APPOINTMENT_RECORD,
    SELF_ALERTING,
    AppointmentNotices,
    TenantBranches,
    UnconfirmedNeedsYou,
)
from connect.composition.workqueue.wiring import workqueue_service
from connect.integrations.ports import (
    Geocoder,
    MapPictures,
    NotConnected,
    OutsideSystemError,
    PushMessage,
    PushNotices,
    RouteFeed,
    RoutingProvider,
)
from connect.integrations.push.expo import ExpoPush
from connect.integrations.push.fake import FakePush
from connect.integrations.routing.azure_maps import (
    AzureMapsGeocoder,
    AzureMapsPictures,
    AzureMapsRouting,
)
from connect.integrations.routing.fake import (
    FakeGeocoder,
    FakePictures,
    FakeRouteFeed,
    FakeRouting,
)
from connect.integrations.routing.omnitracs import OmnitracsFeed, account_of
from connect.modules.contacts.infrastructure.repository import SqlContactStore
from connect.modules.documents.application.service import DocumentService
from connect.modules.inventory.domain.stock import Actor, Location
from connect.modules.inventory.domain.transfers import Transfer
from connect.modules.messaging.application.service import MessagingService
from connect.modules.orders.application.ports import OrderFilter
from connect.modules.orders.domain.orders import OrderStatus, status_of
from connect.modules.orders.infrastructure.repository import SqlOrderStore
from connect.modules.scheduling.api.dependencies import SchedulingRuntime
from connect.modules.scheduling.application.ports import StopFacts, TransferFacts, TransferPlace
from connect.modules.scheduling.application.routes import RouteService
from connect.modules.scheduling.application.service import SchedulingService
from connect.modules.scheduling.domain.appointments import STATUS_LABEL, Appointment
from connect.modules.scheduling.domain.appointments import status_of as appointment_status
from connect.modules.scheduling.domain.routes import Route, RouteNotice, route_notice
from connect.modules.scheduling.infrastructure.repository import SqlSchedulingStore
from connect.modules.scheduling.infrastructure.routes import SqlPushDevices, SqlRouteStore
from connect.modules.tenants.infrastructure.setup_repository import SqlBranchStore
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.common.time import utcnow
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import build_secret_store, get_databases
from connect.platform.secrets.store import SecretNotFound

log = structlog.get_logger(__name__)

OWNER = "scheduling"
ORDER_NOT_MOVED = "appointment_order_not_moved"
"""The kind of "Needs you" item when a booking event could not move its order."""
NOT_DELIVERED = "delivery_not_made"
"""The kind of "Needs you" item when a technician could not deliver."""
PHOTO_KIND = "CD"
"""Proof of delivery, in the client's `document_type` list."""


async def _raise(session: AsyncSession, appointment: Appointment, kind: str, summary: str) -> None:
    record_type, record_id = (
        ("order", appointment.order_id)
        if appointment.order_id is not None
        else (APPOINTMENT_RECORD, appointment.id)
    )
    await workqueue_service(session).raise_item(
        WorkItem(
            id=uuid4(),
            tenant_id=appointment.tenant_id,
            kind=kind,
            record_type=record_type,
            record_id=record_id,
            summary=summary[:300],
            raised_by="routes",
            raised_by_module=OWNER,
            opened_at=utcnow(),
            details={"appointment_id": str(appointment.id)},
            source="scheduling",
        )
    )


class OrderMoves:
    """Scheduling's `OrderEvents` port: the order follows its appointment, as the client
    chose."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def appointment_event(self, appointment: Appointment, event: str, to: str) -> None:
        if appointment.order_id is None:
            return
        orders = order_service(self._session)
        try:
            target: OrderStatus = status_of(to)
            found = await orders.existing(appointment.tenant_id, appointment.order_id)
            if found.status == target:
                return
            label = STATUS_LABEL[appointment_status(event)].lower()
            async with self._session.begin_nested():
                await orders.move(
                    appointment.tenant_id,
                    appointment.order_id,
                    target,
                    by=appointment.booked_by,
                    by_module=OWNER,
                    reason=f"Its appointment is {label}",
                )
        except (ConflictError, ValidationError, NotFoundError, PermissionDeniedError) as error:
            log.info(
                "scheduling.order_not_moved",
                appointment_id=str(appointment.id),
                order_id=str(appointment.order_id),
                event=event,
            )
            await _raise(
                self._session,
                appointment,
                ORDER_NOT_MOVED,
                f"The order did not follow its appointment ({event}): {error}",
            )


class BranchDepots:
    def __init__(self, session: AsyncSession) -> None:
        self._branches = SqlBranchStore(session)

    async def start_address(self, tenant_id: UUID, branch_id: UUID | None) -> str:
        branch = await self._branches.get(tenant_id, branch_id) if branch_id else None
        if branch is None:
            branch = await self._branches.default_billing(tenant_id)
        if branch is None:
            return ""
        where = branch.address
        town = " ".join(
            p for p in (f"{where.city}," if where.city else "", where.state, where.postal_code) if p
        )
        return ", ".join(p for p in (where.line1, where.line2, town.strip(" ,")) if p)


class OrderStopDetails:
    def __init__(self, session: AsyncSession) -> None:
        self._orders = SqlOrderStore(session)
        self._session = session
        self._contacts = SqlContactStore(session)

    async def facts(self, tenant_id: UUID, appointment: Appointment) -> StopFacts:
        number = ""
        if appointment.order_id is not None:
            order = await self._orders.get(tenant_id, appointment.order_id)
            number = order.number if order is not None else ""
        title = phone = ""
        if appointment.contact_id is not None:
            person = await self._contacts.get(tenant_id, appointment.contact_id)
            if person is not None and person.tenant_id == tenant_id:
                title = " ".join(p for p in (person.first_name, person.last_name) if p)
                phone = person.mobile or person.phone or ""
        return StopFacts(title=title, phone=phone, order_number=number)

    async def order_by_number(self, tenant_id: UUID, number: str) -> UUID | None:
        wanted = number.strip()
        if not wanted:
            return None
        found, _total = await order_service(self._session).page(
            tenant_id, OrderFilter(number=wanted), limit=10
        )
        return next((o.id for o in found if o.number == wanted), None)


class OrderDeliveries:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def delivered(
        self, tenant_id: UUID, order_id: UUID, *, proof_document_id: UUID | None, by: UUID
    ) -> None:
        deliveries = delivery_service(self._session)
        before = await deliveries.delivery(tenant_id, order_id)
        if before is not None and before.status == "delivered":
            if proof_document_id is not None and before.proof_document_id is None:
                await deliveries.attach_proof(tenant_id, order_id, proof_document_id, by=by)
            return
        await deliveries.deliver(
            tenant_id,
            order_id,
            by=by,
            method="courier",
            proof_document_id=proof_document_id,
            by_module=OWNER,
        )

    async def not_delivered(
        self, tenant_id: UUID, appointment: Appointment, reason: str, *, by: UUID
    ) -> None:
        await _raise(
            self._session, appointment, NOT_DELIVERED, f"Book the delivery again. {reason}"
        )


class StopPhotos:
    def __init__(self, documents: DocumentService) -> None:
        self._documents = documents

    async def keep_photo(
        self,
        tenant_id: UUID,
        appointment: Appointment,
        data: bytes,
        content_type: str,
        *,
        by: UUID,
    ) -> UUID:
        if appointment.order_id is None:
            raise ValidationError("a photo is kept on the stop's order, and this stop has none")
        try:
            document = await self._documents.upload(
                tenant_id,
                by,
                owner_type=ORDER_OWNER,
                owner_id=appointment.order_id,
                kind=PHOTO_KIND,
                title="Delivery photo",
                data=data,
                content_type=content_type,
            )
        except ValidationError as error:
            raise ValidationError(
                f"the photo could not be kept: {error}. Add the proof of delivery kind"
                f" ({PHOTO_KIND}) to your document types if it is missing"
            ) from error
        return document.id

    async def known(self, tenant_id: UUID, appointment: Appointment, document_id: UUID) -> bool:
        found = await self._documents.get(tenant_id, document_id)
        return (
            found is not None
            and found.tenant_id == tenant_id
            and appointment.order_id is not None
            and found.owner_type == ORDER_OWNER
            and found.owner_id == appointment.order_id
        )


TRANSFER_RECORD = "inventory_transfer"
"""How an inventory transfer is named as the record of a "Needs you" item."""
TRANSFER_NOT_MOVED = "transfer_not_carried"


def _one_line(location: Location) -> str:
    where = location.place
    town = " ".join(
        p for p in (f"{where.city}," if where.city else "", where.region, where.postal_code) if p
    )
    return ", ".join(p for p in (where.line1, where.line2, town.strip(" ,")) if p)


def _place(location: Location) -> TransferPlace:
    return TransferPlace(
        location_id=location.id,
        name=location.name,
        address=_one_line(location),
        branch_id=location.branch_id,
    )


class InventoryTransfers:
    """Scheduling's `Transfers` port: inventory's two-step transfers, carried on a route,
    through inventory's own service (its stock checks, movements and serials)."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._inventory = inventory_service(session)

    async def _facts(self, transfer: Transfer) -> TransferFacts:
        source = await self._inventory.location(transfer.tenant_id, transfer.from_location_id)
        destination = await self._inventory.location(transfer.tenant_id, transfer.to_location_id)
        return TransferFacts(
            id=transfer.id,
            number=transfer.number,
            status=transfer.status,
            source=_place(source),
            destination=_place(destination),
            units=transfer.units,
            lines=len(transfer.lines),
            requested_at=transfer.created_at,
        )

    async def open_transfers(self, tenant_id: UUID) -> list[TransferFacts]:
        found, _total = await self._inventory.transfers(
            tenant_id, statuses=("requested", "shipped"), limit=200
        )
        out = [await self._facts(t) for t in found]
        return sorted(out, key=lambda t: (t.requested_at, t.number))

    async def transfer(self, tenant_id: UUID, transfer_id: UUID) -> TransferFacts | None:
        try:
            found = await self._inventory.transfer_record(tenant_id, transfer_id)
        except NotFoundError:
            return None
        return await self._facts(found)

    async def ship(
        self, tenant_id: UUID, transfer_id: UUID, *, by: UUID, carried_by: str
    ) -> TransferFacts:
        shipped = await self._inventory.ship_transfer(
            tenant_id, Actor(user_id=by, module=OWNER), transfer_id, tracking=carried_by[:120]
        )
        return await self._facts(shipped)

    async def receive(self, tenant_id: UUID, transfer_id: UUID, *, by: UUID) -> TransferFacts:
        received = await self._inventory.receive_transfer(
            tenant_id, Actor(user_id=by, module=OWNER), transfer_id
        )
        return await self._facts(received)

    async def not_moved(self, tenant_id: UUID, transfer_id: UUID, reason: str, *, by: UUID) -> None:
        await workqueue_service(self._session).raise_item(
            WorkItem(
                id=uuid4(),
                tenant_id=tenant_id,
                kind=TRANSFER_NOT_MOVED,
                record_type=TRANSFER_RECORD,
                record_id=transfer_id,
                summary=f"Put the transfer on a route again or handle it. {reason}"[:300],
                raised_by="routes",
                raised_by_module=OWNER,
                opened_at=utcnow(),
                details={"transfer_id": str(transfer_id)},
                source="scheduling",
            )
        )


class InventoryServiceAreas:
    """Scheduling's `ServiceAreas` port: inventory's ZIP service areas."""

    def __init__(self, session: AsyncSession) -> None:
        self._inventory = inventory_service(session)

    async def serving(self, tenant_id: UUID, postal_code: str) -> list[TransferPlace]:
        found = await self._inventory.serving(tenant_id, postal_code)
        return [_place(location) for _area, location in found]


_sending: set[asyncio.Task[None]] = set()
"""Push sends in flight, kept so they are not collected before they finish."""


class RoutePushNotices:
    """Scheduling's `RouteNotices` port: a push notice to each of the technician's phones.
    The notices wait for the request's commit (nothing is sent for a change rolled back),
    and one route's several changes in one request send one notice, the last."""

    def __init__(self, session: AsyncSession, push: PushNotices, settings: Settings) -> None:
        self._session = session
        self._push = push
        self._settings = settings
        self._pending: dict[tuple[UUID, UUID], tuple[UUID, list[PushMessage]]] = {}
        self._hooked = False

    async def route_changed(
        self, route: Route, user_id: UUID, stops: int, what: RouteNotice
    ) -> None:
        try:
            devices = await SqlPushDevices(self._session).devices(route.tenant_id, user_id)
        except Exception as error:  # a notice never stops the change
            log.info("scheduling.push_skipped", route_id=str(route.id), error=type(error).__name__)
            return
        if not devices:
            return
        title, body = route_notice(route.day, stops, what)
        data = {"kind": "route", "route_id": str(route.id), "day": route.day.isoformat()}
        self._pending[(route.id, user_id)] = (
            route.tenant_id,
            [PushMessage(token=d.token, title=title, body=body, data=data) for d in devices],
        )
        if not self._hooked:
            self._hooked = True
            target = self._session.sync_session
            event.listen(target, "after_commit", self._committed)
            event.listen(target, "after_rollback", self._rolled_back)

    def _rolled_back(self, _session: Any) -> None:
        self._pending.clear()

    def _committed(self, _session: Any) -> None:
        pending = list(self._pending.values())
        self._pending.clear()
        if not pending:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._send(pending))
        _sending.add(task)
        task.add_done_callback(_sending.discard)

    async def _send(self, pending: list[tuple[UUID, list[PushMessage]]]) -> None:
        for tenant_id, messages in pending:
            try:
                tickets = await self._push.send(messages)
            except NotConnected:
                log.info("scheduling.push_not_set_up", tenant_id=str(tenant_id))
                continue
            except OutsideSystemError as error:
                log.info("scheduling.push_failed", tenant_id=str(tenant_id), error=str(error))
                continue
            except Exception as error:
                log.warning(
                    "scheduling.push_error", tenant_id=str(tenant_id), error=type(error).__name__
                )
                continue
            gone = [t.token for t in tickets if t.outcome == "gone"]
            log.info(
                "scheduling.push_sent",
                tenant_id=str(tenant_id),
                sent=sum(1 for t in tickets if t.outcome == "sent"),
                gone=len(gone),
            )
            if gone:
                try:
                    async with get_databases(self._settings).tenant(tenant_id) as session:
                        devices = SqlPushDevices(session)
                        for token in gone:
                            await devices.forget(tenant_id, token)
                        await session.commit()
                except Exception as error:
                    log.info("scheduling.push_forget_failed", error=type(error).__name__)


@cache
def _fakes() -> tuple[FakeGeocoder, FakeRouting, FakeRouteFeed]:
    return FakeGeocoder(), FakeRouting(), FakeRouteFeed()


@cache
def fake_push() -> FakePush:
    """The local push stand-in (a developer's machine): what it was asked to send."""
    return FakePush()


AZURE_MAPS_KEY = "platform/azure-maps/key"
EXPO_PUSH_TOKEN = "platform/expo/push-access-token"


def _secret(settings: Settings, name: str) -> Callable[[], str]:
    """Reads a platform secret when first needed and keeps it; "" when it is not set."""
    kept: list[str] = []

    def read() -> str:
        if kept:
            return kept[0]
        try:
            value = build_secret_store(settings).get(name).strip()
        except SecretNotFound:
            return ""
        except Exception as error:
            log.info("scheduling.secret_unreadable", name=name, error=type(error).__name__)
            return ""
        if value:
            kept.append(value)
        return value

    return read


def build_maps(
    settings: Settings,
) -> tuple[Geocoder | None, RoutingProvider | None, RouteFeed | None]:
    """The fakes on a developer's machine; elsewhere Azure Maps, which answers "not set up"
    until its key is in the secret store. The route feed is each client's own (below)."""
    if settings.env == "local":
        return _fakes()
    key = _secret(settings, AZURE_MAPS_KEY)
    return AzureMapsGeocoder(key=key), AzureMapsRouting(key=key), None


def build_pictures(settings: Settings) -> MapPictures:
    """The map picture behind the Map tab: a plain grid on a developer's machine;
    elsewhere Azure Maps, "not set up" until its key is in the secret store."""
    if settings.env == "local":
        return FakePictures()
    return AzureMapsPictures(key=_secret(settings, AZURE_MAPS_KEY))


def build_feeds(settings: Settings) -> Callable[[UUID], RouteFeed | None] | None:
    """Each client's own Omnitracs account, read when a person brings routes in. None on a
    developer's machine, where the fake feed is used."""
    if settings.env == "local":
        return None

    def feed_for(tenant_id: UUID) -> RouteFeed | None:
        try:
            account = account_of(build_secret_store(settings), tenant_id)
        except Exception as error:
            log.info("scheduling.feed_unreadable", error=type(error).__name__)
            return None
        return OmnitracsFeed(account) if account is not None else None

    return feed_for


def build_push(settings: Settings) -> PushNotices:
    if settings.env == "local":
        return fake_push()
    return ExpoPush(access_token=_secret(settings, EXPO_PUSH_TOKEN))


def scheduling_moving_orders(
    session: AsyncSession, messaging: MessagingService
) -> SchedulingService:
    """Scheduling on a tenant's session with its messages, its "Needs you" items, and each
    booking event moving the order as the client chose."""
    return SchedulingService(
        SqlSchedulingStore(session),
        TenantBranches(session),
        notices=AppointmentNotices(session, messaging),
        queue=UnconfirmedNeedsYou(session),
        self_alerting=SELF_ALERTING,
        order_events=OrderMoves(session),
        watchers=(AppointmentHl7Feed(session),),
    )


def route_services(settings: Settings) -> Callable[[AsyncSession, SchedulingService], RouteService]:
    geocoder, routing, feed = build_maps(settings)
    pictures = build_pictures(settings)
    feed_for = build_feeds(settings)
    push = build_push(settings)
    files = object_store(settings)

    def build(session: AsyncSession, scheduling: SchedulingService) -> RouteService:
        return RouteService(
            SqlRouteStore(session),
            scheduling,
            depots=BranchDepots(session),
            details=OrderStopDetails(session),
            deliveries=OrderDeliveries(session),
            proofs=StopPhotos(document_service(session, files)),
            geocoder=geocoder,
            routing=routing,
            feed=feed,
            feed_for=feed_for,
            transfers=InventoryTransfers(session),
            notices=RoutePushNotices(session, push, settings),
            devices=SqlPushDevices(session),
            areas=InventoryServiceAreas(session),
            pictures=pictures,
        )

    return build


def route_service(session: AsyncSession) -> RouteService:
    """Routes on a tenant's session with no map: what the job forgets positions with."""
    return RouteService(
        SqlRouteStore(session),
        SchedulingService(SqlSchedulingStore(session), TenantBranches(session)),
    )


def build_scheduling_runtime(settings: Settings) -> SchedulingRuntime:
    messaging = messaging_services(settings)
    routes = route_services(settings)

    def service(session: AsyncSession) -> SchedulingService:
        return scheduling_moving_orders(session, messaging(session))

    return SchedulingRuntime(service=service, routes=routes)
