"""What we noticed about a campaign: per-step results and plain notes with sample sizes.

Replies, positive replies, booking-link clicks and confirmed meetings are what count. A
click on the booking link is shown as a click, never as a meeting; a meeting counts only
when the booking tool confirms it or a person marks it booked (t_0066). Opens are
shown only as a signal, because mail apps and scanners open emails by themselves. A note
is written only once there is enough to go on, and it always says how much that is.
Suggestions are recommendations: nothing here changes a campaign.

Pure: no database, no web framework.
"""

from __future__ import annotations

from dataclasses import dataclass

# Fewer emails than this in a step, or in the campaign, is too early to read anything.
MIN_SAMPLE = 30
# Replies that make a lead worth a person's time.
POSITIVE_KINDS: frozenset[str] = frozenset({"interested", "call_request", "question", "referral"})


@dataclass(frozen=True, slots=True)
class StepStats:
    step: int
    sent: int
    replies: int
    positive: int
    booking_clicks: int
    # A signal only.
    opens: int
    # Confirmed meetings, each counted for the last email before it.
    meetings: int = 0


@dataclass(frozen=True, slots=True)
class StepRow:
    step: int
    sent: int
    replies: int
    positive: int
    booking_clicks: int
    opens: int
    reply_rate: float | None
    positive_rate: float | None
    meetings: int = 0


@dataclass(frozen=True, slots=True)
class Insights:
    steps: tuple[StepRow, ...]
    sent: int
    replies: int
    positive: int
    booking_clicks: int
    opens: int
    reply_rate: float | None
    notes: tuple[str, ...]
    # Recommendations only. Never applied by Sam.
    suggestions: tuple[str, ...]
    meetings: int = 0


def rate(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 1) if whole else None


def _plural(count: int, word: str, many: str = "") -> str:
    return f"{count} {word if count == 1 else (many or word + 's')}"


def insights(stats: list[StepStats], *, min_sample: int = MIN_SAMPLE) -> Insights:
    ordered = sorted(stats, key=lambda item: item.step)
    rows = tuple(
        StepRow(
            step=item.step,
            sent=item.sent,
            replies=item.replies,
            positive=item.positive,
            booking_clicks=item.booking_clicks,
            opens=item.opens,
            reply_rate=rate(item.replies, item.sent),
            positive_rate=rate(item.positive, item.replies),
            meetings=item.meetings,
        )
        for item in ordered
    )
    sent = sum(item.sent for item in ordered)
    replies = sum(item.replies for item in ordered)
    positive = sum(item.positive for item in ordered)
    clicks = sum(item.booking_clicks for item in ordered)
    opens = sum(item.opens for item in ordered)
    meetings = sum(item.meetings for item in ordered)
    notes: list[str] = []
    tips: list[str] = []
    if sent < min_sample:
        notes.append(
            f"Too early to tell: {_plural(sent, 'email')} sent so far. Sam writes notes "
            f"from {min_sample} emails on."
        )
    else:
        notes.append(
            f"{_plural(replies, 'reply', 'replies')} from {_plural(sent, 'email')} sent "
            f"({rate(replies, sent)}%)."
        )
        if replies:
            notes.append(
                f"{positive} of the {_plural(replies, 'reply', 'replies')} "
                f"{'was' if positive == 1 else 'were'} positive (interested, a question or a "
                "referral)."
            )
        measured = [row for row in rows if row.sent >= min_sample]
        if len(measured) >= 2 and replies:
            best = max(measured, key=lambda row: (row.reply_rate or 0, -row.step))
            notes.append(
                f"Email {best.step} brought the most replies for what was sent: "
                f"{best.replies} from {best.sent} ({best.reply_rate}%)."
            )
        last = rows[-1] if rows else None
        if last is not None and last.step > 1 and last.sent >= min_sample and last.replies == 0:
            tips.append(
                f"Email {last.step} has had no replies from {last.sent} sent. You could "
                "rewrite it, or end the sequence one email earlier."
            )
        first = rows[0] if rows else None
        if first is not None and first.sent >= 100 and (first.reply_rate or 0) < 1:
            tips.append(
                f"The first email has {first.replies} replies from {first.sent} sent. A "
                "shorter subject and one clear question often help."
            )
        if replies >= 10 and positive == 0:
            tips.append(
                f"None of the {replies} replies were positive. Check that the audience fits "
                "what the emails offer."
            )
    if clicks:
        notes.append(
            f"{_plural(clicks, 'click')} on your booking link. These are clicks, not "
            "meetings: Sam cannot see your calendar."
        )
    if meetings:
        notes.append(
            f"{_plural(meetings, 'confirmed meeting')}, from your booking tool or marked "
            "booked by your team."
        )
    if opens:
        notes.append(
            f"{_plural(opens, 'open')} seen. Opens are only a signal: some mail apps and "
            "scanners open emails by themselves."
        )
    return Insights(
        steps=rows,
        sent=sent,
        replies=replies,
        positive=positive,
        booking_clicks=clicks,
        opens=opens,
        reply_rate=rate(replies, sent),
        notes=tuple(notes),
        suggestions=tuple(tips),
        meetings=meetings,
    )


def weekly_line(name: str, result: Insights) -> str:
    """One line about a campaign for the weekly summary."""
    if not result.sent:
        return f'Campaign "{name}": nothing sent yet.'
    return (
        f'Campaign "{name}" so far: {result.sent} sent, {result.replies} replies '
        f"({result.positive} positive), {result.booking_clicks} booking-link clicks"
        + (f", {result.meetings} meetings." if result.meetings else ".")
    )
