"""What happened with Sam's emails, one row per lead, and the same as a spreadsheet."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID


@dataclass(frozen=True, slots=True)
class ReportRow:
    lead_id: UUID
    email: str
    name: str
    company: str
    status: str
    emails_sent: int
    last_sent_at: datetime | None
    opens: int
    clicks: int
    # What they said, or empty. Out-of-office and automatic replies do not count.
    reply: str
    # A meeting was set or the lead was won.
    converted: bool


@dataclass(frozen=True, slots=True)
class Totals:
    sent: int
    opened: int
    clicked: int
    replies: int
    hot: int
    failed: int


_FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value: object) -> str:
    """A spreadsheet runs text that starts with = + - or @ as a formula. Lead names come
    from imported files, so a cell that begins that way gets a quote in front of it."""
    text = "" if value is None else str(value)
    return f"'{text}" if text.startswith(_FORMULA_STARTS) else text


def csv_text(rows: list[ReportRow]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(
        [
            "Email",
            "Name",
            "Company",
            "Status",
            "Emails sent",
            "Last sent",
            "Opened",
            "Clicked",
            "Replied",
            "Meeting or won",
        ]
    )
    for row in rows:
        writer.writerow(
            [
                safe_cell(row.email),
                safe_cell(row.name),
                safe_cell(row.company),
                row.status,
                row.emails_sent,
                row.last_sent_at.isoformat() if row.last_sent_at else "",
                row.opens,
                row.clicks,
                safe_cell(row.reply),
                "yes" if row.converted else "",
            ]
        )
    return out.getvalue()
