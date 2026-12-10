"""Team chat use cases. The route has checked the person's permission (`chat.use`, and
`chat.outside` to invite someone from outside); here a channel's own rules are kept: who
belongs, who is its admin, and that a person changes only their own messages."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

from connect.modules.chat.application.ports import (
    ChatStore,
    GuestLinks,
    Mailer,
    Person,
    StaffPeople,
)
from connect.modules.chat.domain.model import (
    AUDIENCE_TITLE,
    GUEST_LINK_DAYS,
    MAX_MEMBERS_AT_ONCE,
    NOTICE_LOOKBACK,
    RECORD_TYPES,
    Audience,
    Channel,
    ChatSettings,
    Guest,
    Member,
    MemberKind,
    Notification,
    Post,
    clean_audience,
    clean_body,
    clean_email,
    clean_guest_name,
    clean_name,
    clean_notice_minutes,
    clean_record_type,
    clean_search,
    clean_topic,
    direct_people,
    needs_notice,
    record_channel_name,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)

GONE = "(no longer here)"


def _utcnow() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class MemberView:
    member: Member
    name: str


@dataclass(frozen=True, slots=True)
class ChannelView:
    channel: Channel
    me: Member | None
    title: str
    """The channel's name; for a direct conversation, the other people's names."""
    unread: int = 0
    last_post_at: datetime | None = None
    members: tuple[MemberView, ...] = ()


@dataclass(frozen=True, slots=True)
class PostView:
    post: Post
    author_name: str
    channel_title: str = ""


@dataclass(frozen=True, slots=True)
class GuestInvite:
    guest: Guest
    link: str
    emailed: bool


@dataclass(frozen=True, slots=True)
class GuestRoom:
    """What an outside member's link opens: one channel."""

    guest: Guest
    channel: Channel
    member: Member


class ChatService:
    def __init__(
        self,
        store: ChatStore,
        people: StaffPeople,
        *,
        links: GuestLinks | None = None,
        mailer: Mailer | None = None,
        app_url: str = "",
        clock: Callable[[], datetime] = _utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._people = people
        self._links = links
        self._mailer = mailer
        self._app_url = app_url.rstrip("/")
        self._now = clock
        self._new_id = new_id

    # -- names --------------------------------------------------------------------------

    async def people(self, tenant_id: UUID) -> list[Person]:
        return sorted(await self._people.everyone(tenant_id), key=lambda p: p.name.lower())

    async def _names(self, tenant_id: UUID, members: Sequence[Member]) -> dict[UUID, str]:
        staff = {p.user_id: p.name for p in await self._people.everyone(tenant_id)}
        guests = await self._store.guests([m.who for m in members if m.kind == "guest"])
        names: dict[UUID, str] = {}
        for m in members:
            if m.kind == "guest":
                guest = guests.get(m.who)
                names[m.who] = f"{guest.name} (outside)" if guest else GONE
            else:
                names[m.who] = staff.get(m.who, GONE)
        return names

    def _title(self, channel: Channel, names: dict[UUID, str], me: UUID) -> str:
        if channel.kind == "channel":
            return channel.name
        others = sorted(name for who, name in names.items() if who != me)
        return ", ".join(others) or "Just you"

    # -- channels -----------------------------------------------------------------------

    async def _channel(self, tenant_id: UUID, channel_id: UUID) -> Channel:
        channel = await self._store.channel(tenant_id, channel_id)
        if channel is None or channel.tenant_id != tenant_id:
            raise NotFoundError("channel not found")
        return channel

    async def _member(self, channel: Channel, who: UUID) -> Member:
        member = await self._store.member(channel.id, who)
        if member is None:
            raise PermissionDeniedError("you are not in this conversation")
        return member

    async def _admin(self, channel: Channel, who: UUID) -> Member:
        member = await self._member(channel, who)
        if channel.kind != "channel":
            raise ValidationError("a direct conversation has no admins")
        if member.role != "admin":
            raise PermissionDeniedError("only the channel's admins may do this")
        return member

    async def _readable(self, channel: Channel, who: UUID) -> Member | None:
        member = await self._store.member(channel.id, who)
        if member is None and (channel.private or channel.kind == "direct"):
            raise PermissionDeniedError("you are not in this conversation")
        return member

    async def channels(self, tenant_id: UUID, me: UUID) -> list[ChannelView]:
        """My channels and direct conversations: favourites first, then the latest. A
        record's own conversations (a patient's or an order's) are left out: they open
        from the record."""
        mine = [
            (channel, member)
            for channel, member in await self._store.channels_of(tenant_id, me)
            if channel.record_id is None
        ]
        ids = [channel.id for channel, _ in mine]
        unread = await self._store.unread_counts(tenant_id, me, ids)
        last = await self._store.last_posts(ids)
        views: list[ChannelView] = []
        for channel, member in mine:
            names: dict[UUID, str] = {}
            if channel.kind == "direct":
                names = await self._names(tenant_id, await self._store.members(channel.id))
            views.append(
                ChannelView(
                    channel=channel,
                    me=member,
                    title=self._title(channel, names, me),
                    unread=unread.get(channel.id, 0),
                    last_post_at=last.get(channel.id),
                )
            )
        floor = datetime.min.replace(tzinfo=UTC)
        views.sort(key=lambda v: v.last_post_at or v.channel.created_at or floor, reverse=True)
        views.sort(key=lambda v: (v.channel.archived, not (v.me and v.me.favourite)))
        return views

    async def browse(self, tenant_id: UUID, me: UUID) -> list[ChannelView]:
        """Open channels I am not in, to join."""
        mine = {channel.id for channel, _ in await self._store.channels_of(tenant_id, me)}
        return [
            ChannelView(channel=c, me=None, title=c.name)
            for c in await self._store.open_channels(tenant_id)
            if c.id not in mine and c.record_id is None
        ]

    async def about(
        self, tenant_id: UUID, me: UUID, record_type: str, record_id: UUID
    ) -> list[ChannelView]:
        """The channels about one record that I may read: those I am in and the open ones."""
        views: list[ChannelView] = []
        for channel in await self._store.about(tenant_id, record_type, record_id):
            member = await self._store.member(channel.id, me)
            if member is None and channel.private:
                continue
            views.append(ChannelView(channel=channel, me=member, title=channel.name))
        return views

    async def channel(self, tenant_id: UUID, me: UUID, channel_id: UUID) -> ChannelView:
        channel = await self._channel(tenant_id, channel_id)
        member = await self._readable(channel, me)
        members = await self._store.members(channel.id)
        names = await self._names(tenant_id, members)
        views = tuple(
            MemberView(m, names.get(m.who, GONE))
            for m in sorted(members, key=lambda m: (m.role != "admin", names.get(m.who, "")))
        )
        return ChannelView(
            channel=channel, me=member, title=self._title(channel, names, me), members=views
        )

    async def _known_staff(self, tenant_id: UUID, ids: Sequence[UUID]) -> dict[UUID, Person]:
        everyone = {p.user_id: p for p in await self._people.everyone(tenant_id)}
        missing = [who for who in ids if who not in everyone]
        if missing:
            raise ValidationError("someone chosen is not in your organization")
        return {who: everyone[who] for who in ids}

    async def create_channel(
        self,
        tenant_id: UUID,
        me: UUID,
        *,
        name: str,
        topic: str = "",
        private: bool = False,
        members: Sequence[UUID] = (),
        record_type: str = "",
        record_id: UUID | None = None,
        audience: Audience | None = None,
    ) -> Channel:
        """A channel; one about a record (a patient) names the record and whether it is
        the team's own or with outside people."""
        cleaned = clean_name(name)
        if (record_type or record_id or audience) and not (
            record_type in RECORD_TYPES and record_id is not None and audience is not None
        ):
            raise ValidationError("a channel about a record names the record and its audience")
        if (
            record_id is not None
            and audience is not None
            and await self._store.record_channel(tenant_id, record_type, record_id, audience)
        ):
            raise ConflictError("this record already has that conversation; open it instead")
        if await self._store.name_taken(tenant_id, cleaned, but=None):
            raise ConflictError("a channel with this name already exists")
        others = [who for who in dict.fromkeys(members) if who != me]
        if len(others) > MAX_MEMBERS_AT_ONCE:
            raise ValidationError(f"add at most {MAX_MEMBERS_AT_ONCE} people at once")
        await self._known_staff(tenant_id, others)
        now = self._now()
        channel = Channel(
            id=self._new_id(),
            tenant_id=tenant_id,
            kind="channel",
            name=cleaned,
            topic=clean_topic(topic),
            private=private,
            created_at=now,
            created_by=me,
            record_type=record_type if record_id is not None else "",
            record_id=record_id,
            audience=audience,
        )
        await self._store.add_channel(channel)
        await self._store.add_member(
            Member(channel.id, me, "staff", "admin", now, last_read_at=now)
        )
        for who in others:
            await self._store.add_member(Member(channel.id, who, "staff", "member", now))
            await self._notify(tenant_id, who, "added", f"You were added to {cleaned}", channel.id)
        return channel

    async def record_channel(
        self, tenant_id: UUID, me: UUID, record_type: str, record_id: UUID
    ) -> ChannelView:
        """The team conversation of a patient or an order (the old "My Team" tab)."""
        return await self.record_conversation(tenant_id, me, record_type, record_id, "team")

    async def record_conversation(
        self, tenant_id: UUID, me: UUID, record_type: str, record_id: UUID, audience: str
    ) -> ChannelView:
        """A record's team or external conversation: the one there is (at most one of each
        per record), or a new one made the first time anyone opens it. It is private, so it
        is not in the team chat list or the channel browser; whoever opens it from the
        record joins it (the first one as its admin, who may invite outside members to the
        external one). An archived one is only read."""
        kind = clean_record_type(record_type)
        scope = clean_audience(audience)
        channel = await self._store.record_channel(tenant_id, kind, record_id, scope)
        now = self._now()
        if channel is None:
            channel = Channel(
                id=self._new_id(),
                tenant_id=tenant_id,
                kind="channel",
                name=record_channel_name(kind, record_id, scope),
                topic="",
                private=True,
                created_at=now,
                created_by=me,
                record_type=kind,
                record_id=record_id,
                audience=scope,
            )
            await self._store.add_channel(channel)
            await self._store.add_member(
                Member(channel.id, me, "staff", "admin", now, last_read_at=now)
            )
        elif await self._store.member(channel.id, me) is None and not channel.archived:
            await self._store.add_member(Member(channel.id, me, "staff", "member", now))
        member = await self._store.member(channel.id, me)
        unread = await self._store.unread_counts(tenant_id, me, [channel.id])
        last = await self._store.last_posts([channel.id])
        return ChannelView(
            channel=channel,
            me=member,
            title=AUDIENCE_TITLE[scope],
            unread=unread.get(channel.id, 0),
            last_post_at=last.get(channel.id),
        )

    async def direct(self, tenant_id: UUID, me: UUID, others: Sequence[UUID]) -> Channel:
        """The direct conversation between these people: the one there is, or a new one."""
        people = direct_people(me, list(others))
        await self._known_staff(tenant_id, [who for who in people if who != me])
        found = await self._store.direct_between(tenant_id, people)
        if found is not None:
            return found
        now = self._now()
        channel = Channel(
            id=self._new_id(),
            tenant_id=tenant_id,
            kind="direct",
            name="",
            topic="",
            private=True,
            created_at=now,
            created_by=me,
        )
        await self._store.add_channel(channel)
        for who in sorted(people):
            await self._store.add_member(
                Member(
                    channel.id, who, "staff", "member", now, last_read_at=now if who == me else None
                )
            )
        return channel

    async def change_channel(
        self, tenant_id: UUID, me: UUID, channel_id: UUID, *, name: str, topic: str, private: bool
    ) -> Channel:
        channel = await self._channel(tenant_id, channel_id)
        await self._admin(channel, me)
        cleaned = clean_name(name)
        if await self._store.name_taken(tenant_id, cleaned, but=channel.id):
            raise ConflictError("a channel with this name already exists")
        changed = replace(channel, name=cleaned, topic=clean_topic(topic), private=private)
        await self._store.save_channel(changed)
        return changed

    async def archive(
        self, tenant_id: UUID, me: UUID, channel_id: UUID, *, archived: bool
    ) -> Channel:
        """Archived channels keep every message and take no new ones; an admin can bring
        one back."""
        channel = await self._channel(tenant_id, channel_id)
        await self._admin(channel, me)
        changed = replace(channel, archived_at=self._now() if archived else None)
        await self._store.save_channel(changed)
        return changed

    async def join(self, tenant_id: UUID, me: UUID, channel_id: UUID) -> None:
        channel = await self._channel(tenant_id, channel_id)
        if channel.kind != "channel" or channel.private or channel.archived:
            raise PermissionDeniedError("ask the channel's admin to add you")
        if await self._store.member(channel.id, me) is None:
            await self._store.add_member(Member(channel.id, me, "staff", "member", self._now()))

    async def leave(self, tenant_id: UUID, me: UUID, channel_id: UUID) -> None:
        channel = await self._channel(tenant_id, channel_id)
        if channel.kind == "direct":
            raise ValidationError("a direct conversation cannot be left; mute its emails instead")
        member = await self._member(channel, me)
        await self._keep_an_admin(channel, member)
        await self._store.remove_member(channel.id, me)

    async def _keep_an_admin(self, channel: Channel, leaving: Member) -> None:
        if leaving.role != "admin":
            return
        admins = [m for m in await self._store.members(channel.id) if m.role == "admin"]
        if len(admins) <= 1:
            raise ValidationError("make someone else an admin first")

    async def add_members(
        self, tenant_id: UUID, me: UUID, channel_id: UUID, people: Sequence[UUID]
    ) -> int:
        channel = await self._channel(tenant_id, channel_id)
        await self._admin(channel, me)
        wanted = list(dict.fromkeys(people))
        if len(wanted) > MAX_MEMBERS_AT_ONCE:
            raise ValidationError(f"add at most {MAX_MEMBERS_AT_ONCE} people at once")
        await self._known_staff(tenant_id, wanted)
        added = 0
        now = self._now()
        for who in wanted:
            if await self._store.member(channel.id, who) is None:
                await self._store.add_member(Member(channel.id, who, "staff", "member", now))
                await self._notify(
                    tenant_id, who, "added", f"You were added to {channel.name}", channel.id
                )
                added += 1
        return added

    async def remove_member(self, tenant_id: UUID, me: UUID, channel_id: UUID, who: UUID) -> None:
        channel = await self._channel(tenant_id, channel_id)
        await self._admin(channel, me)
        member = await self._store.member(channel.id, who)
        if member is None:
            raise NotFoundError("not in this channel")
        await self._keep_an_admin(channel, member)
        await self._store.remove_member(channel.id, who)
        if member.link_id is not None and self._links is not None:
            await self._links.withdraw(tenant_id, me, member.link_id)

    async def set_role(
        self, tenant_id: UUID, me: UUID, channel_id: UUID, who: UUID, *, admin: bool
    ) -> None:
        channel = await self._channel(tenant_id, channel_id)
        await self._admin(channel, me)
        member = await self._store.member(channel.id, who)
        if member is None:
            raise NotFoundError("not in this channel")
        if member.kind == "guest" and admin:
            raise ValidationError("an outside member cannot be an admin")
        if not admin:
            await self._keep_an_admin(channel, member)
        await self._store.save_member(replace(member, role="admin" if admin else "member"))

    async def mine(
        self,
        tenant_id: UUID,
        me: UUID,
        channel_id: UUID,
        *,
        favourite: bool | None = None,
        email_notice: bool | None = None,
    ) -> Member:
        """My own marks on a conversation: favourite, and whether emails come."""
        channel = await self._channel(tenant_id, channel_id)
        member = await self._member(channel, me)
        changed = replace(
            member,
            favourite=member.favourite if favourite is None else favourite,
            email_notice=member.email_notice if email_notice is None else email_notice,
        )
        await self._store.save_member(changed)
        return changed

    # -- posts --------------------------------------------------------------------------

    async def posts(
        self,
        tenant_id: UUID,
        me: UUID,
        channel_id: UUID,
        *,
        before: datetime | None = None,
        limit: int = 50,
    ) -> list[PostView]:
        channel = await self._channel(tenant_id, channel_id)
        await self._readable(channel, me)
        return await self._post_views(tenant_id, channel, before=before, limit=limit)

    async def _post_views(
        self, tenant_id: UUID, channel: Channel, *, before: datetime | None, limit: int
    ) -> list[PostView]:
        found = await self._store.posts(channel.id, before=before, limit=limit)
        names = await self._names(tenant_id, await self._store.members(channel.id))
        authors = await self._author_names(tenant_id, found, names)
        return [PostView(post=self._shown(p), author_name=authors[p.author]) for p in found]

    async def _author_names(
        self, tenant_id: UUID, posts: Sequence[Post], known: dict[UUID, str]
    ) -> dict[UUID, str]:
        names = dict(known)
        missing = [p for p in posts if p.author not in names]
        if missing:
            staff = {p.user_id: p.name for p in await self._people.everyone(tenant_id)}
            guests = await self._store.guests(
                [p.author for p in missing if p.author_kind == "guest"]
            )
            for p in missing:
                if p.author_kind == "guest":
                    guest = guests.get(p.author)
                    names[p.author] = f"{guest.name} (outside)" if guest else GONE
                else:
                    names[p.author] = staff.get(p.author, GONE)
        return names

    @staticmethod
    def _shown(post: Post) -> Post:
        """A deleted message keeps its place but not its words."""
        return replace(post, body="", mentions=()) if post.deleted else post

    async def post(
        self,
        tenant_id: UUID,
        me: UUID,
        channel_id: UUID,
        *,
        body: str,
        mentions: Sequence[UUID] = (),
        everyone: bool = False,
    ) -> Post:
        channel = await self._channel(tenant_id, channel_id)
        member = await self._member(channel, me)
        return await self._write(tenant_id, channel, member, body, mentions, everyone)

    async def _write(
        self,
        tenant_id: UUID,
        channel: Channel,
        member: Member,
        body: str,
        mentions: Sequence[UUID],
        everyone: bool,
    ) -> Post:
        if channel.archived:
            raise ValidationError("this channel is archived")
        members = {m.who: m for m in await self._store.members(channel.id)}
        tagged = tuple(
            who for who in dict.fromkeys(mentions) if who in members and who != member.who
        )
        if len(tagged) != len([w for w in dict.fromkeys(mentions) if w != member.who]):
            raise ValidationError("tag only people in this conversation")
        now = self._now()
        post = Post(
            id=self._new_id(),
            tenant_id=tenant_id,
            channel_id=channel.id,
            author=member.who,
            author_kind=member.kind,
            body=clean_body(body),
            created_at=now,
            mentions=tagged,
            everyone=everyone and channel.kind == "channel",
        )
        await self._store.add_post(post)
        await self._store.save_member(replace(member, last_read_at=now))
        if channel.kind == "direct" and await self._first_post(channel):
            for who in members:
                if who != member.who:
                    await self._notify(
                        tenant_id,
                        who,
                        "direct",
                        "Someone started a conversation with you",
                        channel.id,
                    )
        title = channel.name if channel.kind == "channel" else "a direct conversation"
        for who in tagged:
            if members[who].kind == "staff":
                await self._notify(
                    tenant_id, who, "tagged", f"You were tagged in {title}", channel.id
                )
        return post

    async def _first_post(self, channel: Channel) -> bool:
        return len(await self._store.posts(channel.id, before=None, limit=2)) == 1

    async def _own_post(self, tenant_id: UUID, who: UUID, post_id: UUID) -> tuple[Post, Channel]:
        post = await self._store.post(tenant_id, post_id)
        if post is None or post.deleted:
            raise NotFoundError("message not found")
        channel = await self._channel(tenant_id, post.channel_id)
        if post.author != who:
            raise PermissionDeniedError("you can change only your own messages")
        if channel.archived:
            raise ValidationError("this channel is archived")
        return post, channel

    async def edit(self, tenant_id: UUID, me: UUID, post_id: UUID, *, body: str) -> Post:
        post, _ = await self._own_post(tenant_id, me, post_id)
        changed = replace(post, body=clean_body(body), edited_at=self._now())
        await self._store.save_post(changed)
        return changed

    async def delete(self, tenant_id: UUID, me: UUID, post_id: UUID) -> None:
        """One's own message, or any message in a channel one is admin of. The message
        keeps its place, shown as deleted."""
        post = await self._store.post(tenant_id, post_id)
        if post is None or post.deleted:
            raise NotFoundError("message not found")
        channel = await self._channel(tenant_id, post.channel_id)
        if post.author != me:
            await self._admin(channel, me)
        await self._store.save_post(replace(post, deleted_at=self._now()))

    async def mark_read(self, tenant_id: UUID, me: UUID, channel_id: UUID) -> None:
        channel = await self._channel(tenant_id, channel_id)
        member = await self._store.member(channel.id, me)
        if member is not None:
            await self._store.save_member(replace(member, last_read_at=self._now()))

    async def search(self, tenant_id: UUID, me: UUID, text: str) -> list[PostView]:
        """Messages in my own conversations that contain the words."""
        mine = await self._store.channels_of(tenant_id, me)
        titles: dict[UUID, str] = {}
        for channel, _ in mine:
            names: dict[UUID, str] = {}
            if channel.kind == "direct":
                names = await self._names(tenant_id, await self._store.members(channel.id))
            titles[channel.id] = self._title(channel, names, me)
        found = await self._store.search(tenant_id, list(titles), clean_search(text), limit=50)
        authors = await self._author_names(tenant_id, found, {})
        return [
            PostView(post=p, author_name=authors[p.author], channel_title=titles[p.channel_id])
            for p in found
        ]

    async def unread_total(self, tenant_id: UUID, me: UUID) -> int:
        mine = await self._store.channels_of(tenant_id, me)
        ids = [channel.id for channel, _ in mine if not channel.archived]
        return sum((await self._store.unread_counts(tenant_id, me, ids)).values())

    # -- a patient's own conversations --------------------------------------------------

    async def patient_channel(
        self, tenant_id: UUID, me: UUID, contact_id: UUID, scope: str
    ) -> ChannelView:
        """The patient's team or external conversation (see `record_conversation`)."""
        return await self.record_conversation(tenant_id, me, "contact", contact_id, scope)

    async def patient_unread(
        self, tenant_id: UUID, me: UUID, contact_ids: Sequence[UUID]
    ) -> dict[UUID, dict[str, int]]:
        """For each of these patients, what is unread for me in their team and external
        conversations (the ones I am in)."""
        wanted = set(contact_ids)
        links = {
            channel.id: (channel.record_id, channel.audience)
            for channel, _ in await self._store.channels_of(tenant_id, me)
            if channel.record_type == "contact"
            and channel.record_id in wanted
            and channel.audience is not None
        }
        unread = await self._store.unread_counts(tenant_id, me, list(links))
        counts: dict[UUID, dict[str, int]] = {}
        for channel_id, (contact, kind) in links.items():
            if contact is not None:
                counts.setdefault(contact, {})[kind] = unread.get(channel_id, 0)
        return counts

    # -- outside members ----------------------------------------------------------------

    async def invite_guest(
        self, tenant_id: UUID, me: UUID, channel_id: UUID, *, name: str, email: str
    ) -> GuestInvite:
        """Someone from outside the organization, into this one channel, by a link sent to
        their email. The link works for 30 days; inviting them again sends a new one."""
        if self._links is None:
            raise ServiceUnavailableError("outside members are not set up")
        channel = await self._channel(tenant_id, channel_id)
        await self._admin(channel, me)
        if channel.archived:
            raise ValidationError("this channel is archived")
        address = clean_email(email)
        staff = {p.email.lower() for p in await self._people.everyone(tenant_id)}
        if address in staff:
            raise ValidationError("this person is in your organization; add them as a member")
        guest = await self._store.guest_by_email(tenant_id, address)
        now = self._now()
        if guest is None:
            guest = Guest(
                id=self._new_id(),
                tenant_id=tenant_id,
                name=clean_guest_name(name),
                email=address,
                created_at=now,
                created_by=me,
            )
            await self._store.add_guest(guest)
        link_id, token = await self._links.issue(
            tenant_id, guest_id=guest.id, channel_id=channel.id, days=GUEST_LINK_DAYS, by=me
        )
        member = await self._store.member(channel.id, guest.id)
        if member is None:
            await self._store.add_member(
                Member(channel.id, guest.id, "guest", "member", now, link_id=link_id)
            )
        else:
            if member.link_id is not None:
                await self._links.withdraw(tenant_id, me, member.link_id)
            await self._store.save_member(replace(member, link_id=link_id))
        link = f"{self._app_url}/p/chat/{tenant_id}/{token}"
        emailed = False
        if self._mailer is not None:
            self._mailer.send(
                to=guest.email,
                subject=f"You are invited to the {channel.name} conversation",
                body=(
                    f"Hello {guest.name},\n\nYou have been invited to a conversation"
                    f" ({channel.name}). Open it here:\n{link}\n\nThe link works for"
                    f" {GUEST_LINK_DAYS} days. If you did not expect this, ignore this email."
                ),
            )
            emailed = True
        return GuestInvite(guest=guest, link=link, emailed=emailed)

    async def open_guest(self, tenant_id: UUID, token: str) -> GuestRoom:
        if self._links is None:
            raise NotFoundError("this link does not open")
        guest_id, channel_id = await self._links.open(tenant_id, token)
        guest = await self._store.guest(tenant_id, guest_id)
        channel = await self._store.channel(tenant_id, channel_id)
        member = await self._store.member(channel_id, guest_id)
        if guest is None or channel is None or member is None or member.kind != "guest":
            raise NotFoundError("this link does not open")
        return GuestRoom(guest=guest, channel=channel, member=member)

    async def guest_posts(
        self, room: GuestRoom, *, before: datetime | None = None, limit: int = 50
    ) -> list[PostView]:
        return await self._post_views(
            room.channel.tenant_id, room.channel, before=before, limit=limit
        )

    async def guest_post(self, room: GuestRoom, *, body: str) -> Post:
        return await self._write(room.channel.tenant_id, room.channel, room.member, body, (), False)

    async def guest_read(self, room: GuestRoom) -> None:
        await self._store.save_member(replace(room.member, last_read_at=self._now()))

    async def guest_email_notice(self, room: GuestRoom, *, on: bool) -> None:
        await self._store.save_member(replace(room.member, email_notice=on))

    # -- notices ------------------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> ChatSettings:
        return await self._store.settings(tenant_id)

    async def save_settings(
        self, tenant_id: UUID, me: UUID, *, notice_minutes: int
    ) -> ChatSettings:
        saved = ChatSettings(
            tenant_id=tenant_id,
            notice_minutes=clean_notice_minutes(notice_minutes),
            updated_at=self._now(),
            updated_by=me,
        )
        await self._store.save_settings(saved)
        return saved

    async def send_notices(self, tenant_id: UUID) -> int:
        """One email per message to each person it asks for (direct, tagged or everyone
        tagged) who has not read it after the organization's wait. The email says there is
        a message and where; it never carries the message's words. Counts the emails."""
        if self._mailer is None:
            return 0
        settings = await self._store.settings(tenant_id)
        if settings.notice_minutes <= 0:
            return 0
        now = self._now()
        posts = await self._store.recent_posts(tenant_id, since=now - NOTICE_LOOKBACK, until=now)
        if not posts:
            return 0
        staff = {p.user_id: p for p in await self._people.everyone(tenant_id)}
        sent = 0
        for post in posts:
            channel = await self._store.channel(tenant_id, post.channel_id)
            if channel is None or channel.archived:
                continue
            done = await self._store.noticed(post.id)
            members = await self._store.members(channel.id)
            guests = await self._store.guests([m.who for m in members if m.kind == "guest"])
            for member in members:
                if member.who in done or not needs_notice(
                    post,
                    member,
                    direct=channel.kind == "direct",
                    now=now,
                    minutes=settings.notice_minutes,
                ):
                    continue
                address = self._address(member, staff, guests)
                if address:
                    self._mailer.send(
                        to=address,
                        subject="You have an unread message",
                        body=self._notice_body(channel, member),
                    )
                    sent += 1
                await self._store.add_notice(tenant_id, post.id, member.who, now)
        return sent

    @staticmethod
    def _address(member: Member, staff: dict[UUID, Person], guests: Mapping[UUID, Guest]) -> str:
        if member.kind == "guest":
            guest = guests.get(member.who)
            return guest.email if guest else ""
        person = staff.get(member.who)
        return person.email if person else ""

    def _notice_body(self, channel: Channel, member: Member) -> str:
        where = channel.name if channel.kind == "channel" else "a direct conversation"
        if member.kind == "guest":
            open_it = "Open it with the link in your invitation email."
        else:
            open_it = f"Open it here: {self._app_url}/app/chat/{channel.id}"
        return (
            f"There is a message for you in {where} that you have not read yet.\n\n{open_it}\n\n"
            "To stop these emails, switch off email notices in the conversation."
        )

    # -- notifications (the bell) -------------------------------------------------------

    async def _notify(
        self, tenant_id: UUID, who: UUID, kind: str, title: str, channel_id: UUID
    ) -> None:
        await self.notify(tenant_id, who, kind=kind, title=title, link=f"/app/chat/{channel_id}")

    async def notify(
        self, tenant_id: UUID, user_id: UUID, *, kind: str, title: str, link: str
    ) -> Notification:
        """A notification in a person's bell. Other modules reach this through the host."""
        if not link.startswith("/app/"):
            raise ValidationError("a notification links to a page of the workspace")
        made = Notification(
            id=self._new_id(),
            tenant_id=tenant_id,
            user_id=user_id,
            kind=kind,
            title=title[:200],
            link=link[:300],
            created_at=self._now(),
        )
        await self._store.add_notification(made)
        return made

    async def notifications(
        self, tenant_id: UUID, me: UUID, *, unread_only: bool = False, limit: int = 30
    ) -> tuple[list[Notification], int, int]:
        """My notifications, my unread notifications, and my unread chat messages."""
        found = await self._store.notifications(tenant_id, me, unread_only=unread_only, limit=limit)
        unread = await self._store.unread_notifications(tenant_id, me)
        return found, unread, await self.unread_total(tenant_id, me)

    async def read_notifications(
        self, tenant_id: UUID, me: UUID, ids: Sequence[UUID] | None
    ) -> int:
        """Mark these (or all, with None) as read."""
        return await self._store.read_notifications(tenant_id, me, ids, self._now())

    async def delete_notification(self, tenant_id: UUID, me: UUID, notification_id: UUID) -> None:
        if not await self._store.delete_notification(tenant_id, me, notification_id):
            raise NotFoundError("notification not found")


def member_kind_label(kind: MemberKind) -> str:
    return "Outside member" if kind == "guest" else "Staff"
