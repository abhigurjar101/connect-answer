"""In-memory stand-ins for chat's files, pictures, presence, the website widget, the
CAPTCHA and the texted code. Made-up people only; nothing leaves the machine."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from uuid import UUID, uuid4

from connect.modules.chat.domain.extras import ChatFile, WebsiteCheck, WebsiteSettings
from connect.platform.common.errors import NotFoundError


class MemoryExtras:
    def __init__(self) -> None:
        self.files: dict[UUID, ChatFile] = {}
        self.pictures_by_channel: dict[UUID, UUID] = {}
        self.seen_at: dict[tuple[UUID, UUID], datetime] = {}
        self.websites: dict[UUID, WebsiteSettings] = {}
        self.checks: dict[UUID, WebsiteCheck] = {}
        self.website_guests: set[UUID] = set()

    async def add_file(self, file: ChatFile) -> None:
        self.files[file.id] = file

    async def file(self, tenant_id: UUID, file_id: UUID) -> ChatFile | None:
        found = self.files.get(file_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def files_of(self, post_ids: Sequence[UUID]) -> Mapping[UUID, list[ChatFile]]:
        found: dict[UUID, list[ChatFile]] = {}
        for file in self.files.values():
            if file.post_id in post_ids:
                found.setdefault(file.post_id, []).append(file)
        return found

    async def picture(self, channel_id: UUID) -> UUID | None:
        return self.pictures_by_channel.get(channel_id)

    async def pictures(self, channel_ids: Sequence[UUID]) -> frozenset[UUID]:
        return frozenset(c for c in channel_ids if c in self.pictures_by_channel)

    async def set_picture(
        self, tenant_id: UUID, channel_id: UUID, document_id: UUID | None, by: UUID, at: datetime
    ) -> None:
        if document_id is None:
            self.pictures_by_channel.pop(channel_id, None)
        else:
            self.pictures_by_channel[channel_id] = document_id

    async def seen(self, tenant_id: UUID, who: UUID, at: datetime) -> None:
        self.seen_at[(tenant_id, who)] = at

    async def online(self, tenant_id: UUID, since: datetime) -> frozenset[UUID]:
        return frozenset(w for (t, w), at in self.seen_at.items() if t == tenant_id and at >= since)

    async def website(self, tenant_id: UUID) -> WebsiteSettings:
        return self.websites.get(tenant_id, WebsiteSettings(tenant_id=tenant_id))

    async def save_website(self, settings: WebsiteSettings) -> None:
        self.websites[settings.tenant_id] = settings

    async def add_check(self, check: WebsiteCheck) -> None:
        self.checks[check.id] = check

    async def check(self, tenant_id: UUID, check_id: UUID) -> WebsiteCheck | None:
        return self.checks.get(check_id)

    async def save_check(self, check: WebsiteCheck) -> None:
        self.checks[check.id] = replace(check)

    async def checks_since(self, tenant_id: UUID, phone_hash: bytes, since: datetime) -> int:
        return sum(
            1
            for c in self.checks.values()
            if c.tenant_id == tenant_id and c.phone_hash == phone_hash and c.created_at >= since
        )

    async def mark_website_guest(self, guest_id: UUID) -> None:
        self.website_guests.add(guest_id)


class MemoryFiles:
    def __init__(self) -> None:
        self.kept: dict[UUID, bytes] = {}

    async def keep(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        channel_id: UUID,
        name: str,
        content_type: str,
        data: bytes,
    ) -> UUID:
        document_id = uuid4()
        self.kept[document_id] = data
        return document_id

    async def open(self, tenant_id: UUID, document_id: UUID) -> bytes:
        if document_id not in self.kept:
            raise NotFoundError("document not found")
        return self.kept[document_id]


class TickBox:
    """The CAPTCHA: only the ticked box's token passes."""

    name = "fake"
    site_key = ""

    def verify(self, *, token: str, caller: str) -> bool:
        return token == "ticked"


class Texts:
    def __init__(self) -> None:
        self.codes: list[tuple[str, str]] = []

    async def send_code(self, tenant_id: UUID, *, phone: str, code: str, check_id: UUID) -> bool:
        self.codes.append((phone, code))
        return True
