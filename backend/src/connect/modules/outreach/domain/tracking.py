"""Opens and clicks: the HTML copy of an email, and telling people from mail scanners.

An open is a tiny image fetched when the email is shown, so it is approximate: some mail
apps block images and some fetch them ahead of time. A click goes through a link that
records the visit first. Both are recorded without an address or any device detail.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from html import escape
from typing import Literal
from uuid import UUID

EventKind = Literal["open", "click"]


@dataclass(frozen=True, slots=True)
class Event:
    id: UUID
    tenant_id: UUID
    send_id: UUID
    lead_id: UUID
    kind: EventKind
    url: str
    likely_scanner: bool
    created_at: datetime
    # On a test email. Shown only when test emails are included, never in the weekly report.
    is_test: bool = False


# A visit this soon after sending is a machine: nobody reads an email in three seconds.
SCANNER_WINDOW = timedelta(seconds=3)

_SCANNER_AGENT = re.compile(
    r"bot|crawl|spider|scanner|proofpoint|barracuda|mimecast|safelinks|defender|"
    r"python-requests|python-httpx|curl|wget|headless|go-http|java/|okhttp|preview",
    re.IGNORECASE,
)
_URL = re.compile(r"https?://[^\s<>\"']+")
_TRAILING = ".,;:!?)]}"


def looks_automatic(*, user_agent: str, sent_at: datetime, now: datetime) -> bool:
    """True when a visit looks like a mail scanner or bot rather than a person."""
    if not user_agent.strip() or _SCANNER_AGENT.search(user_agent):
        return True
    return now - sent_at < SCANNER_WINDOW


def safe_target(url: str) -> str | None:
    """The address to send a person on to, or None unless it is a plain web address."""
    cleaned = url.strip()
    if len(cleaned) > 2000 or not re.match(r"^https?://[^\s<>\"']+$", cleaned, re.IGNORECASE):
        return None
    return cleaned


def _link(url: str, wrap: Callable[[str], str] | None) -> str:
    target = url
    trailing = ""
    while target and target[-1] in _TRAILING:
        trailing = target[-1] + trailing
        target = target[:-1]
    href = wrap(target) if wrap is not None else target
    return f'<a href="{escape(href, quote=True)}">{escape(target)}</a>{escape(trailing)}'


def _paragraphs(text: str, wrap: Callable[[str], str] | None) -> str:
    parts: list[str] = []
    for block in text.strip().split("\n\n"):
        line = ""
        position = 0
        for match in _URL.finditer(block):
            line += escape(block[position : match.start()])
            line += _link(match.group(0), wrap)
            position = match.end()
        line += escape(block[position:])
        parts.append(f"<p>{line.replace(chr(10), '<br>')}</p>")
    return "".join(parts)


def html_version(
    *,
    body: str,
    foot: str,
    wrap: Callable[[str], str] | None,
    pixel_url: str,
) -> str:
    """The HTML copy of an email. Links in the message go through `wrap` so a click is
    recorded. Links in the footer, such as unsubscribe, are never wrapped. `pixel_url` is
    the open-tracking image; empty leaves it out."""
    pixel = (
        f'<img src="{escape(pixel_url, quote=True)}" width="1" height="1" alt="" '
        'style="display:block;border:0">'
        if pixel_url
        else ""
    )
    return (
        '<div style="font-family:Segoe UI,Arial,sans-serif;font-size:15px;line-height:1.5;'
        f'color:#201f1e">{_paragraphs(body, wrap)}'
        '<p style="margin-top:24px;border-top:1px solid #e1dfdd;padding-top:12px;'
        f'color:#605e5c;font-size:13px">{_paragraphs(foot, None)}</p>{pixel}</div>'
    )
