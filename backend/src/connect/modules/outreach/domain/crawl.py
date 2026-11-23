"""Reading a whole website for the Brain.

Sam starts from the address the customer gives, reads the site's sitemap if it has one,
then follows links on the same site. Pages that usually hold what a salesperson needs
(about, team, contact, pricing, services, FAQ, reviews) are read first. Only pages of the
same site are read, never more than `MAX_PAGES`, and paths the site's robots.txt asks
crawlers to avoid are skipped.

What Sam learns is kept: a page whose text has not changed since the last read is not read
again, a fact Sam already has is not stored twice, and every new read adds to the Brain.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal, cast
from urllib.parse import urldefrag, urlsplit, urlunsplit
from uuid import UUID

from connect.platform.common.errors import ValidationError

MAX_PAGES = 60
MAX_TEXT_PER_PAGE = 12_000
CHUNK = 24_000
PROFILE_TEXT = 30_000
# Once a month a site is read again, so the Brain keeps up with the business.
RECRAWL_DAYS = 30

CrawlStatus = Literal["queued", "running", "done", "failed"]

_SKIP_EXTENSIONS = (
    ".pdf",
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".svg",
    ".webp",
    ".ico",
    ".css",
    ".js",
    ".zip",
    ".mp4",
    ".mp3",
    ".mov",
    ".doc",
    ".docx",
    ".xls",
    ".xlsx",
    ".ppt",
    ".pptx",
    ".xml",
    ".json",
    ".rss",
)
_SKIP_PATHS = re.compile(
    r"/(wp-admin|wp-login|login|signin|sign-in|logout|cart|checkout|account|my-account|"
    r"feed|tag|tags|author|search|cdn-cgi)(/|$)",
    re.IGNORECASE,
)
# Read these first: where the people, prices and ways to get in touch usually are.
_FIRST = (
    ("about", 10),
    ("team", 10),
    ("our-team", 10),
    ("staff", 9),
    ("leadership", 9),
    ("people", 8),
    ("founder", 9),
    ("contact", 10),
    ("pricing", 10),
    ("price", 9),
    ("plans", 9),
    ("fees", 8),
    ("rates", 8),
    ("services", 8),
    ("service", 7),
    ("products", 7),
    ("solutions", 7),
    ("faq", 8),
    ("faqs", 8),
    ("testimonials", 7),
    ("reviews", 7),
    ("case-studies", 6),
    ("locations", 6),
    ("location", 6),
    ("hours", 6),
    ("who-we-are", 9),
    ("what-we-do", 9),
    ("how-it-works", 7),
)

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
_PHONE = re.compile(r"(?:\+?1[\s.-]?)?\(?\b\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}\b")


@dataclass(frozen=True, slots=True)
class Crawl:
    id: UUID
    tenant_id: UUID
    url: str
    status: CrawlStatus
    pages_found: int
    pages_read: int
    facts_added: int
    error: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


@dataclass(frozen=True, slots=True)
class TeamMember:
    name: str
    role: str


@dataclass(frozen=True, slots=True)
class Profile:
    """What a salesperson would want to know about the business, in one place."""

    name: str = ""
    summary: str = ""
    services: tuple[str, ...] = ()
    audience: str = ""
    owner: TeamMember | None = None
    team: tuple[TeamMember, ...] = ()
    emails: tuple[str, ...] = ()
    phones: tuple[str, ...] = ()
    address: str = ""
    hours: str = ""
    pricing: tuple[str, ...] = ()
    locations: tuple[str, ...] = ()
    proof: tuple[str, ...] = ()
    # What Sam looked for and did not find, so the person can add it by hand.
    missing: tuple[str, ...] = field(default_factory=tuple)


def normalize(url: str) -> str:
    """One spelling per page: no fragment, lower-case host, no trailing slash."""
    plain, _ = urldefrag(url.strip())
    parts = urlsplit(plain)
    path = re.sub(r"/{2,}", "/", parts.path or "/")
    if len(path) > 1:
        path = path.rstrip("/")
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, parts.query, ""))


def start_url(url: str) -> str:
    cleaned = url.strip()
    if not cleaned:
        raise ValidationError("enter your website address")
    if not re.match(r"^https?://", cleaned, re.IGNORECASE):
        cleaned = f"https://{cleaned}"
    parts = urlsplit(cleaned)
    if not parts.hostname or "." not in parts.hostname:
        raise ValidationError("enter a website address such as https://www.example.com")
    return normalize(cleaned)


def site_of(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def same_site(url: str, site: str) -> bool:
    return site_of(url) == site


def worth_reading(url: str, site: str) -> bool:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not same_site(url, site):
        return False
    path = parts.path.lower()
    if path.endswith(_SKIP_EXTENSIONS) or _SKIP_PATHS.search(path):
        return False
    # Endless calendars and paged lists add nothing new.
    return not re.search(r"(page|paged|p)=\d{2,}|/page/\d{2,}", f"{path}?{parts.query}")


def priority(url: str) -> int:
    path = urlsplit(url).path.lower().strip("/")
    if not path:
        return 20
    words = re.split(r"[/_\-.]+", path)
    score = max((points for word, points in _FIRST if word in words or word in path), default=0)
    # Shallow pages are usually the main ones.
    return score + max(0, 4 - path.count("/"))


def blocked_paths(robots: str) -> tuple[str, ...]:
    """The paths robots.txt asks every crawler to avoid."""
    blocked: list[str] = []
    applies = False
    for raw in robots.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        key, _, value = line.partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            applies = value == "*"
        elif key == "disallow" and applies and value:
            blocked.append(value)
    return tuple(blocked)


def allowed(url: str, blocked: tuple[str, ...]) -> bool:
    path = urlsplit(url).path or "/"
    return not any(path.startswith(rule.rstrip("*")) for rule in blocked)


def sitemap_urls(xml: str) -> list[str]:
    return [match.strip() for match in re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml)][:500]


def contacts_in(text: str, site: str) -> tuple[list[str], list[str]]:
    """Email addresses on the site's own domain first, and phone numbers, as found."""
    emails: list[str] = []
    for found in _EMAIL.findall(text):
        address = found.lower()
        if address not in emails and not address.endswith((".png", ".jpg", ".webp")):
            emails.append(address)
    emails.sort(key=lambda address: not address.endswith(site))
    phones: list[str] = []
    for found in _PHONE.findall(text):
        digits = re.sub(r"\D", "", found)
        if len(digits) >= 10 and digits not in [re.sub(r"\D", "", p) for p in phones]:
            phones.append(found.strip())
    return emails[:10], phones[:5]


def chunks(pages: list[tuple[str, str, str]]) -> list[str]:
    """Pages (address, title, text) packed into pieces small enough for one reading."""
    pieces: list[str] = []
    current = ""
    for url, title, text in pages:
        block = f'<page url="{url}" title="{title[:120]}">\n{text[:MAX_TEXT_PER_PAGE]}\n</page>\n'
        if current and len(current) + len(block) > CHUNK:
            pieces.append(current)
            current = ""
        current += block
    if current:
        pieces.append(current)
    return pieces


def _strings(value: object, limit: int, size: int = 200) -> tuple[str, ...]:
    if not isinstance(value, list):
        return ()
    found = [" ".join(str(item).split())[:size] for item in cast(list[object], value) if item]
    return tuple(item for item in found if item)[:limit]


def _member(value: object) -> TeamMember | None:
    if not isinstance(value, dict):
        return None
    data = cast(dict[str, Any], value)
    name = " ".join(str(data.get("name", "")).split())[:80]
    role = " ".join(str(data.get("role", "")).split())[:80]
    return TeamMember(name=name, role=role) if name else None


def parse_profile(raw: str) -> Profile:
    """A profile from a model's JSON answer. Fields that are missing or the wrong shape
    are left empty, never guessed."""
    start, end = raw.find("{"), raw.rfind("}")
    if start < 0 or end <= start:
        raise ValidationError("Sam could not read the website this time. Try again later.")
    try:
        data = json.loads(raw[start : end + 1])
    except ValueError as exc:
        raise ValidationError("Sam could not read the website this time. Try again later.") from exc
    if not isinstance(data, dict):
        raise ValidationError("Sam could not read the website this time. Try again later.")
    found = cast(dict[str, Any], data)
    team = tuple(
        member
        for member in (_member(item) for item in cast(list[object], found.get("team") or []))
        if member is not None
    )[:30]
    contact = (
        cast(dict[str, Any], found.get("contact") or {})
        if isinstance(found.get("contact"), dict)
        else {}
    )

    def text(value: object, size: int) -> str:
        return " ".join(str(value or "").split())[:size]

    return Profile(
        name=text(found.get("name"), 120),
        summary=text(found.get("summary"), 600),
        services=_strings(found.get("services"), 20),
        audience=text(found.get("audience"), 300),
        owner=_member(found.get("owner")),
        team=team,
        emails=_strings(contact.get("emails"), 10, 120),
        phones=_strings(contact.get("phones"), 5, 40),
        address=text(contact.get("address"), 300),
        hours=text(contact.get("hours"), 200),
        pricing=_strings(found.get("pricing"), 20),
        locations=_strings(found.get("locations"), 10),
        proof=_strings(found.get("proof"), 10, 300),
    )


def merge(old: Profile | None, new: Profile, *, emails: list[str], phones: list[str]) -> Profile:
    """The newest reading wins field by field; what it did not find is kept from before,
    and contact details found on the pages fill any gap."""

    def pick(fresh: Any, before: Any) -> Any:
        return fresh if fresh else before

    base = old or Profile()
    merged = Profile(
        name=pick(new.name, base.name),
        summary=pick(new.summary, base.summary),
        services=pick(new.services, base.services),
        audience=pick(new.audience, base.audience),
        owner=pick(new.owner, base.owner),
        team=pick(new.team, base.team),
        emails=pick(new.emails, base.emails) or tuple(emails),
        phones=pick(new.phones, base.phones) or tuple(phones),
        address=pick(new.address, base.address),
        hours=pick(new.hours, base.hours),
        pricing=pick(new.pricing, base.pricing),
        locations=pick(new.locations, base.locations),
        proof=pick(new.proof, base.proof),
    )
    gaps = [
        label
        for label, value in (
            ("what you do", merged.summary),
            ("who runs the business", merged.owner),
            ("your team", merged.team),
            ("how to reach you", merged.emails or merged.phones),
            ("your prices", merged.pricing),
            ("your services", merged.services),
        )
        if not value
    ]
    return _with_missing(merged, tuple(gaps))


def _with_missing(profile: Profile, missing: tuple[str, ...]) -> Profile:
    from dataclasses import replace

    return replace(profile, missing=missing)


def profile_facts(profile: Profile) -> list[tuple[str, str]]:
    """The profile as facts for the Brain."""
    facts: list[tuple[str, str]] = []
    name = profile.name or "The business"
    if profile.summary:
        facts.append(("about", profile.summary))
    if profile.services:
        facts.append(("offer", f"{name} offers: {', '.join(profile.services)}."[:600]))
    if profile.audience:
        facts.append(("audience", f"{name} serves {profile.audience}"[:600]))
    if profile.owner:
        role = f", {profile.owner.role}" if profile.owner.role else ""
        facts.append(("team", f"{profile.owner.name}{role}, leads {name}."[:600]))
    for member in profile.team:
        role = f" is {member.role}" if member.role else " is on the team"
        facts.append(("team", f"{member.name}{role} at {name}."[:600]))
    contact = [*profile.emails[:3], *profile.phones[:2]]
    if contact:
        facts.append(("contact", f"Contact {name}: {', '.join(contact)}."[:600]))
    if profile.address:
        facts.append(("contact", f"{name} is at {profile.address}."[:600]))
    if profile.hours:
        facts.append(("contact", f"Opening hours: {profile.hours}"[:600]))
    for line in profile.pricing:
        facts.append(("offer", f"Pricing: {line}"[:600]))
    if profile.locations:
        facts.append(("about", f"Locations: {', '.join(profile.locations)}."[:600]))
    for line in profile.proof:
        facts.append(("proof", line[:600]))
    return facts


def profile_json(profile: Profile) -> str:
    def member(item: TeamMember | None) -> dict[str, str] | None:
        return None if item is None else {"name": item.name, "role": item.role}

    return json.dumps(
        {
            "name": profile.name,
            "summary": profile.summary,
            "services": list(profile.services),
            "audience": profile.audience,
            "owner": member(profile.owner),
            "team": [member(item) for item in profile.team],
            "contact": {
                "emails": list(profile.emails),
                "phones": list(profile.phones),
                "address": profile.address,
                "hours": profile.hours,
            },
            "pricing": list(profile.pricing),
            "locations": list(profile.locations),
            "proof": list(profile.proof),
            "missing": list(profile.missing),
        }
    )


def profile_from_json(text: str) -> Profile:
    profile = parse_profile(text)
    data = json.loads(text)
    missing = _strings(data.get("missing") if isinstance(data, dict) else None, 10)
    return _with_missing(profile, missing)
