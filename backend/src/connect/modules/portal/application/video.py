"""Video visits on the `VideoRooms` port (Twilio Video when the owner's account is set up, a
local fake on a developer's machine, otherwise off).

A staff member starts a visit from a patient's record or an appointment: a room is opened
and the patient gets a secure link, sent by text or email through `messaging` (consent
asked as for any message) or handed to the staff member to give. The patient joins from the
link, with no sign-in; the link works for a day and only while the visit is open. The staff
member joins from the app and ends the visit, which closes the room and stops the link.
Nothing of the call is recorded or kept: only when the visit started, was joined and ended.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID, uuid4

from connect.integrations.ports import OutsideSystemError, VideoRooms
from connect.modules.portal.application.links import LinkRefused, SecureLinkService
from connect.modules.portal.application.ports import OnFile
from connect.modules.portal.domain.video import (
    LINK_DAYS,
    MAX_PEOPLE,
    PASS_MINUTES,
    VIDEO_PURPOSE,
    VIDEO_RECORD,
    VideoVisit,
    room_name,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)


def _utcnow() -> datetime:
    return datetime.now(UTC)


class VideoVisitStore(Protocol):
    async def add(self, visit: VideoVisit) -> None: ...
    async def save(self, visit: VideoVisit) -> None: ...
    async def get(self, tenant_id: UUID, visit_id: UUID) -> VideoVisit | None: ...
    async def of_contact(
        self, tenant_id: UUID, contact_id: UUID, *, limit: int
    ) -> list[VideoVisit]: ...
    async def of_appointment(self, tenant_id: UUID, appointment_id: UUID) -> list[VideoVisit]: ...


class VideoPatients(Protocol):
    async def on_file(self, tenant_id: UUID, contact_id: UUID) -> OnFile: ...


class VideoLinkSender(Protocol):
    """The patient's link by text or email, through `messaging`."""

    async def send_link(
        self,
        tenant_id: UUID,
        contact_id: UUID,
        kind: str,
        address: str,
        url: str,
        visit_id: UUID,
        by: UUID,
    ) -> bool: ...


@dataclass(frozen=True, slots=True)
class StartedVisit:
    visit: VideoVisit
    link: str
    """The patient's link, shown once to the staff member."""
    sent: bool


@dataclass(frozen=True, slots=True)
class JoinPass:
    room: str
    token: str
    identity: str
    simulated: bool
    """A developer's machine: the pass is the local fake's, and no video flows."""


class VideoVisits:
    def __init__(
        self,
        store: VideoVisitStore,
        rooms: VideoRooms | None,
        links: SecureLinkService,
        patients: VideoPatients,
        sender: VideoLinkSender | None,
        *,
        join_url: Callable[[UUID], str],
        simulated: bool = False,
        clock: Callable[[], datetime] = _utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._rooms = rooms
        self._links = links
        self._patients = patients
        self._sender = sender
        self._join_url = join_url
        self._simulated = simulated
        self._now = clock
        self._new_id = new_id

    @property
    def available(self) -> bool:
        return self._rooms is not None

    def _video(self) -> VideoRooms:
        if self._rooms is None:
            raise ServiceUnavailableError(
                "Video visits are off: they need the owner's Twilio Video account."
            )
        return self._rooms

    async def visits(
        self,
        tenant_id: UUID,
        *,
        contact_id: UUID | None = None,
        appointment_id: UUID | None = None,
    ) -> list[VideoVisit]:
        if appointment_id is not None:
            return await self._store.of_appointment(tenant_id, appointment_id)
        if contact_id is not None:
            return await self._store.of_contact(tenant_id, contact_id, limit=50)
        raise ValidationError("name the patient or the appointment")

    async def start(
        self,
        tenant_id: UUID,
        by: UUID,
        contact_id: UUID,
        *,
        appointment_id: UUID | None = None,
        send_by: str = "none",
    ) -> StartedVisit:
        rooms = self._video()
        on_file = await self._patients.on_file(tenant_id, contact_id)
        if not on_file.found:
            raise NotFoundError("that contact is not in your records")
        address = self._address(on_file, send_by)
        if any(v.open for v in await self._store.of_contact(tenant_id, contact_id, limit=20)):
            raise ConflictError("a video visit is already open for this patient; end it first")
        visit_id = self._new_id()
        name = room_name(visit_id)
        try:
            room = await asyncio.to_thread(
                lambda: rooms.open_room(name=name, max_people=MAX_PEOPLE)
            )
        except OutsideSystemError as exc:
            raise ServiceUnavailableError("the video room could not be opened; try again") from exc
        visit = VideoVisit(
            id=visit_id,
            tenant_id=tenant_id,
            contact_id=contact_id,
            appointment_id=appointment_id,
            room_name=name,
            room_id=room.id,
            link_id=None,
            status="open",
            created_at=self._now(),
            created_by=by,
        )
        await self._store.add(visit)
        return await self._new_link(visit, by, send_by, address)

    async def send_again(
        self, tenant_id: UUID, by: UUID, visit_id: UUID, *, send_by: str = "none"
    ) -> StartedVisit:
        """A new link (the old one stops), sent or shown."""
        visit = await self._open_visit(tenant_id, visit_id)
        on_file = await self._patients.on_file(tenant_id, visit.contact_id)
        address = self._address(on_file, send_by)
        if visit.link_id is not None:
            await self._links.withdraw(tenant_id, by, visit.link_id)
        return await self._new_link(visit, by, send_by, address)

    async def staff_join(self, tenant_id: UUID, by: UUID, visit_id: UUID) -> JoinPass:
        visit = await self._open_visit(tenant_id, visit_id)
        return await self._pass(visit, f"staff-{by.hex[-12:]}")

    async def end(self, tenant_id: UUID, by: UUID, visit_id: UUID) -> VideoVisit:
        visit = await self._get(tenant_id, visit_id)
        if not visit.open:
            return visit
        if self._rooms is not None and visit.room_id:
            rooms = self._rooms
            # The room ends by itself when everyone leaves; the visit ends here anyway.
            with contextlib.suppress(OutsideSystemError):
                await asyncio.to_thread(rooms.close_room, visit.room_id)
        if visit.link_id is not None:
            await self._links.withdraw(tenant_id, by, visit.link_id)
        ended = replace(visit, status="ended", ended_at=self._now(), ended_by=by)
        await self._store.save(ended)
        return ended

    async def patient_join(self, tenant_id: UUID, token: str) -> JoinPass:
        try:
            link = await self._links.open(tenant_id, token, VIDEO_PURPOSE)
        except LinkRefused as refused:
            raise NotFoundError(str(refused)) from refused
        if link.record_type != VIDEO_RECORD:
            raise NotFoundError("this link does not open")
        visit = await self._store.get(tenant_id, link.record_id)
        if visit is None or not visit.open or visit.link_id != link.id:
            raise NotFoundError("this video visit has ended")
        if visit.joined_at is None:
            await self._store.save(replace(visit, joined_at=self._now()))
        return await self._pass(visit, f"patient-{visit.id.hex[:12]}")

    # -- plumbing -------------------------------------------------------------------------

    @staticmethod
    def _address(on_file: OnFile, send_by: str) -> str:
        if send_by == "none":
            return ""
        if send_by not in ("text", "email"):
            raise ValidationError("send the link by text or email, or show it to give yourself")
        address = on_file.text if send_by == "text" else on_file.email
        if not address:
            what = "mobile phone" if send_by == "text" else "email"
            raise ValidationError(f"there is no {what} on file")
        return address

    async def _new_link(
        self, visit: VideoVisit, by: UUID, send_by: str, address: str
    ) -> StartedVisit:
        issued = await self._links.issue(
            visit.tenant_id,
            purpose=VIDEO_PURPOSE,
            contact_id=visit.contact_id,
            record_type=VIDEO_RECORD,
            record_id=visit.id,
            days=LINK_DAYS,
            single_use=False,
            by=by,
            by_module="portal",
        )
        linked = replace(visit, link_id=issued.link.id)
        await self._store.save(linked)
        url = f"{self._join_url(visit.tenant_id)}#t={issued.token}"
        sent = False
        if send_by in ("text", "email"):
            if self._sender is None:
                raise ConflictError("patient messaging is not connected yet; give the link instead")
            sent = await self._sender.send_link(
                visit.tenant_id, visit.contact_id, send_by, address, url, visit.id, by
            )
        return StartedVisit(visit=linked, link=url, sent=sent)

    async def _get(self, tenant_id: UUID, visit_id: UUID) -> VideoVisit:
        visit = await self._store.get(tenant_id, visit_id)
        if visit is None:
            raise NotFoundError("video visit not found")
        return visit

    async def _open_visit(self, tenant_id: UUID, visit_id: UUID) -> VideoVisit:
        visit = await self._get(tenant_id, visit_id)
        if not visit.open:
            raise ConflictError("this video visit has ended")
        return visit

    async def _pass(self, visit: VideoVisit, identity: str) -> JoinPass:
        rooms = self._video()
        try:
            token = await asyncio.to_thread(
                lambda: rooms.join_pass(
                    room=visit.room_name, identity=identity, minutes=PASS_MINUTES
                )
            )
        except OutsideSystemError as exc:
            raise ServiceUnavailableError("the video visit could not be joined; try again") from exc
        return JoinPass(
            room=visit.room_name, token=token, identity=identity, simulated=self._simulated
        )
