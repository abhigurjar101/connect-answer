"""The one email Sam sends, with merge fields filled in per lead."""

from __future__ import annotations

import re
from dataclasses import dataclass
from uuid import UUID

from connect.modules.outreach.domain.agent import Settings
from connect.modules.outreach.domain.lead import Lead
from connect.platform.common.errors import ValidationError

MAX_WORDS = 500
MAX_CHARS = 4000
MAX_SUBJECT = 150

# What each field is filled from. Lead fields can be empty for one lead and not another.
MERGE_FIELDS: tuple[str, ...] = (
    "firstName",
    "lastName",
    "company",
    "title",
    "city",
    "industry",
    "senderName",
    "businessName",
    "bookingLink",
)
MAX_FALLBACK = 40

# {{firstName}}, {{custom.ehr_system}}, or {{firstName|there}} fallback.
_FIELD = re.compile(r"\{\{\s*([A-Za-z_][\w.]*)\s*(?:\|([^{}|]*))?\}\}")
_CUSTOM_TAG = re.compile(r"^custom\.[a-z][a-z0-9_]{0,63}$")
BOOKING_LINE = "Pick a time that suits you: {url}"


@dataclass(frozen=True, slots=True)
class EmailTemplate:
    subject: str
    body: str
    # Which saved email this is, when it is one of the organization's emails.
    template_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class Preview:
    subject: str
    body: str
    # Fields this lead has no value for. Sam must not send while any are missing.
    missing: tuple[str, ...]


def clean_template(*, subject: str, body: str) -> EmailTemplate:
    cleaned_subject = " ".join(subject.split())
    cleaned_body = body.replace("\r\n", "\n").strip()
    if not cleaned_subject:
        raise ValidationError("enter a subject")
    if len(cleaned_subject) > MAX_SUBJECT:
        raise ValidationError(f"the subject is too long (at most {MAX_SUBJECT} characters)")
    if not cleaned_body:
        raise ValidationError("write the email")
    if len(cleaned_body) > MAX_CHARS:
        raise ValidationError(f"the email is too long (at most {MAX_CHARS} characters)")
    if len(cleaned_body.split()) > MAX_WORDS:
        raise ValidationError(f"the email is too long (at most {MAX_WORDS} words)")
    found = _FIELD.findall(f"{cleaned_subject}\n{cleaned_body}")
    if any(len(fallback.strip()) > MAX_FALLBACK for _, fallback in found):
        raise ValidationError(
            f"a word used when a detail is missing is at most {MAX_FALLBACK} characters"
        )
    unknown = sorted(
        {name for name, _ in found if name not in MERGE_FIELDS and not _CUSTOM_TAG.fullmatch(name)}
    )
    if unknown:
        listed = ", ".join("{{" + name + "}}" for name in unknown)
        raise ValidationError(f"unknown merge field: {listed}")
    return EmailTemplate(subject=cleaned_subject, body=cleaned_body)


def uses(text: str, field: str) -> bool:
    return any(name == field for name, _ in _FIELD.findall(text))


def render(template: EmailTemplate, *, lead: Lead, settings: Settings) -> Preview:
    """The email as one lead gets it: blanks filled in, then the booking line and the
    signature added. A blank with a fallback ({{firstName|there}}) never counts as
    missing; one without a fallback and without a value does, and stops the send."""
    values = {
        "firstName": lead.first_name,
        "lastName": lead.last_name,
        "company": lead.company,
        "title": lead.title,
        "city": lead.city,
        "industry": lead.industry,
        "senderName": settings.sender_name,
        "businessName": settings.business_name,
        "bookingLink": settings.booking_url,
    }
    missing: list[str] = []

    def fill(match: re.Match[str]) -> str:
        name, fallback = match.group(1), match.group(2)
        if name.startswith("custom."):
            value = str(lead.custom_fields.get(name[7:], ""))
        else:
            value = values.get(name, "")
        if value:
            return value
        if fallback is not None:
            return fallback.strip()
        if name not in missing:
            missing.append(name)
        return ""

    body = template.body
    if settings.booking_url and settings.append_booking and not uses(body, "bookingLink"):
        body = f"{body}\n\n{BOOKING_LINE.format(url=settings.booking_url)}"
    if settings.signature:
        body = f"{body}\n\n{settings.signature}"
    return Preview(
        subject=_FIELD.sub(fill, template.subject),
        body=_FIELD.sub(fill, body),
        missing=tuple(missing),
    )
