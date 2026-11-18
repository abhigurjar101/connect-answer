"""The weekly report: what Sam did in a week, kept for the customer and emailed to them.

A week runs Monday to Sunday in the organization's time zone. The report holds numbers, a
short summary in plain words, and suggestions. It names hot leads (business contacts) but
never quotes what anyone wrote.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any, cast
from uuid import UUID
from zoneinfo import ZoneInfo


@dataclass(frozen=True, slots=True)
class EmailStats:
    name: str
    sent: int
    opened: int
    replied: int


@dataclass(frozen=True, slots=True)
class HotLine:
    name: str
    company: str
    reason: str
    status: str


@dataclass(frozen=True, slots=True)
class WeekNumbers:
    sent: int = 0
    first_emails: int = 0
    follow_ups: int = 0
    opened: int = 0
    clicked: int = 0
    replies: int = 0
    hot: int = 0
    failed: int = 0
    unsubscribed: int = 0
    bounced: int = 0
    new_leads: int = 0
    team_replies: int = 0
    # Hot leads still waiting for someone on the team.
    waiting: int = 0


@dataclass(frozen=True, slots=True)
class WeeklyReport:
    id: UUID
    tenant_id: UUID
    period_start: date
    period_end: date
    numbers: WeekNumbers
    emails: tuple[EmailStats, ...] = ()
    replies_by_kind: dict[str, int] = field(default_factory=lambda: {})
    hot: tuple[HotLine, ...] = ()
    summary: str = ""
    suggestions: tuple[str, ...] = ()
    created_at: datetime | None = None
    emailed_at: datetime | None = None


def week_of(day: date) -> tuple[date, date]:
    """The Monday and Sunday of the week this day is in."""
    start = day - timedelta(days=day.weekday())
    return start, start + timedelta(days=6)


def last_full_week(now: datetime, time_zone: str) -> tuple[date, date]:
    today = now.astimezone(ZoneInfo(time_zone)).date()
    return week_of(today - timedelta(days=7))


def bounds(start: date, end: date, time_zone: str) -> tuple[datetime, datetime]:
    """The week as UTC instants, from local midnight Monday to local midnight after Sunday."""
    zone = ZoneInfo(time_zone)
    first = datetime.combine(start, time(0), tzinfo=zone)
    after = datetime.combine(end + timedelta(days=1), time(0), tzinfo=zone)
    return first.astimezone(ZoneInfo("UTC")), after.astimezone(ZoneInfo("UTC"))


def _rate(part: int, whole: int) -> str:
    return f"{round(part * 100 / whole)}%" if whole else "0%"


def plain_summary(numbers: WeekNumbers) -> str:
    """A summary in plain words, used when no model is available."""
    if numbers.sent == 0:
        return "Sam sent no emails this week."
    parts = [
        f"Sam sent {numbers.sent} emails ({numbers.first_emails} first emails and "
        f"{numbers.follow_ups} follow-ups).",
        f"About {_rate(numbers.opened, numbers.sent)} were opened and "
        f"{numbers.replies} people replied.",
    ]
    if numbers.hot:
        parts.append(f"{numbers.hot} became hot leads.")
    if numbers.waiting:
        parts.append(f"{numbers.waiting} hot leads are still waiting for your reply.")
    return " ".join(parts)


def plain_suggestions(numbers: WeekNumbers, emails: tuple[EmailStats, ...]) -> tuple[str, ...]:
    tips: list[str] = []
    if numbers.waiting:
        tips.append("Reply to the hot leads that are waiting. A quick answer wins more meetings.")
    if numbers.sent >= 20 and numbers.replies == 0:
        tips.append("No replies yet. Try a shorter email with one clear question.")
    if numbers.sent and numbers.opened * 100 < numbers.sent * 20:
        tips.append(
            "Few emails were opened. Try a plainer subject line, like a note to a colleague."
        )
    if numbers.bounced * 100 > max(numbers.sent, 1) * 3:
        tips.append("Several addresses bounced. Check where your lead list came from.")
    best = max(emails, key=lambda item: (item.replied, item.opened), default=None)
    if best is not None and best.replied and len(emails) > 1:
        tips.append(f'"{best.name}" got the most replies. Consider using it for more leads.')
    if numbers.new_leads == 0:
        tips.append("No new leads were added. Sam works best with a steady list.")
    return tuple(tips[:4])


def to_json(report: WeeklyReport) -> str:
    data = asdict(report)
    for key in ("id", "tenant_id"):
        data.pop(key)
    for key in ("period_start", "period_end", "created_at", "emailed_at"):
        data.pop(key)
    return json.dumps(data)


def from_json(
    text: str,
    *,
    report_id: UUID,
    tenant_id: UUID,
    period_start: date,
    period_end: date,
    created_at: datetime,
    emailed_at: datetime | None,
) -> WeeklyReport:
    data = cast(dict[str, Any], json.loads(text))
    numbers = WeekNumbers(
        **{
            key: int(value)
            for key, value in cast(dict[str, Any], data.get("numbers", {})).items()
            if key in WeekNumbers.__dataclass_fields__
        }
    )
    return WeeklyReport(
        id=report_id,
        tenant_id=tenant_id,
        period_start=period_start,
        period_end=period_end,
        numbers=numbers,
        emails=tuple(EmailStats(**item) for item in data.get("emails", [])),
        replies_by_kind={str(k): int(v) for k, v in data.get("replies_by_kind", {}).items()},
        hot=tuple(HotLine(**item) for item in data.get("hot", [])),
        summary=str(data.get("summary", "")),
        suggestions=tuple(str(item) for item in data.get("suggestions", [])),
        created_at=created_at,
        emailed_at=emailed_at,
    )


def email_text(report: WeeklyReport, *, agent: str, business: str, app_url: str) -> tuple[str, str]:
    n = report.numbers
    subject = (
        f"{agent}'s week for {business or 'your business'}: {n.sent} sent, "
        f"{n.replies} replies, {n.hot} hot leads"
    )
    lines = [
        f"Week of {report.period_start:%B %d} to {report.period_end:%B %d, %Y}",
        "",
        report.summary,
        "",
        f"Emails sent: {n.sent} ({n.first_emails} first, {n.follow_ups} follow-ups)",
        f"Opened: {n.opened} (about {_rate(n.opened, n.sent)}; some mail apps hide opens)",
        f"Clicked a link: {n.clicked}",
        f"Replies: {n.replies}",
        f"New hot leads: {n.hot}",
        f"Hot leads waiting for your reply: {n.waiting}",
        f"Unsubscribed: {n.unsubscribed}    Bad addresses: {n.bounced}",
        f"New leads added: {n.new_leads}",
    ]
    if report.emails:
        lines += ["", "By email:"]
        lines += [
            f"- {item.name}: {item.sent} sent, {item.opened} opened, {item.replied} replies"
            for item in report.emails
        ]
    if report.hot:
        lines += ["", "Hot leads:"]
        lines += [
            f"- {item.name}{f' ({item.company})' if item.company else ''}: {item.status}"
            for item in report.hot[:15]
        ]
    if report.suggestions:
        lines += ["", "Suggestions:"]
        lines += [f"- {tip}" for tip in report.suggestions]
    lines += ["", f"See every report: {app_url}"]
    return subject[:200], "\n".join(lines)
