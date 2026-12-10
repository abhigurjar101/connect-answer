"""The template library: an organization's own voice scripts and letters. Placeholders
from the allowed list only, every save a version, going back saves again, one default per
use, a preview filled with made-up values, and a letter filled from a record, printed and
kept only when asked. All names are invented."""

from __future__ import annotations

import builtins
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.messaging.application.library import LibraryService, TemplateDraft
from connect.modules.messaging.domain.library import (
    LibraryKind,
    LibraryTemplate,
    LibraryVersion,
    clean_body,
    fill,
    spoken_seconds,
)
from connect.modules.messaging.infrastructure.letter_pdf import LetterPdf, wrap
from connect.platform.common.errors import NotFoundError, ValidationError

ORG = UUID("11111111-1111-4111-8111-111111111111")
OTHER = UUID("22222222-2222-4222-8222-222222222222")
PERSON = UUID("33333333-3333-4333-8333-333333333333")
CONTACT = UUID("44444444-4444-4444-8444-444444444444")
NOW = datetime(2026, 12, 3, 9, 0, tzinfo=UTC)


class MemoryLibrary:
    def __init__(self) -> None:
        self.rows: dict[UUID, LibraryTemplate] = {}
        self.history: builtins.list[LibraryVersion] = []

    async def list(
        self, tenant_id: UUID, kind: LibraryKind | None, *, active_only: bool
    ) -> builtins.list[LibraryTemplate]:
        return [
            t
            for t in self.rows.values()
            if t.tenant_id == tenant_id
            and (kind is None or t.kind == kind)
            and (t.active or not active_only)
        ]

    async def get(self, tenant_id: UUID, template_id: UUID) -> LibraryTemplate | None:
        found = self.rows.get(template_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def save(self, template: LibraryTemplate, version: LibraryVersion) -> None:
        self.rows[template.id] = template
        self.history.append(version)

    async def set_state(self, template: LibraryTemplate) -> None:
        self.rows[template.id] = template

    async def clear_default(self, tenant_id: UUID, kind: LibraryKind, use: str) -> None:
        from dataclasses import replace

        for key, row in builtins.list(self.rows.items()):
            if row.tenant_id == tenant_id and row.kind == kind and row.use == use:
                self.rows[key] = replace(row, is_default=False)

    async def versions(self, tenant_id: UUID, template_id: UUID) -> builtins.list[LibraryVersion]:
        return sorted(
            (v for v in self.history if v.template_id == template_id),
            key=lambda v: -v.version,
        )


class Facts:
    def __init__(self) -> None:
        self.asked: builtins.list[tuple[UUID, UUID | None]] = []

    async def values(
        self, tenant_id: UUID, contact_id: UUID, order_id: UUID | None, by: UUID
    ) -> dict[str, str]:
        if contact_id != CONTACT:
            raise NotFoundError("there is no such contact")
        self.asked.append((contact_id, order_id))
        return {
            "first_name": "Robin",
            "last_name": "Example",
            "organization_name": "Fictional Supply",
            "callback_number": "should not appear in a letter",
        }


class Filer:
    def __init__(self) -> None:
        self.kept: builtins.list[tuple[UUID, str, str, bytes]] = []

    async def keep(
        self, tenant_id: UUID, by: UUID, contact_id: UUID, *, kind: str, title: str, data: bytes
    ) -> UUID:
        self.kept.append((contact_id, kind, title, data))
        return uuid4()


class Printer:
    def __init__(self) -> None:
        self.printed: builtins.list[tuple[str, str]] = []

    def pdf(self, title: str, body: str) -> bytes:
        self.printed.append((title, body))
        return b"%PDF-1.4 made up"


def _service(
    store: MemoryLibrary | None = None, printer: Printer | None = None, filer: Filer | None = None
) -> LibraryService:
    return LibraryService(
        store or MemoryLibrary(),
        facts=Facts(),
        printer=printer or Printer(),
        filer=filer,
        now=lambda: NOW,
    )


def test_placeholders_come_only_from_the_allowed_list() -> None:
    assert clean_body("voice", "Hello {first_name}, this is {organization_name}.")
    with pytest.raises(ValidationError, match="not a placeholder a voice script can use"):
        clean_body("voice", "Your birthday is {date_of_birth}")
    with pytest.raises(ValidationError, match="not a placeholder a letter can use"):
        clean_body("letter", "Dear {nickname}")
    with pytest.raises(ValidationError, match="both braces"):
        clean_body("letter", "Dear {first_name")
    with pytest.raises(ValidationError, match="read aloud"):
        clean_body("voice", "<speak>Hello</speak>")
    with pytest.raises(ValidationError, match="under 1000"):
        clean_body("voice", "word " * 300)


def test_fill_leaves_unknown_and_missing_placeholders_empty() -> None:
    assert fill("voice", "Hi {first_name}{date_of_birth}!", {"first_name": "Robin"}) == "Hi Robin!"
    assert fill("letter", "Order {order_number}", {}) == "Order "
    assert spoken_seconds("one two three " * 50) == 60


async def test_each_save_is_a_version_and_going_back_saves_again() -> None:
    store = MemoryLibrary()
    service = _service(store)
    added = await service.add(
        ORG,
        TemplateDraft(
            "voice", "greeting", "Main greeting", "Thanks for calling {organization_name}."
        ),
        by=PERSON,
    )
    assert added.version == 1 and added.active and not added.is_default
    same = await service.change(ORG, added.id, name="Main greeting", body=added.body, by=PERSON)
    assert same.version == 1
    changed = await service.change(
        ORG, added.id, name="Main greeting", body="Hello from {organization_name}.", by=PERSON
    )
    assert changed.version == 2
    back = await service.restore(ORG, added.id, 1, by=PERSON)
    assert back.version == 3 and back.body == added.body
    assert [v.version for v in await service.versions(ORG, added.id)] == [3, 2, 1]
    with pytest.raises(NotFoundError):
        await service.get(OTHER, added.id)
    with pytest.raises(NotFoundError):
        await service.restore(ORG, added.id, 9, by=PERSON)


async def test_one_default_per_use_and_a_switched_off_one_is_never_used() -> None:
    service = _service()
    first = await service.add(ORG, TemplateDraft("voice", "greeting", "One", "Hello."), by=PERSON)
    second = await service.add(ORG, TemplateDraft("voice", "greeting", "Two", "Hi."), by=PERSON)
    await service.make_default(ORG, first.id, by=PERSON)
    await service.make_default(ORG, second.id, by=PERSON)
    assert (await service.get(ORG, first.id)).is_default is False
    assert await service.voice_words(ORG, "greeting", {}) == "Hi."
    await service.switch(ORG, second.id, active=False, by=PERSON)
    assert await service.voice_words(ORG, "greeting", {}) is None
    with pytest.raises(ValidationError, match="switch the template on"):
        await service.make_default(ORG, second.id, by=PERSON)
    with pytest.raises(ValidationError, match="what this voice template is for"):
        await service.add(ORG, TemplateDraft("voice", "sing", "Three", "La."), by=PERSON)


async def test_a_preview_uses_made_up_values() -> None:
    preview = _service().preview_draft("voice", "Hi {first_name}, call {callback_number}.")
    assert preview.text == "Hi Alex, call (555) 010-0100."
    assert preview.seconds > 0
    letter = _service().preview_draft("letter", "Dear {full_name}", "For {first_name}")
    assert letter.title == "For Alex" and letter.seconds == 0


async def test_a_letter_is_filled_from_the_record_and_kept_only_when_asked() -> None:
    printer, filer = Printer(), Filer()
    service = _service(printer=printer, filer=filer)
    voice = await service.add(ORG, TemplateDraft("voice", "voicemail", "VM", "Hi."), by=PERSON)
    letter = await service.add(
        ORG,
        TemplateDraft(
            "letter",
            "letter",
            "Welcome letter",
            "Dear {first_name} {last_name},\n\nWelcome to {organization_name}.",
            title="Welcome",
            document_kind="ot",
        ),
        by=PERSON,
    )
    _template, data = await service.letter(ORG, letter.id, CONTACT, None, by=PERSON)
    assert data.startswith(b"%PDF")
    assert printer.printed[-1] == ("Welcome", "Dear Robin Example,\n\nWelcome to Fictional Supply.")
    assert filer.kept == []
    await service.keep_letter(ORG, letter.id, CONTACT, None, by=PERSON)
    [(contact, kind, title, _data)] = filer.kept
    assert (contact, kind, title) == (CONTACT, "OT", "Welcome letter (version 1)")
    with pytest.raises(ValidationError, match="only a letter"):
        await service.letter(ORG, voice.id, CONTACT, None, by=PERSON)
    with pytest.raises(NotFoundError):
        await service.letter(ORG, letter.id, uuid4(), None, by=PERSON)


def test_the_letter_pdf_wraps_long_words_and_makes_pages() -> None:
    lines = wrap("x" * 300 + "\n\nshort line")
    assert all(len(line) <= 85 for line in lines) and "short line" in lines
    made = LetterPdf().pdf("Heading (one)", "\n".join(f"Line {n}" for n in range(120)))
    assert made.startswith(b"%PDF-1.4") and made.rstrip().endswith(b"%%EOF")
    assert b"/Count 3" in made
    assert b"Heading \\(one\\)" in made
