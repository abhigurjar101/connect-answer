"""Video visits over HTTP.

The organization's people (`portal.video`): whether video visits are on, a patient's or an
appointment's visits, starting one (the patient's link sent by text or email, or shown to
give), a new link, joining, and ending. The patient (public): joining from the secure link,
while the visit is open. Off until Twilio Video is set up (a local fake on a developer's
machine, where no video flows).
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.portal.application.video import JoinPass, StartedVisit, VideoVisits
from connect.modules.portal.domain.video import VideoVisit
from connect.platform.auth.dependencies import get_principal, get_request_settings
from connect.platform.auth.permissions import needs
from connect.platform.auth.principal import Principal
from connect.platform.common.errors import PermissionDeniedError, ServiceUnavailableError
from connect.platform.config.settings import Settings
from connect.platform.persistence.databases import get_databases
from connect.platform.security.catalog import PORTAL_VIDEO, Level
from connect.platform.security.policies import require_tenant_access

LOOK = needs(PORTAL_VIDEO, Level.READ)
RUN = needs(PORTAL_VIDEO, Level.WRITE)

router = APIRouter(prefix="/tenants/{tenant_id}/portal/video-visits", tags=["portal"])
public_router = APIRouter(prefix="/public/video/{tenant_id}", tags=["portal-public"])


@dataclass(frozen=True, slots=True)
class VideoRuntime:
    visits: Callable[[AsyncSession], VideoVisits]


@dataclass(frozen=True, slots=True)
class VideoClient:
    user_id: UUID
    visits: VideoVisits


def get_video_runtime(request: Request) -> VideoRuntime:
    runtime = getattr(request.app.state, "video", None)
    if not isinstance(runtime, VideoRuntime):
        raise ServiceUnavailableError("video visits are not configured")
    return runtime


async def get_video(
    tenant_id: UUID,
    principal: Annotated[Principal, Depends(get_principal)],
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[VideoRuntime, Depends(get_video_runtime)],
) -> AsyncIterator[VideoClient]:
    if principal.kind != "client":
        raise PermissionDeniedError("sign in to the client workspace to start a video visit")
    require_tenant_access(principal, tenant_id)
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield VideoClient(principal.user_id, runtime.visits(session))
            await session.commit()
        except Exception:
            await session.rollback()
            raise


async def get_public_video(
    tenant_id: UUID,
    settings: Annotated[Settings, Depends(get_request_settings)],
    runtime: Annotated[VideoRuntime, Depends(get_video_runtime)],
) -> AsyncIterator[VideoVisits]:
    async with get_databases(settings).tenant(tenant_id) as session:
        try:
            yield runtime.visits(session)
            await session.commit()
        except Exception:
            await session.rollback()
            raise


Video = Annotated[VideoClient, Depends(get_video)]
PublicVideo = Annotated[VideoVisits, Depends(get_public_video)]


class PortalVideoVisitModel(BaseModel):
    id: UUID
    contact_id: UUID
    appointment_id: UUID | None
    status: str
    created_at: datetime
    created_by: UUID
    joined_at: datetime | None
    """When the patient first joined."""
    ended_at: datetime | None

    @classmethod
    def of(cls, v: VideoVisit) -> PortalVideoVisitModel:
        return cls(
            id=v.id,
            contact_id=v.contact_id,
            appointment_id=v.appointment_id,
            status=v.status,
            created_at=v.created_at,
            created_by=v.created_by,
            joined_at=v.joined_at,
            ended_at=v.ended_at,
        )


class PortalVideoVisitsResponse(BaseModel):
    available: bool
    """Video visits are set up (Twilio Video, or the local fake)."""
    visits: list[PortalVideoVisitModel]


class PortalVideoStartRequest(BaseModel):
    contact_id: UUID
    appointment_id: UUID | None = None
    send_by: Literal["text", "email", "none"] = "none"


class PortalVideoLinkRequest(BaseModel):
    send_by: Literal["text", "email", "none"] = "none"


class PortalVideoStartedResponse(BaseModel):
    visit: PortalVideoVisitModel
    link: str
    """The patient's link, shown once."""
    sent: bool

    @classmethod
    def of(cls, s: StartedVisit) -> PortalVideoStartedResponse:
        return cls(visit=PortalVideoVisitModel.of(s.visit), link=s.link, sent=s.sent)


class PortalVideoPassResponse(BaseModel):
    room: str
    token: str = Field(description="A short-lived pass to join the room.")
    identity: str
    simulated: bool
    """A developer's machine: no video flows."""

    @classmethod
    def of(cls, p: JoinPass) -> PortalVideoPassResponse:
        return cls(room=p.room, token=p.token, identity=p.identity, simulated=p.simulated)


@router.get("", **LOOK)
async def video_visits(
    tenant_id: UUID,
    video: Video,
    contact_id: UUID | None = None,
    appointment_id: UUID | None = None,
) -> PortalVideoVisitsResponse:
    found = await video.visits.visits(
        tenant_id, contact_id=contact_id, appointment_id=appointment_id
    )
    return PortalVideoVisitsResponse(
        available=video.visits.available, visits=[PortalVideoVisitModel.of(v) for v in found]
    )


@router.post("", status_code=201, **RUN)
async def start_video_visit(
    tenant_id: UUID, body: PortalVideoStartRequest, video: Video
) -> PortalVideoStartedResponse:
    started = await video.visits.start(
        tenant_id,
        video.user_id,
        body.contact_id,
        appointment_id=body.appointment_id,
        send_by=body.send_by,
    )
    return PortalVideoStartedResponse.of(started)


@router.post("/{visit_id}/link", **RUN)
async def new_video_link(
    tenant_id: UUID, visit_id: UUID, body: PortalVideoLinkRequest, video: Video
) -> PortalVideoStartedResponse:
    """A new link for the patient; the old one stops."""
    started = await video.visits.send_again(
        tenant_id, video.user_id, visit_id, send_by=body.send_by
    )
    return PortalVideoStartedResponse.of(started)


@router.post("/{visit_id}/join", **RUN)
async def join_video_visit(
    tenant_id: UUID, visit_id: UUID, video: Video
) -> PortalVideoPassResponse:
    return PortalVideoPassResponse.of(
        await video.visits.staff_join(tenant_id, video.user_id, visit_id)
    )


@router.post("/{visit_id}/end", **RUN)
async def end_video_visit(tenant_id: UUID, visit_id: UUID, video: Video) -> PortalVideoVisitModel:
    """Closes the room for everyone and stops the patient's link."""
    return PortalVideoVisitModel.of(await video.visits.end(tenant_id, video.user_id, visit_id))


class PortalVideoJoinRequest(BaseModel):
    token: str = Field(min_length=10, max_length=200)


@public_router.post("/join")
async def patient_join_video(
    tenant_id: UUID, body: PortalVideoJoinRequest, visits: PublicVideo
) -> PortalVideoPassResponse:
    """The patient joins from their link (the token is sent in the body, never the path)."""
    return PortalVideoPassResponse.of(await visits.patient_join(tenant_id, body.token))
