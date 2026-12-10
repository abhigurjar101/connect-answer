"""An organization's own voice scripts and letter templates (final parity).

Beside the wording each module registers (`templates.py`), an organization keeps a library
of its own templates of two kinds:

- `voice`: what the voice assistant and outbound calls say: a greeting, the after-hours
  message, a voicemail left, the opening of a call made for the organization. Plain words
  only, read aloud, so no markup (`<` and `>` are refused) and a short length.
- `letter`: a letter or a form printed as a PDF, filled from a contact's record (and an
  order's, when one is named) and kept as a document of the contact when a person says so.

Each template uses placeholders in braces, like `{first_name}`, from a fixed list for its
kind; any other is refused when it is saved. Each save is a new version and every version
is kept: going back to an earlier one saves it again as the newest. A template is switched
off, never deleted. One template of each use may be the default: what a caller asking for
"the greeting" gets.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.modules.messaging.domain.templates import fields_in
from connect.platform.common.errors import ValidationError

LibraryKind = Literal["voice", "letter"]
KINDS: tuple[LibraryKind, ...] = ("voice", "letter")

USES: dict[LibraryKind, dict[str, str]] = {
    "voice": {
        "greeting": "Greeting when the assistant answers",
        "after_hours": "Message outside working hours",
        "voicemail": "Voicemail left on a call",
        "outbound_call": "Opening of a call we make",
        "hold": "While the caller waits",
    },
    "letter": {
        "letter": "Letter",
        "form": "Form",
    },
}

_ORGANIZATION = {
    "organization_name": "Organization name",
    "organization_phone": "Organization phone",
}
_CONTACT = {
    "first_name": "Contact's first name",
    "last_name": "Contact's last name",
}

FIELDS: dict[LibraryKind, dict[str, str]] = {
    # A call may be heard by anyone near the phone: no date of birth, no address, no order.
    "voice": {
        **_ORGANIZATION,
        **_CONTACT,
        "callback_number": "Number to call back",
        "business_hours": "Working hours",
    },
    "letter": {
        **_ORGANIZATION,
        "organization_address": "Organization address",
        **_CONTACT,
        "full_name": "Contact's full name",
        "date_of_birth": "Contact's date of birth",
        "contact_address": "Contact's address",
        "contact_phone": "Contact's phone",
        "order_number": "Order number",
        "order_date": "Date of the order",
        "order_status": "Status of the order",
        "today": "Today's date",
    },
}
"""The placeholders each kind may use. Anything else is refused when saved."""

SAMPLE: dict[str, str] = {
    "organization_name": "Northwind Home Medical",
    "organization_phone": "(555) 010-0100",
    "organization_address": "100 Example Way, Springfield, IL 62701",
    "first_name": "Alex",
    "last_name": "Sample",
    "full_name": "Alex Sample",
    "date_of_birth": "01/02/1960",
    "contact_address": "12 Made Up Lane, Springfield, IL 62702",
    "contact_phone": "(555) 010-0142",
    "order_number": "1001",
    "order_date": "December 1, 2026",
    "order_status": "Open",
    "today": "December 3, 2026",
    "callback_number": "(555) 010-0100",
    "business_hours": "Monday to Friday, 8 to 5",
}
"""Made-up values for a preview. Never a real person's."""

LIMIT: dict[LibraryKind, int] = {"voice": 1000, "letter": 8000}
"""The longest wording of each kind. A voice script of 1000 characters is about a minute."""

WORDS_PER_MINUTE = 150
"""How fast a voice reads, for the spoken length shown in a preview."""

MAX_NAME = 120


@dataclass(frozen=True, slots=True)
class LibraryTemplate:
    id: UUID
    tenant_id: UUID
    kind: LibraryKind
    use: str
    name: str
    body: str
    version: int
    active: bool
    is_default: bool
    created_at: datetime
    updated_at: datetime
    created_by: UUID | None = None
    updated_by: UUID | None = None
    title: str = ""
    """A letter's heading, printed at the top of its first page. Empty for voice."""
    document_kind: str = "OT"
    """The document type a letter is kept as on the contact."""


@dataclass(frozen=True, slots=True)
class LibraryVersion:
    template_id: UUID
    version: int
    name: str
    title: str
    body: str
    saved_at: datetime
    saved_by: UUID | None


def kind_of(value: str) -> LibraryKind:
    for kind in KINDS:
        if kind == value:
            return kind
    raise ValidationError("choose voice or letter")


def clean_use(kind: LibraryKind, use: str) -> str:
    use = use.strip()
    if use not in USES[kind]:
        raise ValidationError(f"choose what this {kind} template is for")
    return use


def clean_name(name: str) -> str:
    name = " ".join(name.split())
    if not 2 <= len(name) <= MAX_NAME:
        raise ValidationError(f"give the template a name of 2 to {MAX_NAME} characters")
    return name


def clean_title(kind: LibraryKind, title: str) -> str:
    title = " ".join(title.split())
    if kind == "voice":
        return ""
    if len(title) > MAX_NAME:
        raise ValidationError(f"keep the heading under {MAX_NAME} characters")
    _check_fields(kind, title)
    return title


def _check_fields(kind: LibraryKind, text: str) -> None:
    if text.count("{") != text.count("}"):
        raise ValidationError("a placeholder needs both braces, like {first_name}")
    allowed = FIELDS[kind]
    for name in fields_in(text):
        if name not in allowed:
            what = "a voice script" if kind == "voice" else "a letter"
            raise ValidationError(f"{{{name}}} is not a placeholder {what} can use")


def clean_body(kind: LibraryKind, body: str) -> str:
    """Refuse wording that is empty, too long, or uses a placeholder not on the list. A
    voice script is plain words: no markup."""
    text = body.replace("\r\n", "\n").strip()
    if not text:
        raise ValidationError("write the words of the template")
    if len(text) > LIMIT[kind]:
        raise ValidationError(f"keep the wording under {LIMIT[kind]} characters")
    if kind == "voice" and ("<" in text or ">" in text):
        raise ValidationError("a voice script is read aloud: leave out < and >")
    _check_fields(kind, text)
    return text


def fill(kind: LibraryKind, text: str, values: Mapping[str, str]) -> str:
    """The words with the placeholders filled. A placeholder with no value is left empty;
    one not on the list (never saved, but say an old row) is dropped."""
    allowed = FIELDS[kind]
    out: list[str] = []
    rest = text
    while True:
        start = rest.find("{")
        end = rest.find("}", start + 1) if start >= 0 else -1
        if start < 0 or end < 0:
            out.append(rest)
            break
        out.append(rest[:start])
        name = rest[start + 1 : end].strip()
        out.append(values.get(name, "") if name in allowed else "")
        rest = rest[end + 1 :]
    return "".join(out)


def spoken_seconds(text: str) -> int:
    """About how long a voice takes to say this."""
    words = len(text.split())
    return round(words * 60 / WORDS_PER_MINUTE)


def sample_values(kind: LibraryKind) -> dict[str, str]:
    return {name: SAMPLE[name] for name in FIELDS[kind] if name in SAMPLE}
