"""Routes over HTTP: the deliveries waiting for a day and a technician, a technician's day
in the order a person sets, the optimiser's proposal, who could take an appointment, the
same-day delivery list, the route feed, and the technician's own day on the phone.

Looking needs `scheduling.see`; planning and ordering a route needs
`scheduling.routes.change`; the technician's own day (`/my/...`) needs
`scheduling.field.work` and works only on the routes of the resource tied to them.
Nothing here books on its own: a suggestion and the optimiser's order are proposals a
person takes. A position is kept only while the technician's route is started and within
their working hours: the last one only, forgotten when the route is finished and twelve
hours after it was reported at the latest.
"""

from __future__ import annotations

import base64
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, Field

from connect.integrations.ports import MapBox
from connect.modules.scheduling.api.dependencies import SchedulingClient, get_scheduling
from connect.modules.scheduling.api.permissions import FIELD, ROUTES, SEE
from connect.modules.scheduling.api.routes import SchedulingAppointmentModel
from connect.modules.scheduling.application.ports import TransferFacts, TransferPlace
from connect.modules.scheduling.application.routes import (
    MAX_PHOTO,
    FeedLine,
    Proposal,
    RouteView,
    StopView,
)
from connect.modules.scheduling.domain.appointments import Appointment
from connect.modules.scheduling.domain.routes import (
    LEG_LABEL,
    NOT_DELIVERED,
    ROUTE_STATUS_LABEL,
    STOP_STATUS_LABEL,
    Position,
    Stop,
    Suggestion,
)
from connect.platform.common.errors import ValidationError

router = APIRouter(prefix="/tenants/{tenant_id}/scheduling", tags=["scheduling"])

Client = Annotated[SchedulingClient, Depends(get_scheduling)]


# ---- models ------------------------------------------------------------------------------


class SchedulingPlaceModel(BaseModel):
    """A stock location: a transfer's source or destination, or one that serves a ZIP."""

    location_id: UUID
    name: str
    address: str
    branch_id: UUID | None

    @classmethod
    def of(cls, place: TransferPlace) -> SchedulingPlaceModel:
        return cls(
            location_id=place.location_id,
            name=place.name,
            address=place.address,
            branch_id=place.branch_id,
        )


class SchedulingTransferModel(BaseModel):
    """An inventory transfer as a route carries it (kept by inventory)."""

    id: UUID
    number: str
    status: str
    source: SchedulingPlaceModel
    destination: SchedulingPlaceModel
    units: int
    lines: int
    requested_at: datetime

    @classmethod
    def of(cls, transfer: TransferFacts) -> SchedulingTransferModel:
        return cls(
            id=transfer.id,
            number=transfer.number,
            status=transfer.status,
            source=SchedulingPlaceModel.of(transfer.source),
            destination=SchedulingPlaceModel.of(transfer.destination),
            units=transfer.units,
            lines=transfer.lines,
            requested_at=transfer.requested_at,
        )


class SchedulingStopModel(BaseModel):
    id: UUID
    route_id: UUID
    kind: Literal["appointment", "pickup", "drop"]
    """A delivery or pickup appointment, or a transfer's pickup or drop."""
    kind_label: str
    position: int
    status: str
    status_label: str
    drive_minutes: int | None
    arrive_by: datetime | None
    arrived_at: datetime | None
    finished_at: datetime | None
    reason_code: str
    reason: str
    note: str
    proof_document_id: UUID | None
    photo_document_id: UUID | None
    appointment: SchedulingAppointmentModel | None
    """None for a transfer's pickup or drop."""
    transfer: SchedulingTransferModel | None
    """The transfer a pickup or drop carries."""
    address: str
    """Where the stop is: the appointment's address or the transfer leg's location."""
    title: str
    """The contact's name, or what the transfer stop is ("" when nothing is known)."""
    phone: str
    order_number: str

    @classmethod
    def of(cls, view: StopView) -> SchedulingStopModel:
        stop = view.stop
        title = view.facts.title
        if view.transfer is not None and stop.leg is not None:
            place = view.transfer.source if stop.leg == "pickup" else view.transfer.destination
            title = f"{LEG_LABEL[stop.leg]} transfer {view.transfer.number} at {place.name}"
        return cls(
            id=stop.id,
            route_id=stop.route_id,
            kind=stop.leg or "appointment",
            kind_label=LEG_LABEL[stop.leg] if stop.leg else "Appointment",
            position=stop.position,
            status=stop.status,
            status_label=STOP_STATUS_LABEL[stop.status],
            drive_minutes=stop.drive_minutes,
            arrive_by=stop.arrive_by,
            arrived_at=stop.arrived_at,
            finished_at=stop.finished_at,
            reason_code=stop.reason_code,
            reason=NOT_DELIVERED.get(stop.reason_code, ""),
            note=stop.note,
            proof_document_id=stop.proof_document_id,
            photo_document_id=stop.photo_document_id,
            appointment=SchedulingAppointmentModel.of(view.appointment)
            if view.appointment is not None
            else None,
            transfer=SchedulingTransferModel.of(view.transfer)
            if view.transfer is not None
            else None,
            address=view.address,
            title=title,
            phone=view.facts.phone,
            order_number=view.facts.order_number,
        )


class SchedulingRouteModel(BaseModel):
    id: UUID
    day: date
    resource_id: UUID
    resource_name: str
    branch_id: UUID | None
    status: str
    status_label: str
    started_at: datetime | None
    finished_at: datetime | None
    optimized_at: datetime | None
    source: str
    feed_ref: str
    drive_minutes: int | None
    """The whole drive, when every leg is known."""
    stops: list[SchedulingStopModel]
    """By position."""

    @classmethod
    def of(cls, view: RouteView) -> SchedulingRouteModel:
        route = view.route
        return cls(
            id=route.id,
            day=route.day,
            resource_id=route.resource_id,
            resource_name=view.resource.name,
            branch_id=route.branch_id,
            status=route.status,
            status_label=ROUTE_STATUS_LABEL[route.status],
            started_at=route.started_at,
            finished_at=route.finished_at,
            optimized_at=route.optimized_at,
            source=route.source,
            feed_ref=route.feed_ref,
            drive_minutes=view.drive_minutes,
            stops=[SchedulingStopModel.of(s) for s in view.stops],
        )


class SchedulingRoutesResponse(BaseModel):
    routes: list[SchedulingRouteModel]


class SchedulingServedFromModel(BaseModel):
    appointment_id: UUID
    places: list[SchedulingPlaceModel]
    """The stock locations that serve the appointment's ZIP code, best first."""


class SchedulingQueueResponse(BaseModel):
    appointments: list[SchedulingAppointmentModel]
    """Deliveries and pickups of the day still to happen and on no route, soonest first."""
    transfers: list[SchedulingTransferModel] = []
    """Inventory transfers waiting to be carried (requested or shipped), oldest first."""
    served_from: list[SchedulingServedFromModel] = []
    """For appointments whose ZIP a location serves: where it could go out from. Only a
    suggestion."""


class SchedulingTodayLineModel(BaseModel):
    appointment: SchedulingAppointmentModel
    route_id: UUID | None
    stop_status: str
    """"" when not on a route."""
    stop_status_label: str


class SchedulingTodayResponse(BaseModel):
    deliveries: list[SchedulingTodayLineModel]


def _today_line(appointment: Appointment, stop: Stop | None) -> SchedulingTodayLineModel:
    return SchedulingTodayLineModel(
        appointment=SchedulingAppointmentModel.of(appointment),
        route_id=stop.route_id if stop else None,
        stop_status=stop.status if stop else "",
        stop_status_label=STOP_STATUS_LABEL[stop.status] if stop else "",
    )


class SchedulingPlanBody(BaseModel):
    day: date
    resource_id: UUID


class SchedulingAddStopsBody(BaseModel):
    appointment_ids: list[UUID] = Field(min_length=1, max_length=60)


class SchedulingAddTransfersBody(BaseModel):
    transfer_ids: list[UUID] = Field(min_length=1, max_length=30)


class SchedulingStopOrderBody(BaseModel):
    stop_ids: list[UUID] = Field(min_length=1, max_length=60)


class SchedulingStopMoveBody(BaseModel):
    direction: Literal["up", "down"]


class SchedulingProposalModel(BaseModel):
    route_id: UUID
    stop_ids: list[UUID]
    minutes_now: int
    minutes_proposed: int
    not_placed: list[UUID]
    """Stops whose address could not be found: kept at the end."""

    @classmethod
    def of(cls, proposal: Proposal) -> SchedulingProposalModel:
        return cls(
            route_id=proposal.route_id,
            stop_ids=list(proposal.stop_ids),
            minutes_now=proposal.minutes_now,
            minutes_proposed=proposal.minutes_proposed,
            not_placed=list(proposal.not_placed),
        )


class SchedulingSuggestionModel(BaseModel):
    resource_id: UUID
    name: str
    score: float
    """Out of 100."""
    reasons: list[str]
    booked_minutes: int
    distance_km: float | None

    @classmethod
    def of(cls, found: Suggestion) -> SchedulingSuggestionModel:
        return cls(
            resource_id=found.resource_id,
            name=found.name,
            score=found.score,
            reasons=list(found.reasons),
            booked_minutes=found.booked_minutes,
            distance_km=round(found.distance_km, 1) if found.distance_km is not None else None,
        )


class SchedulingSuggestionsResponse(BaseModel):
    suggestions: list[SchedulingSuggestionModel]
    """Best first. Nothing is booked: a person chooses one."""


class SchedulingFeedBody(BaseModel):
    day: date


class SchedulingFeedLineModel(BaseModel):
    route_ref: str
    order_reference: str
    done: bool
    message: str

    @classmethod
    def of(cls, line: FeedLine) -> SchedulingFeedLineModel:
        return cls(
            route_ref=line.route_ref,
            order_reference=line.order_reference,
            done=line.done,
            message=line.message,
        )


class SchedulingFeedResponse(BaseModel):
    lines: list[SchedulingFeedLineModel]


class SchedulingPositionModel(BaseModel):
    resource_id: UUID
    resource_name: str
    route_id: UUID
    latitude: float
    longitude: float
    accuracy_m: int | None
    reported_at: datetime

    @classmethod
    def of(cls, position: Position, name: str) -> SchedulingPositionModel:
        return cls(
            resource_id=position.resource_id,
            resource_name=name,
            route_id=position.route_id,
            latitude=position.latitude,
            longitude=position.longitude,
            accuracy_m=position.accuracy_m,
            reported_at=position.reported_at,
        )


class SchedulingPositionsResponse(BaseModel):
    positions: list[SchedulingPositionModel]


class SchedulingReasonModel(BaseModel):
    code: str
    label: str


class SchedulingReasonsResponse(BaseModel):
    reasons: list[SchedulingReasonModel]


# ---- planning ----------------------------------------------------------------------------


@router.get("/routes/queue", **SEE)
async def list_scheduling_route_queue(
    client: Client, day: date, branch_id: UUID | None = None
) -> SchedulingQueueResponse:
    routes = client.need_routes()
    found = await routes.queue(client.tenant_id, day, branch_id=branch_id)
    transfers = await routes.transfer_queue(client.tenant_id, branch_id=branch_id)
    served = await routes.served_from(client.tenant_id, found)
    return SchedulingQueueResponse(
        appointments=[SchedulingAppointmentModel.of(a) for a in found],
        transfers=[SchedulingTransferModel.of(t) for t in transfers],
        served_from=[
            SchedulingServedFromModel(
                appointment_id=appointment_id,
                places=[SchedulingPlaceModel.of(p) for p in places],
            )
            for appointment_id, places in served.items()
        ],
    )


@router.get("/routes/today", **SEE)
async def list_scheduling_deliveries_today(
    client: Client, day: date, branch_id: UUID | None = None
) -> SchedulingTodayResponse:
    """Every delivery and pickup of the day, whatever its status, and its route."""
    found = await client.need_routes().today(client.tenant_id, day, branch_id=branch_id)
    return SchedulingTodayResponse(deliveries=[_today_line(a, s) for a, s in found])


@router.get("/routes", **SEE)
async def list_scheduling_routes(
    client: Client, day: date, branch_id: UUID | None = None
) -> SchedulingRoutesResponse:
    found = await client.need_routes().routes(client.tenant_id, day, branch_id=branch_id)
    return SchedulingRoutesResponse(routes=[SchedulingRouteModel.of(v) for v in found])


@router.post("/routes", **ROUTES)
async def plan_scheduling_route(body: SchedulingPlanBody, client: Client) -> SchedulingRouteModel:
    """A route for a resource's day; one per resource and day."""
    routes = client.need_routes()
    route = await routes.plan(client.tenant_id, client.user_id, body.day, body.resource_id)
    return SchedulingRouteModel.of(await routes.route(client.tenant_id, route.id))


@router.get("/routes/{route_id}", **SEE)
async def get_scheduling_route(route_id: UUID, client: Client) -> SchedulingRouteModel:
    return SchedulingRouteModel.of(await client.need_routes().route(client.tenant_id, route_id))


@router.post("/routes/{route_id}/cancel", **ROUTES)
async def cancel_scheduling_route(route_id: UUID, client: Client) -> SchedulingRouteModel:
    """A planned route with no stops left on it."""
    routes = client.need_routes()
    await routes.cancel(client.tenant_id, client.user_id, route_id)
    return SchedulingRouteModel.of(await routes.route(client.tenant_id, route_id))


@router.post("/routes/{route_id}/stops", **ROUTES)
async def add_scheduling_route_stops(
    route_id: UUID, body: SchedulingAddStopsBody, client: Client
) -> SchedulingRouteModel:
    """Put deliveries of the route's day on it, at the end. A request is booked with the
    route's resource; one booked with another is given to it (a history line each)."""
    view = await client.need_routes().add_stops(
        client.tenant_id, client.user_id, route_id, body.appointment_ids
    )
    return SchedulingRouteModel.of(view)


@router.post("/routes/{route_id}/transfers", **ROUTES)
async def add_scheduling_route_transfers(
    route_id: UUID, body: SchedulingAddTransfersBody, client: Client
) -> SchedulingRouteModel:
    """Put inventory transfers on the route, at the end: a pickup at the source and a drop
    at the destination (a drop only when it is already picked up)."""
    view = await client.need_routes().add_transfers(
        client.tenant_id, client.user_id, route_id, body.transfer_ids
    )
    return SchedulingRouteModel.of(view)


@router.post("/routes/{route_id}/order", **ROUTES)
async def order_scheduling_route(
    route_id: UUID, body: SchedulingStopOrderBody, client: Client
) -> SchedulingRouteModel:
    """Every live stop once, in the order wanted; stops already reached stay first."""
    view = await client.need_routes().set_order(
        client.tenant_id, client.user_id, route_id, body.stop_ids
    )
    return SchedulingRouteModel.of(view)


@router.post("/routes/{route_id}/times", **ROUTES)
async def time_scheduling_route(route_id: UUID, client: Client) -> SchedulingRouteModel:
    """Work out each leg's drive and when each stop is reached, in the order set."""
    view = await client.need_routes().times(client.tenant_id, client.user_id, route_id)
    return SchedulingRouteModel.of(view)


@router.get("/routes/{route_id}/proposal", **SEE)
async def get_scheduling_route_proposal(route_id: UUID, client: Client) -> SchedulingProposalModel:
    """The optimiser's order by drive time. Nothing is saved: a person takes it or not."""
    proposal = await client.need_routes().proposal(client.tenant_id, route_id)
    return SchedulingProposalModel.of(proposal)


@router.post("/routes/{route_id}/proposal/take", **ROUTES)
async def take_scheduling_route_proposal(
    route_id: UUID, body: SchedulingStopOrderBody, client: Client
) -> SchedulingRouteModel:
    view = await client.need_routes().take_proposal(
        client.tenant_id, client.user_id, route_id, body.stop_ids
    )
    return SchedulingRouteModel.of(view)


@router.post("/stops/{stop_id}/move", **ROUTES)
async def move_scheduling_stop(
    stop_id: UUID, body: SchedulingStopMoveBody, client: Client
) -> SchedulingRouteModel:
    """One place up or down."""
    view = await client.need_routes().move_stop(
        client.tenant_id, client.user_id, stop_id, body.direction
    )
    return SchedulingRouteModel.of(view)


@router.post("/stops/{stop_id}/remove", **ROUTES)
async def remove_scheduling_stop(stop_id: UUID, client: Client) -> SchedulingRouteModel:
    """A stop still waiting comes off its route; the appointment stays booked."""
    view = await client.need_routes().remove_stop(client.tenant_id, client.user_id, stop_id)
    return SchedulingRouteModel.of(view)


@router.get("/appointments/{appointment_id}/suggestions", **SEE)
async def list_scheduling_suggestions(
    appointment_id: UUID, client: Client
) -> SchedulingSuggestionsResponse:
    """Resources free at the appointment's time, best first, with why. A person confirms
    one by booking or giving the appointment to it."""
    found = await client.need_routes().suggest(client.tenant_id, appointment_id)
    return SchedulingSuggestionsResponse(
        suggestions=[SchedulingSuggestionModel.of(s) for s in found]
    )


@router.post("/routes/feed", **ROUTES)
async def import_scheduling_route_feed(
    body: SchedulingFeedBody, client: Client
) -> SchedulingFeedResponse:
    """Bring in the fleet system's planned routes for a day. A stop that does not match is
    named with why and left for a person."""
    lines = await client.need_routes().import_feed(client.tenant_id, client.user_id, body.day)
    return SchedulingFeedResponse(lines=[SchedulingFeedLineModel.of(line) for line in lines])


@router.get("/positions", **SEE)
async def list_scheduling_positions(client: Client) -> SchedulingPositionsResponse:
    """Each technician's last position on a started route, within the last twelve hours."""
    found = await client.need_routes().positions(client.tenant_id)
    return SchedulingPositionsResponse(
        positions=[SchedulingPositionModel.of(p, r.name) for p, r in found]
    )


class SchedulingMapPictureModel(BaseModel):
    content_type: str
    data: str
    """The picture, base64."""


@router.get("/map-picture", **SEE)
async def get_scheduling_map_picture(
    client: Client,
    west: Annotated[float, Query(ge=-180, le=180)],
    south: Annotated[float, Query(ge=-90, le=90)],
    east: Annotated[float, Query(ge=-180, le=180)],
    north: Annotated[float, Query(ge=-90, le=90)],
    width: Annotated[int, Query(ge=50, le=2000)] = 1000,
    height: Annotated[int, Query(ge=50, le=2000)] = 320,
) -> SchedulingMapPictureModel:
    """A picture of a part of the map (roads and place names) for the Map tab to draw the
    technicians on. Only the box is sent to the map provider; "not set up" (503) until
    its key is in the secret store."""
    data, kind = client.need_routes().map_picture(
        MapBox(west=west, south=south, east=east, north=north), width=width, height=height
    )
    return SchedulingMapPictureModel(content_type=kind, data=base64.b64encode(data).decode())


@router.get("/not-delivered-reasons", **SEE)
async def list_scheduling_not_delivered_reasons(
    client: Client,
) -> SchedulingReasonsResponse:
    return SchedulingReasonsResponse(
        reasons=[SchedulingReasonModel(code=c, label=w) for c, w in NOT_DELIVERED.items()]
    )


# ---- the technician's own day ------------------------------------------------------------


class SchedulingDeliveredBody(BaseModel):
    proof_document_id: UUID | None = None
    """The signed delivery ticket, from the order's forms."""
    note: str = Field(default="", max_length=500)


class SchedulingNotDeliveredBody(BaseModel):
    reason_code: str = Field(min_length=1, max_length=40)
    note: str = Field(default="", max_length=500)


class SchedulingLocationBody(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    accuracy_m: int | None = Field(default=None, ge=0, le=100_000)


class SchedulingLocationResponse(BaseModel):
    kept: bool
    reported_at: datetime


@router.get("/my/routes", **FIELD)
async def list_my_scheduling_routes(client: Client, day: date) -> SchedulingRoutesResponse:
    """The signed-in technician's routes of the day."""
    found = await client.need_routes().my_routes(client.tenant_id, client.user_id, day)
    return SchedulingRoutesResponse(routes=[SchedulingRouteModel.of(v) for v in found])


@router.post("/my/routes/{route_id}/start", **FIELD)
async def start_my_scheduling_route(route_id: UUID, client: Client) -> SchedulingRouteModel:
    view = await client.need_routes().start(client.tenant_id, client.user_id, route_id)
    return SchedulingRouteModel.of(view)


@router.post("/my/routes/{route_id}/finish", **FIELD)
async def finish_my_scheduling_route(route_id: UUID, client: Client) -> SchedulingRouteModel:
    """The day is over; the last position is forgotten."""
    view = await client.need_routes().finish(client.tenant_id, client.user_id, route_id)
    return SchedulingRouteModel.of(view)


@router.post("/my/stops/{stop_id}/arrived", **FIELD)
async def arrived_my_scheduling_stop(stop_id: UUID, client: Client) -> SchedulingStopModel:
    view = await client.need_routes().arrived(client.tenant_id, client.user_id, stop_id)
    return SchedulingStopModel.of(view)


@router.post("/my/stops/{stop_id}/delivered", **FIELD)
async def delivered_my_scheduling_stop(
    stop_id: UUID, body: SchedulingDeliveredBody, client: Client
) -> SchedulingStopModel:
    """The appointment is done and its order delivered, with the signed ticket as proof."""
    view = await client.need_routes().delivered(
        client.tenant_id,
        client.user_id,
        stop_id,
        proof_document_id=body.proof_document_id,
        note=body.note,
    )
    return SchedulingStopModel.of(view)


@router.post("/my/stops/{stop_id}/not-delivered", **FIELD)
async def not_delivered_my_scheduling_stop(
    stop_id: UUID, body: SchedulingNotDeliveredBody, client: Client
) -> SchedulingStopModel:
    """The appointment is a no-show with the reason; a person is asked to book again."""
    view = await client.need_routes().not_delivered(
        client.tenant_id, client.user_id, stop_id, reason_code=body.reason_code, note=body.note
    )
    return SchedulingStopModel.of(view)


@router.put(
    "/my/stops/{stop_id}/photo",
    response_model=SchedulingStopModel,
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {"image/jpeg": {"schema": {"type": "string", "format": "binary"}}},
        },
        **FIELD["openapi_extra"],
    },
    dependencies=FIELD["dependencies"],
)
async def put_my_scheduling_stop_photo(
    stop_id: UUID, client: Client, request: Request
) -> SchedulingStopModel:
    """A photo taken at the stop (raw bytes; JPEG, PNG, WebP or HEIC, at most 8 MB), kept
    as a document of the stop's order."""
    data = await request.body()
    if len(data) > MAX_PHOTO:
        raise ValidationError("a photo is at most 8 MB")
    view = await client.need_routes().photo(
        client.tenant_id,
        client.user_id,
        stop_id,
        data,
        request.headers.get("content-type", ""),
    )
    return SchedulingStopModel.of(view)


class SchedulingPushDeviceBody(BaseModel):
    token: str = Field(min_length=10, max_length=250)
    """The phone's Expo push token."""
    platform: Literal["ios", "android"]


class SchedulingPushDeviceRemoveBody(BaseModel):
    token: str = Field(min_length=1, max_length=250)


class SchedulingPushDeviceModel(BaseModel):
    platform: str
    registered: bool
    last_seen_at: datetime | None


@router.put("/my/push-device", **FIELD)
async def register_my_scheduling_push_device(
    body: SchedulingPushDeviceBody, client: Client
) -> SchedulingPushDeviceModel:
    """This phone takes push notices about the signed-in technician's route (no names,
    addresses or health details in them)."""
    device = await client.need_routes().register_device(
        client.tenant_id, client.user_id, body.token, body.platform
    )
    return SchedulingPushDeviceModel(
        platform=device.platform, registered=True, last_seen_at=device.last_seen_at
    )


@router.post("/my/push-device/remove", **FIELD)
async def remove_my_scheduling_push_device(
    body: SchedulingPushDeviceRemoveBody, client: Client
) -> SchedulingPushDeviceModel:
    """This phone takes no more notices (on signing out)."""
    await client.need_routes().forget_device(client.tenant_id, client.user_id, body.token)
    return SchedulingPushDeviceModel(platform="", registered=False, last_seen_at=None)


@router.post("/my/location", **FIELD)
async def report_my_scheduling_location(
    body: SchedulingLocationBody, client: Client
) -> SchedulingLocationResponse:
    """The technician's last position: kept only while their route is started and within
    their working hours (otherwise refused, and nothing is kept)."""
    position = await client.need_routes().report_position(
        client.tenant_id,
        client.user_id,
        latitude=body.latitude,
        longitude=body.longitude,
        accuracy_m=body.accuracy_m,
    )
    return SchedulingLocationResponse(kept=True, reported_at=position.reported_at)
