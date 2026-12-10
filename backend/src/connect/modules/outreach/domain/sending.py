"""Sending the email: what each message looks like and the limits around it.

Every sales email must carry the sender's postal address and a working way to stop
getting them (CAN-SPAM). Both are added here, so no message can leave without them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from email.headerregistry import Address
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import make_msgid
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo

from connect.platform.common.errors import ValidationError

# `skipped`: left out because a detail the email needs was blank. It holds the lead's
# place for that step, so the same lead is not picked again on every run.
# `unknown`: left in `sending` too long (the process stopped while the provider was being
# called), so it may or may not have gone. The mailbox's Sent folder decides: found is
# `sent`, clearly not there is `failed`. Until then it holds the lead's place like a sent
# email, and the next step waits. Never sent again blindly.
SendStatus = Literal["sending", "sent", "failed", "skipped", "unknown"]

# A send still `sending` after this long is treated as `unknown`. A provider call never
# takes this long; the process that made it has stopped.
STUCK_AFTER = timedelta(minutes=15)
# An `unknown` send whose Sent folder could not be read, or was too busy to be sure, is
# looked at again after this long.
RECHECK_AFTER = timedelta(minutes=15)
NOT_IN_SENT = "not found in Sent"

# In test mode a run sends this many sample emails to the test address, one for each of
# the first leads, and contacts nobody.
TEST_BATCH = 3
TEST_SUBJECT = "[TEST] "
TEST_NOTE = "This is a test from Sam. Nothing was sent to your leads.\n\n"
TEST_UNSUBSCRIBE = (
    "In real emails a link to stop receiving them appears here. It is left out of tests "
    "so nobody is unsubscribed by accident."
)


@dataclass(frozen=True, slots=True)
class Send:
    """One email Sam sent, or tried to. It is saved as `sending` before Google is called,
    so a crash can never lead to the same lead getting a second copy."""

    id: UUID
    tenant_id: UUID
    # None for a test email that used a made-up lead.
    lead_id: UUID | None
    touch: int
    to_address: str
    subject: str
    status: SendStatus
    is_test: bool
    provider_message_id: str
    error: str
    created_at: datetime
    finished_at: datetime | None
    # The conversation at the mail provider, so a reply can be matched to this email.
    thread_id: str = ""
    # Which of the organization's emails was used.
    template_id: UUID | None = None
    # The `Message-ID` Sam put on the message itself before calling the provider, when
    # it did (Microsoft mailboxes). How a stuck send is found in the Sent folder.
    header_id: str = ""
    # For a campaign's email: the campaign, the enrolment and the step (t_0063). Empty
    # for every other send, which the old rule (one per lead and touch) still guards.
    campaign_id: UUID | None = None
    enrolment_id: UUID | None = None
    step: int | None = None
    # The `Message-ID` Sam put on a campaign's first email itself, so the follow-ups can
    # name it in `In-Reply-To` (t_0065). Empty for every other send.
    rfc_id: str = ""
    # The extra mailbox it went from; None for the first mailbox (t_0066).
    mailbox_id: UUID | None = None
    # 'A' or 'B' for a campaign step with an experiment, else empty (t_0066).
    variant: str = ""


def reply_subject(subject: str) -> str:
    """The subject of an email that answers or follows up `subject`: "Re: ..." once."""
    text = subject.strip()
    return text if text[:3].lower() == "re:" else f"Re: {text}"


def new_message_id(from_address: str) -> str:
    """A fresh `Message-ID` on the sender's own domain, as `<...@domain>`."""
    domain = from_address.rpartition("@")[2].strip() or "localhost"
    return make_msgid(domain=domain)


def bare_message_id(value: str) -> str:
    """A `Message-ID` without its angle brackets, in lower case, for comparing."""
    return value.strip().strip("<>").strip().lower()


def footer(*, business_name: str, mailing_address: str, unsubscribe_url: str) -> str:
    """The lines under every real email: who sent it, where, and how to stop them."""
    lines = [business_name, *mailing_address.splitlines()]
    text = "\n".join(line.strip() for line in lines if line.strip())
    stop = unsubscribe_url and f"To stop getting emails from us: {unsubscribe_url}"
    return "\n".join(part for part in (text, stop or TEST_UNSUBSCRIBE) if part)


def compose(
    *,
    from_address: str,
    from_name: str,
    to: str,
    subject: str,
    body: str,
    reply_to: str = "",
    foot: str = "",
    unsubscribe_url: str = "",
    html: str = "",
    message_id: str = "",
    in_reply_to: str = "",
    references: str = "",
) -> bytes:
    """The complete message, as Google wants it. `unsubscribe_url` adds the one-click
    unsubscribe headers that mail apps show as a button. `message_id` sets our own
    `Message-ID`; without it the provider makes one. `in_reply_to` and `references` put
    it in the conversation of an earlier email (t_0065); without them nothing changes."""
    text = body.strip()
    if foot:
        # "-- " on its own line is the usual mark for a signature block.
        text = f"{text}\n\n-- \n{foot}"
    message = EmailMessage(policy=SMTP)
    try:
        message["From"] = Address(display_name=from_name, addr_spec=from_address)
        message["To"] = Address(addr_spec=to)
        message["Subject"] = subject
        if message_id:
            message["Message-ID"] = message_id
        if in_reply_to:
            message["In-Reply-To"] = in_reply_to
            message["References"] = references or in_reply_to
        if reply_to:
            message["Reply-To"] = Address(addr_spec=reply_to)
        if unsubscribe_url:
            message["List-Unsubscribe"] = f"<{unsubscribe_url}>"
            message["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
        message.set_content(text)
        if html:
            message.add_alternative(html, subtype="html")
    except (ValueError, TypeError) as exc:
        raise ValidationError("this email could not be built. Check the subject and names") from exc
    return message.as_bytes()


def local_day(now: datetime, time_zone: str) -> tuple[datetime, datetime]:
    """The start and end, in UTC, of the calendar day `now` falls in for this time zone.
    The daily limit counts from midnight where the business is."""
    zone = ZoneInfo(time_zone)
    local = now.astimezone(zone)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    end = (start + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return start.astimezone(ZoneInfo("UTC")), end.astimezone(ZoneInfo("UTC"))
