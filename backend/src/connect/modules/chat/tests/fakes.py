"""In-memory stand-ins for team chat's ports. Made-up people only."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from connect.modules.chat.application.ports import Person
from connect.modules.chat.domain.model import (
    Channel,
    ChatSettings,
    Guest,
    Member,
    Notification,
    Post,
)
from connect.platform.common.errors import NotFoundError


class MemoryChat:
    def __init__(self) -> None:
        self.saved_settings: dict[UUID, ChatSettings] = {}
        self.channels: dict[UUID, Channel] = {}
        self.members_by: dict[tuple[UUID, UUID], Member] = {}
        self.posts_by: dict[UUID, Post] = {}
        self.notices: set[tuple[UUID, UUID]] = set()
        self.guests_by: dict[UUID, Guest] = {}
        self.notes: dict[UUID, Notification] = {}

    async def settings(self, tenant_id: UUID) -> ChatSettings:
        return self.saved_settings.get(tenant_id, ChatSettings(tenant_id=tenant_id))

    async def save_settings(self, settings: ChatSettings) -> None:
        self.saved_settings[settings.tenant_id] = settings

    async def channel(self, tenant_id: UUID, channel_id: UUID) -> Channel | None:
        found = self.channels.get(channel_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def channels_of(self, tenant_id: UUID, who: UUID) -> list[tuple[Channel, Member]]:
        return [
            (self.channels[c], m)
            for (c, w), m in self.members_by.items()
            if w == who and self.channels[c].tenant_id == tenant_id
        ]

    async def open_channels(self, tenant_id: UUID) -> list[Channel]:
        return [
            c
            for c in self.channels.values()
            if c.tenant_id == tenant_id and c.kind == "channel" and not c.private and not c.archived
        ]

    async def record_channel(
        self, tenant_id: UUID, record_type: str, record_id: UUID, audience: str
    ) -> Channel | None:
        return next(
            (
                c
                for c in self.channels.values()
                if c.tenant_id == tenant_id
                and c.record_type == record_type
                and c.record_id == record_id
                and c.audience == audience
            ),
            None,
        )

    async def about(self, tenant_id: UUID, record_type: str, record_id: UUID) -> list[Channel]:
        return [
            c
            for c in self.channels.values()
            if c.tenant_id == tenant_id
            and c.record_type == record_type
            and c.record_id == record_id
        ]

    async def name_taken(self, tenant_id: UUID, name: str, *, but: UUID | None) -> bool:
        return any(
            c.tenant_id == tenant_id
            and c.kind == "channel"
            and c.name.lower() == name.lower()
            and c.id != but
            for c in self.channels.values()
        )

    async def direct_between(self, tenant_id: UUID, people: frozenset[UUID]) -> Channel | None:
        for c in self.channels.values():
            if (
                c.tenant_id == tenant_id
                and c.kind == "direct"
                and frozenset(m.who for m in await self.members(c.id)) == people
            ):
                return c
        return None

    async def add_channel(self, channel: Channel) -> None:
        self.channels[channel.id] = channel

    async def save_channel(self, channel: Channel) -> None:
        self.channels[channel.id] = channel

    async def members(self, channel_id: UUID) -> list[Member]:
        return [m for (c, _), m in self.members_by.items() if c == channel_id]

    async def member(self, channel_id: UUID, who: UUID) -> Member | None:
        return self.members_by.get((channel_id, who))

    async def add_member(self, member: Member) -> None:
        self.members_by[(member.channel_id, member.who)] = member

    async def save_member(self, member: Member) -> None:
        self.members_by[(member.channel_id, member.who)] = member

    async def remove_member(self, channel_id: UUID, who: UUID) -> None:
        self.members_by.pop((channel_id, who), None)

    async def add_post(self, post: Post) -> None:
        self.posts_by[post.id] = post

    async def save_post(self, post: Post) -> None:
        self.posts_by[post.id] = post

    async def post(self, tenant_id: UUID, post_id: UUID) -> Post | None:
        found = self.posts_by.get(post_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def posts(self, channel_id: UUID, *, before: datetime | None, limit: int) -> list[Post]:
        found = [
            p
            for p in self.posts_by.values()
            if p.channel_id == channel_id and (before is None or p.created_at < before)
        ]
        return sorted(found, key=lambda p: p.created_at, reverse=True)[:limit]

    async def last_posts(self, channel_ids: Sequence[UUID]) -> Mapping[UUID, datetime]:
        last: dict[UUID, datetime] = {}
        for p in self.posts_by.values():
            if p.channel_id in channel_ids:
                last[p.channel_id] = max(last.get(p.channel_id, p.created_at), p.created_at)
        return last

    async def unread_counts(
        self, tenant_id: UUID, who: UUID, channel_ids: Sequence[UUID]
    ) -> Mapping[UUID, int]:
        counts: dict[UUID, int] = {}
        for p in self.posts_by.values():
            member = self.members_by.get((p.channel_id, who))
            if (
                p.channel_id in channel_ids
                and member is not None
                and p.author != who
                and not p.deleted
                and not member.has_read(p.created_at)
            ):
                counts[p.channel_id] = counts.get(p.channel_id, 0) + 1
        return counts

    async def search(
        self, tenant_id: UUID, channel_ids: Sequence[UUID], text: str, *, limit: int
    ) -> list[Post]:
        return [
            p
            for p in self.posts_by.values()
            if p.channel_id in channel_ids and not p.deleted and text.lower() in p.body.lower()
        ][:limit]

    async def recent_posts(
        self, tenant_id: UUID, *, since: datetime, until: datetime
    ) -> list[Post]:
        return sorted(
            (
                p
                for p in self.posts_by.values()
                if p.tenant_id == tenant_id and since <= p.created_at <= until and not p.deleted
            ),
            key=lambda p: p.created_at,
        )

    async def noticed(self, post_id: UUID) -> frozenset[UUID]:
        return frozenset(w for p, w in self.notices if p == post_id)

    async def add_notice(self, tenant_id: UUID, post_id: UUID, who: UUID, at: datetime) -> None:
        self.notices.add((post_id, who))

    async def guest(self, tenant_id: UUID, guest_id: UUID) -> Guest | None:
        return self.guests_by.get(guest_id)

    async def guest_by_email(self, tenant_id: UUID, email: str) -> Guest | None:
        return next((g for g in self.guests_by.values() if g.email == email), None)

    async def add_guest(self, guest: Guest) -> None:
        self.guests_by[guest.id] = guest

    async def guests(self, ids: Sequence[UUID]) -> Mapping[UUID, Guest]:
        return {i: self.guests_by[i] for i in ids if i in self.guests_by}

    async def guest_channels(self, guest_id: UUID) -> list[UUID]:
        return [c for (c, w) in self.members_by if w == guest_id]

    async def add_notification(self, notification: Notification) -> None:
        self.notes[notification.id] = notification

    async def notifications(
        self, tenant_id: UUID, user_id: UUID, *, unread_only: bool, limit: int
    ) -> list[Notification]:
        found = [
            n
            for n in self.notes.values()
            if n.user_id == user_id and (not unread_only or n.read_at is None)
        ]
        return sorted(found, key=lambda n: n.created_at, reverse=True)[:limit]

    async def unread_notifications(self, tenant_id: UUID, user_id: UUID) -> int:
        return sum(1 for n in self.notes.values() if n.user_id == user_id and n.read_at is None)

    async def read_notifications(
        self, tenant_id: UUID, user_id: UUID, ids: Sequence[UUID] | None, at: datetime
    ) -> int:
        count = 0
        for n in list(self.notes.values()):
            if n.user_id == user_id and n.read_at is None and (ids is None or n.id in ids):
                self.notes[n.id] = replace(n, read_at=at)
                count += 1
        return count

    async def delete_notification(
        self, tenant_id: UUID, user_id: UUID, notification_id: UUID
    ) -> bool:
        found = self.notes.get(notification_id)
        if found is None or found.user_id != user_id:
            return False
        del self.notes[notification_id]
        return True


class FixedPeople:
    def __init__(self, people: Sequence[Person]) -> None:
        self._people = list(people)

    async def everyone(self, tenant_id: UUID) -> list[Person]:
        return list(self._people)


class MemoryLinks:
    def __init__(self) -> None:
        self.issued: dict[str, tuple[UUID, UUID, UUID]] = {}
        self.withdrawn: set[UUID] = set()
        self._n = 0

    async def issue(
        self, tenant_id: UUID, *, guest_id: UUID, channel_id: UUID, days: int, by: UUID
    ) -> tuple[UUID, str]:
        self._n += 1
        link_id = UUID(int=10_000 + self._n)
        token = f"token-{self._n}"
        self.issued[token] = (link_id, guest_id, channel_id)
        return link_id, token

    async def open(self, tenant_id: UUID, token: str) -> tuple[UUID, UUID]:
        found = self.issued.get(token)
        if found is None or found[0] in self.withdrawn:
            raise NotFoundError("this link does not open")
        return found[1], found[2]

    async def withdraw(self, tenant_id: UUID, by: UUID, link_id: UUID) -> None:
        self.withdrawn.add(link_id)


class SentMail:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    def send(self, *, to: str, subject: str, body: str) -> str:
        self.sent.append((to, subject, body))
        return f"mail-{len(self.sent)}"
