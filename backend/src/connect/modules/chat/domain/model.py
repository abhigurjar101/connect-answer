"""Team chat: channels and direct conversations between the organization's people, with
outside members invited to one channel by a link, read marks, favourites, tags, and the
in-app notifications behind the bell. Pure rules; no framework."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

ChannelKind = Literal["channel", "direct"]
MemberKind = Literal["staff", "guest"]
Audience = Literal["team", "external"]
"""A channel about a record (a patient or an order): the team's own conversation ("My
Team") or the one with outside people ("External"). One of each per record."""
Role = Literal["admin", "member"]

MIN_NAME = 2
MAX_NAME = 60
MAX_TOPIC = 250
MAX_BODY = 4000
MAX_DIRECT = 8
"""A direct conversation is between two and eight people."""
MAX_MEMBERS_AT_ONCE = 100
DEFAULT_NOTICE_MINUTES = 15
MAX_NOTICE_MINUTES = 1440
NOTICE_LOOKBACK = timedelta(days=2)
"""A post older than this never gets an email notice: the notice is for something new."""
GUEST_LINK_DAYS = 30
MAX_GUEST_NAME = 120
MAX_SEARCH = 100

_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")

RECORD_TYPES = ("contact", "order")
"""The records that may have conversations of their own (the old "My Team" and "External"
tabs)."""

NOTIFICATION_KINDS = ("added", "tagged", "direct", "guest_joined", "website_chat")
NOTIFICATION_LABEL = {
    "added": "Added to a channel",
    "tagged": "Tagged in a message",
    "direct": "New direct conversation",
    "guest_joined": "Outside member joined",
    "website_chat": "New website chat",
}


def clean_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not MIN_NAME <= len(cleaned) <= MAX_NAME:
        raise ValidationError(f"a channel name is {MIN_NAME} to {MAX_NAME} characters")
    return cleaned


def clean_topic(topic: str) -> str:
    cleaned = " ".join(topic.split())
    if len(cleaned) > MAX_TOPIC:
        raise ValidationError(f"a topic is at most {MAX_TOPIC} characters")
    return cleaned


def clean_body(body: str) -> str:
    cleaned = body.strip()
    if not cleaned:
        raise ValidationError("write a message first")
    if len(cleaned) > MAX_BODY:
        raise ValidationError(f"a message is at most {MAX_BODY} characters")
    return cleaned


def clean_guest_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not 2 <= len(cleaned) <= MAX_GUEST_NAME:
        raise ValidationError(f"a name is 2 to {MAX_GUEST_NAME} characters")
    return cleaned


def clean_email(email: str) -> str:
    cleaned = email.strip().lower()
    if not _EMAIL.match(cleaned):
        raise ValidationError("enter a valid email address")
    return cleaned


def clean_notice_minutes(minutes: int) -> int:
    if not 0 <= minutes <= MAX_NOTICE_MINUTES:
        raise ValidationError(f"the wait is 0 (off) to {MAX_NOTICE_MINUTES} minutes")
    return minutes


def clean_search(text: str) -> str:
    cleaned = " ".join(text.split())
    if len(cleaned) < 2:
        raise ValidationError("search for at least 2 characters")
    return cleaned[:MAX_SEARCH]


def direct_people(me: UUID, others: list[UUID]) -> frozenset[UUID]:
    people = frozenset([me, *others])
    if len(people) < 2:
        raise ValidationError("choose someone to talk to")
    if len(people) > MAX_DIRECT:
        raise ValidationError(f"a direct conversation is at most {MAX_DIRECT} people")
    return people


@dataclass(frozen=True, slots=True)
class ChatSettings:
    tenant_id: UUID
    notice_minutes: int = DEFAULT_NOTICE_MINUTES
    """How long a tagged or direct message waits unread before one email goes; 0 is off."""
    updated_at: datetime | None = None
    updated_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class Channel:
    id: UUID
    tenant_id: UUID
    kind: ChannelKind
    name: str
    topic: str
    private: bool
    created_at: datetime
    created_by: UUID
    archived_at: datetime | None = None
    record_type: str = ""
    """The kind of record the channel is about (`contact`, `order`); empty for an ordinary one."""
    record_id: UUID | None = None
    audience: Audience | None = None
    """For a channel about a record: the team's own (`team`) or with outside people
    (`external`)."""

    @property
    def archived(self) -> bool:
        return self.archived_at is not None


@dataclass(frozen=True, slots=True)
class Member:
    channel_id: UUID
    who: UUID
    kind: MemberKind
    role: Role
    joined_at: datetime
    last_read_at: datetime | None = None
    favourite: bool = False
    email_notice: bool = True
    link_id: UUID | None = None
    """An outside member's link to this channel (the shared secure-link service)."""

    def has_read(self, at: datetime) -> bool:
        return self.last_read_at is not None and self.last_read_at >= at


@dataclass(frozen=True, slots=True)
class Guest:
    id: UUID
    tenant_id: UUID
    name: str
    email: str
    created_at: datetime
    created_by: UUID


@dataclass(frozen=True, slots=True)
class Post:
    id: UUID
    tenant_id: UUID
    channel_id: UUID
    author: UUID
    author_kind: MemberKind
    body: str
    created_at: datetime
    mentions: tuple[UUID, ...] = ()
    everyone: bool = False
    edited_at: datetime | None = None
    deleted_at: datetime | None = None

    @property
    def deleted(self) -> bool:
        return self.deleted_at is not None

    def reaches(self, who: UUID, *, direct: bool) -> bool:
        """Whether this post asks for `who`'s attention: a direct conversation, a tag, or
        everyone tagged."""
        return who != self.author and (direct or self.everyone or who in self.mentions)


@dataclass(frozen=True, slots=True)
class Notification:
    id: UUID
    tenant_id: UUID
    user_id: UUID
    kind: str
    title: str
    link: str
    created_at: datetime
    read_at: datetime | None = None


def needs_notice(post: Post, member: Member, *, direct: bool, now: datetime, minutes: int) -> bool:
    """One email for a message still unread after the wait: only for a post that asks for
    this member (direct, tagged, or everyone), never their own, never deleted, and only
    while the member keeps email notices on."""
    if minutes <= 0 or post.deleted or not member.email_notice:
        return False
    if not post.reaches(member.who, direct=direct):
        return False
    if post.created_at > now - timedelta(minutes=minutes):
        return False
    if post.created_at < now - NOTICE_LOOKBACK or post.created_at < member.joined_at:
        return False
    return not member.has_read(post.created_at)


# ---- a record's own conversations --------------------------------------------------------

AUDIENCES: tuple[Audience, ...] = ("team", "external")
"""A record's two conversations, as the old Patient Dashboard named them: "My Team" (the
organization's own people, about the patient) and "External" (outside members invited)."""

AUDIENCE_TITLE: dict[Audience, str] = {"team": "My Team", "external": "External"}


def clean_audience(audience: str) -> Audience:
    for known in AUDIENCES:
        if known == audience:
            return known
    raise ValidationError("choose the team or the external conversation")


def clean_record_type(record_type: str) -> str:
    if record_type not in RECORD_TYPES:
        raise ValidationError("a conversation is kept for a patient or an order")
    return record_type


_RECORD_PREFIX = {"contact": "pt", "order": "or"}


def record_channel_name(record_type: str, record_id: UUID, audience: Audience) -> str:
    """A private channel's name that says nothing about the patient: only the record's id,
    which only people who may open the record can turn into a name."""
    return f"{_RECORD_PREFIX[record_type]}-{record_id.hex}-{audience}"
