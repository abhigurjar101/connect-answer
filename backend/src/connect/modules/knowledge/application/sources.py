"""An organization's source registry: register a source (its owner, scope and dates), read
its text from the linked document, send it for review, approve, send back or retire it; and
the library updates the organization is told of.

Who may do it is decided by the route (`knowledge.sources.change` to write and send for
review, `knowledge.sources.review` to approve, send back and retire). An approved source's
text is indexed for policy search; a retired one is taken out.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID, uuid4

from connect.modules.knowledge.application.library import embed_all
from connect.modules.knowledge.application.ports import (
    DocumentTexts,
    Embedder,
    LibraryStore,
    OrgImpactReader,
    OrgStore,
)
from connect.modules.knowledge.domain.library import Change, OrgImpact
from connect.modules.knowledge.domain.passages import Passage, chunk
from connect.modules.knowledge.domain.sources import (
    SOURCE_KINDS,
    AccessState,
    HistoryLine,
    OrgSource,
    SourceDraft,
    Viewer,
    approve,
    changed,
    clean_draft,
    may_see,
    record_access,
    retire,
    send_back,
    submit,
)
from connect.platform.common.errors import (
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.time import utcnow

MAX_PAGE = 200


class OrgSourceService:
    def __init__(
        self,
        store: OrgStore,
        *,
        documents: DocumentTexts | None = None,
        embedder: Embedder | None = None,
        impact: OrgImpactReader | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._impact = impact
        self._store = store
        self._documents = documents
        self._embedder = embedder
        self._now = now
        self._new_id = new_id

    async def page(
        self,
        tenant_id: UUID,
        *,
        status: str = "",
        kind: str = "",
        query: str = "",
        limit: int = 50,
        offset: int = 0,
        viewer: Viewer | None = None,
        access: str = "",
    ) -> tuple[list[OrgSource], int]:
        """A page of the registry. A source restricted to named people or roles is left
        out for anyone else, as if it were not there."""
        if kind and kind not in SOURCE_KINDS:
            raise ValidationError("that is not a kind of source")
        rows, total = await self._store.sources(
            tenant_id,
            status=status.strip(),
            kind=kind,
            query=" ".join(query.split())[:100],
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )
        shown = [r for r in rows if viewer is None or may_see(r, viewer)]
        if access:
            shown = [r for r in shown if r.governance.access_state == access]
        return shown, total - (len(rows) - len(shown))

    async def existing(
        self, tenant_id: UUID, source_id: UUID, viewer: Viewer | None = None
    ) -> OrgSource:
        found = await self._store.source(tenant_id, source_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that source is not in your registry")
        if viewer is not None and not may_see(found, viewer):
            # Refused as not found: a person without access is not told it exists.
            raise NotFoundError("that source is not in your registry")
        return found

    async def history(
        self, tenant_id: UUID, source_id: UUID, viewer: Viewer | None = None
    ) -> list[HistoryLine]:
        await self.existing(tenant_id, source_id, viewer)
        return await self._store.history(tenant_id, source_id)

    async def dependencies(self, tenant_id: UUID, viewer: Viewer | None = None) -> list[OrgSource]:
        """Sources known but not readable: open dependencies the organization still has
        to get access to. They are never searched or read by the rule assistant."""
        found: list[OrgSource] = []
        offset = 0
        while True:
            rows, total = await self._store.sources(
                tenant_id, status="", kind="", query="", limit=MAX_PAGE, offset=offset
            )
            found += [
                r
                for r in rows
                if r.governance.access_state == "inaccessible"
                and (viewer is None or may_see(r, viewer))
            ]
            offset += MAX_PAGE
            if offset >= total or not rows:
                return found

    async def record_access(
        self,
        tenant_id: UUID,
        by: UUID,
        source_id: UUID,
        state: AccessState,
        note: str = "",
        viewer: Viewer | None = None,
    ) -> OrgSource:
        """Record whether the source can be read. A source recorded as not readable is
        taken out of search until it is recorded readable and approved again."""
        found = await self.existing(tenant_id, source_id, viewer)
        updated = record_access(found, state, note, by=by, at=self._now())
        await self._store.save_source(updated)
        if state == "inaccessible":
            await self._store.replace_passages(tenant_id, found.id, [])
        elif found.review_status == "approved":
            await self._store.replace_passages(tenant_id, updated.id, await self._passages(updated))
        action = "recorded as not readable" if state == "inaccessible" else "recorded as readable"
        await self._note(updated, action, by, note)
        return updated

    async def check_access(
        self, tenant_id: UUID, by: UUID, source_id: UUID, viewer: Viewer | None = None
    ) -> OrgSource:
        """Try to open the linked document as this person. A document that cannot be
        opened (gone, or not allowed) is recorded on the source as known but not readable,
        with the reason; one that opens is recorded readable."""
        found = await self.existing(tenant_id, source_id, viewer)
        if found.document_id is None:
            raise ValidationError("link the source to a document first")
        if self._documents is None:
            raise ServiceUnavailableError("documents are not set up here")
        try:
            await self._documents.text(tenant_id, found.document_id, by)
        except (NotFoundError, ServiceUnavailableError) as error:
            return await self.record_access(
                tenant_id, by, source_id, "inaccessible", f"could not be opened: {error.message}"
            )
        except PermissionDeniedError as error:
            return await self.record_access(
                tenant_id, by, source_id, "inaccessible", f"access refused: {error.message}"
            )
        if found.governance.access_state == "inaccessible":
            return await self.record_access(tenant_id, by, source_id, "accessible", "opened")
        return found

    async def impact(
        self, tenant_id: UUID, source_id: UUID, viewer: Viewer | None = None
    ) -> OrgImpact:
        """What of the organization's own a change to this source would touch: rules,
        open orders, order types, checks and workflows naming its codes or citing it."""
        found = await self.existing(tenant_id, source_id, viewer)
        if self._impact is None:
            raise ServiceUnavailableError("impact is not set up here")
        codes = found.scope.get("hcpcs", ())
        return await self._impact.assess_one(tenant_id, codes, (str(found.id), found.title))

    async def _note(self, source: OrgSource, action: str, by: UUID, note: str = "") -> None:
        await self._store.add_history(
            HistoryLine(
                id=self._new_id(),
                tenant_id=source.tenant_id,
                source_id=source.id,
                at=self._now(),
                by=by,
                action=action,
                version=source.version,
                note=" ".join(note.split())[:1000],
            )
        )

    async def add(self, tenant_id: UUID, by: UUID, draft: SourceDraft) -> OrgSource:
        cleaned = clean_draft(draft)
        now = self._now()
        source = OrgSource(
            id=self._new_id(),
            tenant_id=tenant_id,
            title=cleaned.title,
            kind=cleaned.kind,  # type: ignore[arg-type]
            review_status="draft",
            version=1,
            created_at=now,
            created_by=by,
            updated_at=now,
            updated_by=by,
            owner_user_id=cleaned.owner_user_id,
            owner_name=cleaned.owner_name,
            scope=cleaned.scope,  # type: ignore[arg-type]
            effective_from=cleaned.effective_from,
            effective_to=cleaned.effective_to,
            next_review_on=cleaned.next_review_on,
            document_id=cleaned.document_id,
            text=cleaned.text,
            note=cleaned.note,
            governance=cleaned.governance,
        )
        await self._store.add_source(source)
        await self._note(source, "registered", by)
        return source

    async def change(
        self, tenant_id: UUID, by: UUID, source_id: UUID, draft: SourceDraft
    ) -> OrgSource:
        found = await self.existing(tenant_id, source_id)
        updated = changed(found, clean_draft(draft), by=by, at=self._now())
        await self._store.save_source(updated)
        if found.review_status == "approved":
            await self._store.replace_passages(tenant_id, found.id, [])
        await self._note(updated, "changed", by)
        return updated

    async def read_document(self, tenant_id: UUID, by: UUID, source_id: UUID) -> OrgSource:
        """The linked document's text becomes the source's text (a new version to review
        when the source was approved)."""
        found = await self.existing(tenant_id, source_id)
        if found.document_id is None:
            raise ValidationError("link the source to a document first")
        if self._documents is None:
            raise ServiceUnavailableError("documents are not set up here")
        text = (await self._documents.text(tenant_id, found.document_id, by)).strip()
        if not text:
            raise ValidationError(
                "the document has no text layer (a scan); paste the text or upload a PDF with text"
            )
        draft = SourceDraft(
            title=found.title,
            kind=found.kind,
            owner_user_id=found.owner_user_id,
            owner_name=found.owner_name,
            scope=found.scope,
            effective_from=found.effective_from,
            effective_to=found.effective_to,
            next_review_on=found.next_review_on,
            document_id=found.document_id,
            text=text,
            note=found.note,
            governance=found.governance,
        )
        updated = changed(found, clean_draft(draft), by=by, at=self._now())
        await self._store.save_source(updated)
        if found.review_status == "approved":
            await self._store.replace_passages(tenant_id, found.id, [])
        await self._note(updated, "text read from document", by)
        return updated

    async def submit(self, tenant_id: UUID, by: UUID, source_id: UUID, note: str = "") -> OrgSource:
        updated = submit(await self.existing(tenant_id, source_id), by=by, at=self._now())
        await self._store.save_source(updated)
        await self._note(updated, "sent for review", by, note)
        return updated

    async def approve(
        self, tenant_id: UUID, by: UUID, source_id: UUID, note: str = ""
    ) -> OrgSource:
        updated = approve(await self.existing(tenant_id, source_id), by=by, at=self._now())
        await self._store.save_source(updated)
        await self._store.replace_passages(tenant_id, updated.id, await self._passages(updated))
        await self._note(updated, "approved", by, note)
        return updated

    async def send_back(
        self, tenant_id: UUID, by: UUID, source_id: UUID, note: str = ""
    ) -> OrgSource:
        if not note.strip():
            raise ValidationError("say what needs changing")
        updated = send_back(await self.existing(tenant_id, source_id), by=by, at=self._now())
        await self._store.save_source(updated)
        await self._note(updated, "sent back", by, note)
        return updated

    async def retire(self, tenant_id: UUID, by: UUID, source_id: UUID, note: str = "") -> OrgSource:
        updated = retire(await self.existing(tenant_id, source_id), by=by, at=self._now())
        await self._store.save_source(updated)
        await self._store.replace_passages(tenant_id, updated.id, [])
        await self._note(updated, "retired", by, note)
        return updated

    async def _passages(self, source: OrgSource) -> list[Passage]:
        hcpcs = source.scope.get("hcpcs", ())
        citation = (
            f"{source.title}, version {source.version} (your organization's"
            f" {SOURCE_KINDS.get(source.kind, 'source').lower()})"
        )
        pending = [
            Passage(
                key=f"{source.id}:{source.version}:{ordinal}",
                scope="organization",
                origin_id=source.id,
                item_key=str(source.id),
                ordinal=ordinal,
                title=source.title,
                text=piece,
                citation=citation[:500],
                hcpcs=hcpcs,
                payer=source.payer,
                jurisdiction=source.jurisdiction,
                effective_from=source.effective_from,
                effective_to=source.effective_to,
                plan=source.plan,
            )
            for ordinal, piece in enumerate(chunk(source.text))
        ]
        vectors = await embed_all(self._embedder, [f"{p.title}\n{p.text}" for p in pending])
        return [replace(p, embedding=v) for p, v in zip(pending, vectors, strict=True)]


@dataclass(frozen=True, slots=True)
class Update:
    change: Change
    read: bool


class LibraryUpdates:
    """The library's published changes, which every organization is told of, and which
    ones it marked read."""

    def __init__(self, library: LibraryStore, org: OrgStore) -> None:
        self._library = library
        self._org = org

    async def page(
        self, tenant_id: UUID, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[Update], int, int]:
        changes, total = await self._library.changes(
            published_only=True, limit=max(1, min(limit, MAX_PAGE)), offset=max(0, offset)
        )
        read = await self._org.reads(tenant_id)
        rows = [Update(c, c.id in read) for c in changes]
        return rows, total, sum(1 for r in rows if not r.read)

    async def mark_read(self, tenant_id: UUID, change_id: UUID, by: UUID) -> None:
        await self._org.mark_read(tenant_id, change_id, by)
