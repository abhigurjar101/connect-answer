"""Replies to Sam's emails: what each one means, and what that does to the lead.

Meaning is worked out with plain rules over the sender, the subject and Google's short
preview of the text. It errs toward stopping: a reply that is not clearly automatic stops
the sequence, because writing again to someone who answered is the worse mistake.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.modules.outreach.domain.lead import LeadStatus

ReplyKind = Literal[
    "interested",
    "call_request",
    "question",
    "not_now",
    "not_interested",
    "wrong_person",
    "opt_out",
    "complaint",
    "out_of_office",
    "auto_reply",
    "bounce",
    "other",
    "team",
]
REPLY_KINDS: frozenset[str] = frozenset(
    {
        "interested",
        "call_request",
        "question",
        "not_now",
        "not_interested",
        "wrong_person",
        "opt_out",
        "complaint",
        "out_of_office",
        "auto_reply",
        "bounce",
        "other",
        "team",
    }
)

# These two do not mean the person has answered, so the sequence carries on.
KEEP_GOING: frozenset[str] = frozenset({"out_of_office", "auto_reply"})
# A reply like these is a lead worth a person's time.
HOT: frozenset[str] = frozenset({"interested", "call_request"})

SNIPPET_LIMIT = 200

HandoffStatus = Literal["new", "accepted", "scheduled", "won", "lost", "returned"]
HANDOFF_STATUSES: frozenset[str] = frozenset(
    {"new", "accepted", "scheduled", "won", "lost", "returned"}
)


@dataclass(frozen=True, slots=True)
class Reply:
    id: UUID
    tenant_id: UUID
    lead_id: UUID
    # The conversation and message at the mail provider. Empty for a reply logged by hand.
    thread_id: str
    message_id: str
    from_address: str
    subject: str
    snippet: str
    kind: ReplyKind
    received_at: datetime
    created_at: datetime
    # Filled in when replies are listed.
    lead_email: str = ""
    lead_name: str = ""
    # A reply to a test email. Shown and labeled, but it changes nothing about the lead.
    is_test: bool = False
    # The reply's own `Message-ID`, so an answer lands in the same conversation (t_0065).
    header_id: str = ""
    # The extra mailbox it was read from; None for the first mailbox (t_0066).
    mailbox_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class Handoff:
    """A lead Sam passes to the team because they look ready to talk."""

    id: UUID
    tenant_id: UUID
    lead_id: UUID
    reply_id: UUID | None
    status: HandoffStatus
    meeting_at: datetime | None
    note: str
    created_at: datetime
    updated_at: datetime
    # Filled in when hand-offs are listed.
    lead_email: str = ""
    lead_name: str = ""
    company: str = ""
    what_they_said: str = ""
    # What made the lead hot: a reply kind, or booking_click.
    reason: str = ""
    # When someone on the team answered the lead, as seen in the mailbox or marked.
    team_replied_at: datetime | None = None
    reminded_at: datetime | None = None
    notified_at: datetime | None = None
    # Who, where, what they said (quoted), and a suggested next step, as JSON written by
    # Sam from the reply (t_0065). Empty for a hand-off made before.
    summary: str = ""


def _has(pattern: str, text: str) -> bool:
    return re.search(pattern, text, re.IGNORECASE) is not None


_BOUNCE_FROM = r"mailer-daemon|postmaster|mail delivery subsystem"
_BOUNCE_SUBJECT = (
    r"delivery status notification|undeliverable|undelivered mail|delivery (has )?failed|"
    r"mail delivery failed|returned mail|failure notice"
)
_OUT_OF_OFFICE = (
    r"out of (the )?office|away from (the )?(office|my desk)|on (vacation|leave|holiday)|"
    r"automatic reply|auto[- ]?reply|autoreply|currently away"
)
_OPT_OUT = (
    r"unsubscribe|remove me|take me off|stop (emailing|sending|contacting|writing)|"
    r"do not (email|contact|write)|don'?t (email|contact|write)|opt[- ]?out"
)
_COMPLAINT = r"\bspam\b|report(ing)? you|legal action|lawyer|attorney|harass"
_NOT_INTERESTED = (
    r"not interested|no thanks|no,? thank you|not a (good )?fit|not looking|"
    r"pass on this|not at this time|we('| a)re all set|already have"
)
_NOT_NOW = (
    r"not now|not (right )?now|next (quarter|year|month)|circle back|reach out (again )?(in|later)|"
    r"maybe later|bad timing"
)
_WRONG_PERSON = (
    r"wrong person|not the right person|no longer (with|at|work)|left the company|"
    r"don'?t work (here|there)|try (reaching|contacting)"
)
_CALL = (
    r"call me|give me a call|phone call|schedule|book a (time|call|meeting)|"
    r"\bmeeting\b|calendar|let'?s (talk|chat|connect)|set up a (time|call)|"
    r"free (on|at)|available (on|at)"
)
_INTERESTED = (
    r"interested|tell me more|sounds (good|great|interesting)|"
    r"send (me )?(more )?(info|information|details|pricing)|"
    r"\bpricing\b|how much|\bdemo\b|\byes\b|love to"
)


def classify(*, from_address: str, subject: str, snippet: str, automatic: bool) -> ReplyKind:
    """What a reply means. The order matters: "not interested" must win over "interested"."""
    text = f"{subject}\n{snippet}"
    if _has(_BOUNCE_FROM, from_address) or _has(_BOUNCE_SUBJECT, subject):
        return "bounce"
    if _has(_OUT_OF_OFFICE, text):
        return "out_of_office"
    if automatic:
        return "auto_reply"
    if _has(_OPT_OUT, text):
        return "opt_out"
    if _has(_COMPLAINT, text):
        return "complaint"
    if _has(_NOT_INTERESTED, text):
        return "not_interested"
    if _has(_WRONG_PERSON, text):
        return "wrong_person"
    if _has(_NOT_NOW, text):
        return "not_now"
    if _has(_CALL, text):
        return "call_request"
    if _has(_INTERESTED, text):
        return "interested"
    if "?" in snippet:
        return "question"
    return "other"


def lead_status_after(kind: ReplyKind) -> LeadStatus | None:
    """The lead's new status after this reply, or None to leave it. Anything that is not
    clearly automatic stops the sequence."""
    if kind in KEEP_GOING:
        return None
    if kind == "bounce":
        return "bounced"
    if kind in ("opt_out", "complaint"):
        return "unsubscribed"
    return "replied"


def short(text: str) -> str:
    return " ".join(text.split())[:SNIPPET_LIMIT]
