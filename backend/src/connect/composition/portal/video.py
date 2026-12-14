"""Video visits (`portal`), wired: the `VideoRooms` port, the shared secure-link service,
the patient's address on file, and the link sent through `messaging`.

The rooms are Twilio Video when the owner has turned it on (`twilio_video`) and its account
and API key are set; on a developer's machine a local fake stands in (no video flows);
anywhere else video visits are off and the screen says so.
"""

from __future__ import annotations

from collections.abc import Callable
from uuid import UUID

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from connect.composition.messaging.wiring import messaging_services
from connect.composition.orders.wiring import FormPeople
from connect.composition.portal.pro import SENT_STATES
from connect.composition.portal.wiring import PortalPatients
from connect.integrations.ports import OutsideSystemError, VideoRooms
from connect.integrations.video.fake import FakeVideoRooms
from connect.integrations.video.twilio_video import TwilioVideoRooms
from connect.modules.messaging.application.service import MessagingService
from connect.modules.messaging.domain.messages import Outgoing
from connect.modules.portal.api.video_routes import VideoRuntime
from connect.modules.portal.application.links import SecureLinkService
from connect.modules.portal.application.video import VideoVisits
from connect.modules.portal.infrastructure.repository import SqlLinkStore
from connect.modules.portal.infrastructure.video_repository import SqlVideoVisitStore
from connect.platform.config.settings import Settings

log = structlog.get_logger()


def build_video_rooms(settings: Settings) -> VideoRooms | None:
    if (
        settings.twilio_video
        and settings.twilio_account_sid
        and settings.twilio_api_key_sid
        and settings.twilio_api_key_secret
    ):
        secret = settings.twilio_api_key_secret
        return TwilioVideoRooms(
            account_sid=settings.twilio_account_sid,
            api_key_sid=settings.twilio_api_key_sid,
            api_key_secret=lambda: secret,
        )
    return FakeVideoRooms() if settings.env == "local" else None


class VideoLinkTexts:
    """The patient's video link by text or email, through `messaging`, which asks the
    contact's consent as for any message. The link's words are not kept."""

    def __init__(self, session: AsyncSession, messaging: MessagingService) -> None:
        self._messaging = messaging
        self._people = FormPeople(session)

    async def send_link(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        kind: str,
        address: str,
        url: str,
        visit_id: UUID,
        by: UUID,
    ) -> bool:
        name = (await self._people.organization(tenant_id, None)).name or "Your provider"
        try:
            message = await self._messaging.send(
                Outgoing(
                    tenant_id=tenant_id,
                    channel="text" if kind == "text" else "email",
                    contact_id=contact_id,
                    address=address,
                    body=f"{name} is ready for your video visit. Join here: {url}",
                    purpose="care",
                    module="portal",
                    idempotency_key=f"portal:video:{visit_id}:{url[-12:]}",
                    record_type="portal_video_visit",
                    record_id=visit_id,
                    audience="contact",
                    sent_by=by,
                    key=f"video:{visit_id}:{url[-12:]}",
                    keep_words=False,
                )
            )
        except OutsideSystemError:
            log.info("portal.video_link_not_sent", visit_id=str(visit_id))
            return False
        return message.status in SENT_STATES


def video_url(settings: Settings) -> Callable[[UUID], str]:
    base = settings.web_base_url.rstrip("/")
    return lambda tenant_id: f"{base}/p/video/{tenant_id}"


def build_video_runtime(settings: Settings) -> VideoRuntime:
    rooms = build_video_rooms(settings)
    simulated = isinstance(rooms, FakeVideoRooms)
    messaging = messaging_services(settings)
    url = video_url(settings)

    def visits(session: AsyncSession) -> VideoVisits:
        return VideoVisits(
            SqlVideoVisitStore(session),
            rooms,
            SecureLinkService(SqlLinkStore(session)),
            PortalPatients(session),
            VideoLinkTexts(session, messaging(session)),
            join_url=url,
            simulated=simulated,
        )

    return VideoRuntime(visits=visits)
