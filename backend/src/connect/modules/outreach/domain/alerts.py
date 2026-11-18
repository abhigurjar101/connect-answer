"""What makes a lead hot, and the alert emails Connect Answer sends about it.

The organization chooses what counts: a reply showing interest, a request for a call, a
question, a click on the booking link, or every reply from a person that is not a no. The
alert goes from Connect Answer's own address to the people the organization named, so it
works even if their mailbox connection breaks.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from connect.modules.outreach.domain.agent import Settings

# Replies that are never hot, whatever the organization chose.
NEVER_HOT = frozenset(
    {
        "opt_out",
        "complaint",
        "bounce",
        "out_of_office",
        "auto_reply",
        "not_interested",
        "wrong_person",
        "team",
    }
)
# A hot lead nobody has answered after this long gets one reminder.
REMIND_AFTER = timedelta(hours=24)

REASONS: dict[str, str] = {
    "interested": "replied with interest",
    "call_request": "asked for a call",
    "question": "asked a question",
    "booking_click": "clicked your booking link",
    "not_now": "replied",
    "other": "replied",
}


def is_hot(kind: str, settings: Settings) -> bool:
    if kind in NEVER_HOT:
        return False
    if kind in settings.hot_on:
        return True
    return "any_reply" in settings.hot_on and kind != "booking_click"


def same_link(clicked: str, booking: str) -> bool:
    """True when a clicked address is the booking link, ignoring a trailing slash, the
    case of the host, and anything added after a question mark."""
    if not clicked or not booking:
        return False

    def plain(url: str) -> str:
        base = url.split("#")[0].split("?")[0].rstrip("/")
        scheme, _, rest = base.partition("://")
        host, _, path = rest.partition("/")
        return f"{scheme.lower()}://{host.lower()}/{path}"

    return plain(clicked) == plain(booking)


def hot_alert(
    *,
    settings: Settings,
    name: str,
    email: str,
    company: str,
    reason: str,
    said: str,
    app_url: str,
) -> tuple[str, str]:
    who = name or email
    where = f" at {company}" if company else ""
    subject = f"Hot lead: {who}{where} {REASONS.get(reason, 'replied')}"
    lines = [
        f"{who}{where} {REASONS.get(reason, 'replied')}.",
        "",
        f"Email: {email}",
    ]
    if said:
        lines += ["", "What they said:", f'"{said}"']
    lines += [
        "",
        f"{settings.agent_name} has stopped emailing them, so a person can take it from here.",
        "Reply to them from your own mailbox. Sam will see your reply and mark the lead as "
        "answered.",
        "",
        f"Open Hot leads: {app_url}",
    ]
    return subject[:200], "\n".join(lines)


def reminder(
    *, name: str, email: str, company: str, since: datetime, now: datetime, app_url: str
) -> tuple[str, str]:
    who = name or email
    hours = int((now - since).total_seconds() // 3600)
    subject = f"Still waiting: {who} has not had a reply"
    body = "\n".join(
        [
            f"{who}{f' at {company}' if company else ''} became a hot lead {hours} hours ago "
            "and nobody has replied yet.",
            "",
            f"Email: {email}",
            "",
            "If you already called them or replied another way, open Hot leads and mark "
            "it accepted so we stop reminding you.",
            "",
            f"Open Hot leads: {app_url}",
        ]
    )
    return subject[:200], body
