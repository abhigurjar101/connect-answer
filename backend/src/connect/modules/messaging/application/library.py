"""The template library use cases: an organization's own voice scripts and letters.

Every call names the organization; a template of another organization is answered as not
found. What a letter is filled with comes through `LetterFacts` (the host asks `contacts`,
`orders` and `tenants`), it is printed by `LetterPrinter`, and kept as a document of the
contact by `LetterFiler` (the host's `documents`) only when a person asks. Nothing is sent
from here.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Protocol
from uuid import UUID, uuid4

from connect.modules.messaging.domain.library import (
    FIELDS,
    LibraryKind,
    LibraryTemplate,
    LibraryVersion,
    clean_body,
    clean_name,
    clean_title,
    clean_use,
    fill,
    kind_of,
    sample_values,
    spoken_seconds,
)
from connect.platform.common.errors import NotFoundError, ValidationError
from connect.platform.common.time import utcnow


class LibraryStore(Protocol):
    async def list(
        self, tenant_id: UUID, kind: LibraryKind | None, *, active_only: bool
    ) -> list[LibraryTemplate]: ...

    async def get(self, tenant_id: UUID, template_id: UUID) -> LibraryTemplate | None: ...

    async def save(self, template: LibraryTemplate, version: LibraryVersion) -> None:
        """Write the template as it now is and add the version."""
        ...

    async def set_state(self, template: LibraryTemplate) -> None:
        """Write `active` and `is_default` only."""
        ...

    async def clear_default(self, tenant_id: UUID, kind: LibraryKind, use: str) -> None: ...

    async def versions(self, tenant_id: UUID, template_id: UUID) -> list[LibraryVersion]: ...


class LetterFacts(Protocol):
    async def values(
        self, tenant_id: UUID, contact_id: UUID, order_id: UUID | None, by: UUID
    ) -> dict[str, str]:
        """The placeholder values for this contact (and order). Raises `NotFoundError`
        when the contact or the order is not the organization's."""
        ...


class LetterPrinter(Protocol):
    def pdf(self, title: str, body: str) -> bytes: ...


class LetterFiler(Protocol):
    async def keep(
        self,
        tenant_id: UUID,
        by: UUID,
        contact_id: UUID,
        *,
        kind: str,
        title: str,
        data: bytes,
    ) -> UUID: ...


@dataclass(frozen=True, slots=True)
class Preview:
    title: str
    text: str
    seconds: int
    """About how long it takes to say, for a voice script; 0 for a letter."""
    values: dict[str, str]


@dataclass(frozen=True, slots=True)
class TemplateDraft:
    kind: str
    use: str
    name: str
    body: str
    title: str = ""
    document_kind: str = "OT"


def _document_kind(value: str) -> str:
    value = value.strip().upper() or "OT"
    if not value.replace("_", "").isalnum() or len(value) > 20:
        raise ValidationError("choose a document type")
    return value


class LibraryService:
    def __init__(
        self,
        store: LibraryStore,
        *,
        facts: LetterFacts | None = None,
        printer: LetterPrinter | None = None,
        filer: LetterFiler | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._facts = facts
        self._printer = printer
        self._filer = filer
        self._now = now
        self._new_id = new_id

    async def list(
        self, tenant_id: UUID, kind: str | None = None, *, active_only: bool = False
    ) -> list[LibraryTemplate]:
        return await self._store.list(
            tenant_id, kind_of(kind) if kind else None, active_only=active_only
        )

    async def get(self, tenant_id: UUID, template_id: UUID) -> LibraryTemplate:
        found = await self._store.get(tenant_id, template_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("there is no such template")
        return found

    async def versions(self, tenant_id: UUID, template_id: UUID) -> list[LibraryVersion]:
        await self.get(tenant_id, template_id)
        return await self._store.versions(tenant_id, template_id)

    async def add(self, tenant_id: UUID, draft: TemplateDraft, *, by: UUID) -> LibraryTemplate:
        kind = kind_of(draft.kind)
        now = self._now()
        template = LibraryTemplate(
            id=self._new_id(),
            tenant_id=tenant_id,
            kind=kind,
            use=clean_use(kind, draft.use),
            name=clean_name(draft.name),
            title=clean_title(kind, draft.title),
            body=clean_body(kind, draft.body),
            document_kind=_document_kind(draft.document_kind) if kind == "letter" else "",
            version=1,
            active=True,
            is_default=False,
            created_at=now,
            updated_at=now,
            created_by=by,
            updated_by=by,
        )
        await self._store.save(template, self._version(template, by))
        return template

    async def change(
        self,
        tenant_id: UUID,
        template_id: UUID,
        *,
        name: str,
        body: str,
        title: str = "",
        document_kind: str = "OT",
        by: UUID,
    ) -> LibraryTemplate:
        """Save new wording as the next version. The same wording saves nothing."""
        before = await self.get(tenant_id, template_id)
        kind = before.kind
        changed = replace(
            before,
            name=clean_name(name),
            title=clean_title(kind, title),
            body=clean_body(kind, body),
            document_kind=_document_kind(document_kind) if kind == "letter" else "",
        )
        if (changed.name, changed.title, changed.body, changed.document_kind) == (
            before.name,
            before.title,
            before.body,
            before.document_kind,
        ):
            return before
        saved = replace(changed, version=before.version + 1, updated_at=self._now(), updated_by=by)
        await self._store.save(saved, self._version(saved, by))
        return saved

    async def restore(
        self, tenant_id: UUID, template_id: UUID, version: int, *, by: UUID
    ) -> LibraryTemplate:
        """Go back to an earlier version: it is saved again as the newest."""
        before = await self.get(tenant_id, template_id)
        earlier = next(
            (v for v in await self._store.versions(tenant_id, template_id) if v.version == version),
            None,
        )
        if earlier is None:
            raise NotFoundError("there is no such version")
        return await self.change(
            tenant_id,
            template_id,
            name=earlier.name,
            title=earlier.title,
            body=earlier.body,
            document_kind=before.document_kind or "OT",
            by=by,
        )

    async def switch(
        self, tenant_id: UUID, template_id: UUID, *, active: bool, by: UUID
    ) -> LibraryTemplate:
        before = await self.get(tenant_id, template_id)
        saved = replace(
            before,
            active=active,
            is_default=before.is_default and active,
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.set_state(saved)
        return saved

    async def make_default(
        self, tenant_id: UUID, template_id: UUID, *, by: UUID
    ) -> LibraryTemplate:
        """The one template of its use a caller gets. A switched-off one cannot be."""
        before = await self.get(tenant_id, template_id)
        if not before.active:
            raise ValidationError("switch the template on before making it the default")
        await self._store.clear_default(tenant_id, before.kind, before.use)
        saved = replace(before, is_default=True, updated_at=self._now(), updated_by=by)
        await self._store.set_state(saved)
        return saved

    async def default(self, tenant_id: UUID, kind: str, use: str) -> LibraryTemplate | None:
        """The default active template of this use, for the voice assistant or a caller."""
        for template in await self._store.list(tenant_id, kind_of(kind), active_only=True):
            if template.use == use and template.is_default:
                return template
        return None

    async def voice_words(self, tenant_id: UUID, use: str, values: Mapping[str, str]) -> str | None:
        """The default voice script of this use, filled; None when the organization has
        none, so the caller keeps its own words."""
        found = await self.default(tenant_id, "voice", use)
        return fill("voice", found.body, values) if found is not None else None

    # ---- previews and letters --------------------------------------------------------

    def preview_draft(self, kind: str, body: str, title: str = "") -> Preview:
        """The wording filled with made-up values, before or after it is saved."""
        checked = kind_of(kind)
        values = sample_values(checked)
        clean = clean_body(checked, body)
        heading = clean_title(checked, title)
        text = fill(checked, clean, values)
        return Preview(
            title=fill(checked, heading, values),
            text=text,
            seconds=spoken_seconds(text) if checked == "voice" else 0,
            values=values,
        )

    def sample_pdf(self, body: str, title: str = "") -> bytes:
        preview = self.preview_draft("letter", body, title)
        return self._print(preview.title, preview.text)

    def _print(self, title: str, text: str) -> bytes:
        if self._printer is None:
            raise ValidationError("printing letters is not set up")
        return self._printer.pdf(title, text)

    async def letter(
        self,
        tenant_id: UUID,
        template_id: UUID,
        contact_id: UUID,
        order_id: UUID | None,
        *,
        by: UUID,
    ) -> tuple[LibraryTemplate, bytes]:
        """The letter filled from the contact's (and the order's) record, as a PDF. Nothing
        is kept: the person looks at it first."""
        template = await self.get(tenant_id, template_id)
        if template.kind != "letter":
            raise ValidationError("only a letter template makes a PDF")
        if not template.active:
            raise ValidationError("this template is switched off")
        if self._facts is None:
            raise ValidationError("filling letters from records is not set up")
        values = await self._facts.values(tenant_id, contact_id, order_id, by)
        allowed = FIELDS["letter"]
        values = {name: value for name, value in values.items() if name in allowed}
        return template, self._print(
            fill("letter", template.title, values), fill("letter", template.body, values)
        )

    async def keep_letter(
        self,
        tenant_id: UUID,
        template_id: UUID,
        contact_id: UUID,
        order_id: UUID | None,
        *,
        by: UUID,
    ) -> UUID:
        """Make the letter and keep it as a document of the contact."""
        template, data = await self.letter(tenant_id, template_id, contact_id, order_id, by=by)
        if self._filer is None:
            raise ValidationError("keeping letters as documents is not set up")
        return await self._filer.keep(
            tenant_id,
            by,
            contact_id,
            kind=template.document_kind or "OT",
            title=f"{template.name} (version {template.version})",
            data=data,
        )

    def _version(self, template: LibraryTemplate, by: UUID) -> LibraryVersion:
        return LibraryVersion(
            template_id=template.id,
            version=template.version,
            name=template.name,
            title=template.title,
            body=template.body,
            saved_at=template.updated_at,
            saved_by=by,
        )


def placeholder_list(kind: str) -> Sequence[tuple[str, str]]:
    return list(FIELDS[kind_of(kind)].items())
