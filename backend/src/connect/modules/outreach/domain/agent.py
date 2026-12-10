"""Sam as one tenant has hired and set it up.

Settings are kept from the day Sam is hired, before anything can be sent, so the limits
are already in place when sending is switched on.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, fields
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from connect.modules.outreach.domain.lead import clean_email
from connect.platform.common.errors import ValidationError

Mode = Literal["manual", "automatic"]
Summary = Literal["off", "daily", "weekly"]

TIME_ZONES: tuple[str, ...] = (
    "America/New_York",
    "America/Chicago",
    "America/Denver",
    "America/Phoenix",
    "America/Los_Angeles",
    "America/Anchorage",
    "Pacific/Honolulu",
    "UTC",
)

MAX_DAILY_CAP = 200
MAX_TOUCHES = 10
MAX_GAP_DAYS = 30

# What can make a lead hot. `any_reply` is every reply from a person that is not a no.
HOT_RULES: tuple[str, ...] = (
    "interested",
    "call_request",
    "question",
    "booking_click",
    "any_reply",
)
DEFAULT_HOT: tuple[str, ...] = ("interested", "call_request", "question", "booking_click")
MAX_SIGNATURE = 600
MAX_RECIPIENTS = 5

# Days Sam may send by itself, as `datetime.weekday()` numbers: Monday is 0. Monday to
# Friday unless the organization chooses others.
DEFAULT_SEND_DAYS: tuple[int, ...] = (0, 1, 2, 3, 4)
DAY_NAMES: tuple[str, ...] = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)

_URL = re.compile(r"^https?://[^\s<>\"']+$", re.IGNORECASE)

_CLOCK = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


@dataclass(frozen=True, slots=True)
class Settings:
    agent_name: str = "Sam"
    business_name: str = ""
    from_name: str = ""
    reply_to: str = ""
    # A postal address is required in every commercial email (CAN-SPAM).
    mailing_address: str = ""
    time_zone: str = "America/New_York"
    mode: Mode = "manual"
    # While on, anything Sam sends goes to `test_address`, never to a lead.
    test_mode: bool = True
    test_address: str = ""
    follow_up_gap_days: int = 3
    max_touches: int = 5
    daily_cap: int = 25
    window_start: str = "08:00"
    window_end: str = "17:00"
    # The Start and Pause button. Sam sends by itself only while this is on, the mode is
    # automatic and test mode is off.
    running: bool = False
    # Record when emails are opened and links clicked.
    track_opens: bool = True
    # A summary email to the connected mailbox, at the end of the working day.
    summary: Summary = "off"
    # The local day the last summary went out. System state: the form never sets it.
    summary_sent_on: date | None = None
    # Added under every email, before the address and unsubscribe line.
    signature: str = ""
    # A link where a lead books a time, such as Calendly. Shown as {{bookingLink}}.
    booking_url: str = ""
    # Add a line with the booking link to emails that do not already use it.
    append_booking: bool = True
    # Which replies and actions make a lead hot. See HOT_RULES.
    hot_on: tuple[str, ...] = DEFAULT_HOT
    # Who is emailed, from Connect Answer, when a lead turns hot.
    notify_emails: tuple[str, ...] = ()
    # Who gets the weekly report, from Connect Answer.
    report_emails: tuple[str, ...] = ()
    weekly_report: bool = True
    # Days Sam may send by itself. Never empty.
    send_days: tuple[int, ...] = DEFAULT_SEND_DAYS

    @property
    def sender_name(self) -> str:
        return self.from_name or self.agent_name


# Fields that are the system's own state, not something a person sets on the form.
_SYSTEM_FIELDS = frozenset({"running", "summary_sent_on"})


def changed_fields(before: Settings, after: Settings) -> tuple[str, ...]:
    """The names of the settings that differ, for the audit log. Names only: some values
    (addresses, a signature) are personal."""
    return tuple(
        item.name
        for item in fields(Settings)
        if item.name not in _SYSTEM_FIELDS
        and getattr(before, item.name) != getattr(after, item.name)
    )


def legal_gaps(settings: Settings) -> tuple[str, ...]:
    """What the law needs before Sam may write to real leads (CAN-SPAM): who the email is
    from, the business, and its postal address in the footer. The unsubscribe link is
    added to every real email by the sender and cannot be switched off. Each gap is a
    sentence the customer can act on."""
    found: list[str] = []
    if not settings.business_name:
        found.append("Add your business name in Settings. Every email shows it.")
    if not settings.mailing_address:
        found.append("Add your mailing address in Settings. Every email must show it.")
    if not settings.from_name:
        found.append(
            "Add the name your emails come from in Settings. The law says every email must "
            "show who sent it."
        )
    return tuple(found)


@dataclass(frozen=True, slots=True)
class SalesAgent:
    tenant_id: UUID
    hired_at: datetime
    hired_by: UUID
    settings: Settings


def _text(value: str, *, label: str, limit: int, required: bool = False) -> str:
    cleaned = " ".join(value.split())
    if required and not cleaned:
        raise ValidationError(f"enter {label}")
    if len(cleaned) > limit:
        raise ValidationError(f"{label} is too long (at most {limit} characters)")
    return cleaned


def _whole(value: int, *, label: str, low: int, high: int) -> int:
    if not low <= value <= high:
        raise ValidationError(f"{label} must be between {low} and {high}")
    return value


def _clock(value: str, *, label: str) -> str:
    cleaned = value.strip()
    if not _CLOCK.match(cleaned):
        raise ValidationError(f"{label} must be a time like 08:00")
    return cleaned


def clean_settings(
    *,
    agent_name: str,
    business_name: str,
    from_name: str,
    reply_to: str,
    mailing_address: str,
    time_zone: str,
    mode: str,
    test_mode: bool,
    test_address: str,
    follow_up_gap_days: int,
    max_touches: int,
    daily_cap: int,
    window_start: str,
    window_end: str,
    track_opens: bool = True,
    summary: str = "off",
    signature: str = "",
    booking_url: str = "",
    append_booking: bool = True,
    hot_on: tuple[str, ...] | list[str] = DEFAULT_HOT,
    notify_emails: tuple[str, ...] | list[str] = (),
    report_emails: tuple[str, ...] | list[str] = (),
    weekly_report: bool = True,
    send_days: tuple[int, ...] | list[int] = DEFAULT_SEND_DAYS,
) -> Settings:
    if time_zone not in TIME_ZONES:
        raise ValidationError("choose a time zone from the list")
    if mode not in ("manual", "automatic"):
        raise ValidationError("mode must be manual or automatic")
    if summary not in ("off", "daily", "weekly"):
        raise ValidationError("the summary must be off, daily or weekly")
    start = _clock(window_start, label="the start of the sending hours")
    end = _clock(window_end, label="the end of the sending hours")
    if start >= end:
        raise ValidationError("the sending hours must end after they start")
    # Lines matter in a postal address, so only the ends are trimmed.
    address = mailing_address.strip()
    if len(address) > 300:
        raise ValidationError("the mailing address is too long (at most 300 characters)")
    return Settings(
        agent_name=_text(agent_name, label="a name for the agent", limit=40, required=True),
        business_name=_text(business_name, label="the business name", limit=120),
        from_name=_text(from_name, label="the from name", limit=80),
        reply_to=clean_email(reply_to) if reply_to.strip() else "",
        mailing_address=address,
        time_zone=time_zone,
        mode=mode,
        test_mode=test_mode,
        test_address=clean_email(test_address) if test_address.strip() else "",
        follow_up_gap_days=_whole(
            follow_up_gap_days, label="days between follow-ups", low=1, high=MAX_GAP_DAYS
        ),
        max_touches=_whole(max_touches, label="emails per lead", low=1, high=MAX_TOUCHES),
        daily_cap=_whole(daily_cap, label="emails per day", low=1, high=MAX_DAILY_CAP),
        window_start=start,
        window_end=end,
        track_opens=track_opens,
        summary=summary,  # type: ignore[arg-type]
        signature=clean_signature(signature),
        booking_url=clean_url(booking_url, label="the booking link"),
        append_booking=append_booking,
        hot_on=clean_hot(hot_on),
        notify_emails=clean_recipients(notify_emails, label="alert"),
        report_emails=clean_recipients(report_emails, label="report"),
        weekly_report=weekly_report,
        send_days=clean_send_days(send_days),
    )


def clean_send_days(values: tuple[int, ...] | list[int]) -> tuple[int, ...]:
    """The days Sam may send, in order from Monday. At least one."""
    chosen = set(values)
    if any(isinstance(day, bool) or not 0 <= day <= 6 for day in chosen):
        raise ValidationError("choose the sending days from Monday to Sunday")
    if not chosen:
        raise ValidationError("choose at least one day Sam may send on")
    return tuple(sorted(chosen))


def days_text(days: tuple[int, ...]) -> str:
    """The sending days in words, such as "Monday to Friday" or "Monday, Wednesday and
    Saturday"."""
    ordered = sorted(set(days))
    if not ordered:
        return "no days"
    if len(ordered) == 7:
        return "every day"
    if len(ordered) > 2 and ordered == list(range(ordered[0], ordered[-1] + 1)):
        return f"{DAY_NAMES[ordered[0]]} to {DAY_NAMES[ordered[-1]]}"
    names = [DAY_NAMES[day] for day in ordered]
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def clean_signature(value: str) -> str:
    lines = [line.rstrip() for line in value.replace("\r\n", "\n").strip().split("\n")]
    text = "\n".join(lines)
    if len(text) > MAX_SIGNATURE:
        raise ValidationError(f"the signature is at most {MAX_SIGNATURE} characters")
    return text


def clean_url(value: str, *, label: str) -> str:
    cleaned = value.strip()
    if not cleaned:
        return ""
    if len(cleaned) > 500 or not _URL.match(cleaned):
        raise ValidationError(f"{label} must be a web address that starts with https://")
    return cleaned


def clean_hot(values: tuple[str, ...] | list[str]) -> tuple[str, ...]:
    chosen = {value.strip() for value in values if value.strip()}
    unknown = chosen - set(HOT_RULES)
    if unknown:
        raise ValidationError("choose what makes a lead hot from the list")
    return tuple(rule for rule in HOT_RULES if rule in chosen)


def clean_recipients(values: tuple[str, ...] | list[str], *, label: str) -> tuple[str, ...]:
    found: list[str] = []
    for value in values:
        for part in re.split(r"[,;\s]+", value):
            if part and clean_email(part) not in found:
                found.append(clean_email(part))
    if len(found) > MAX_RECIPIENTS:
        raise ValidationError(f"add at most {MAX_RECIPIENTS} {label} addresses")
    return tuple(found)
