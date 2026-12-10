"""The document use cases: keeping a module's file as a document (Intake's faxes), uploading
one, reading and downloading it, changing its kind and title, deactivating and
reactivating it, its versions and its links to more records.

Who may do it is decided before the call, by the route's permission or by the calling
module. Every call names the organization, and a document that is not that
organization's is answered as not found. Nothing is ever deleted: a document is
deactivated; a version, once kept, is never changed.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID, uuid4

from connect.modules.documents.application.ports import (
    DeactivationGuard,
    DocumentStore,
    FileStore,
    ListSource,
    Mailer,
    MailFile,
    ManageStore,
    OrderDocumentNotice,
    OriginalsAccess,
    RecipientCheck,
    TextLayer,
)
from connect.modules.documents.domain.documents import (
    ORIGINALS_REFUSED,
    Document,
    Link,
    Version,
    check_new_version,
    check_upload,
    clean_kind,
    clean_note,
    clean_owner_type,
    clean_title,
    download_name,
    downloadable,
    history,
    is_restricted,
    pick_version,
    sha256_of,
    superseded_by,
)
from connect.modules.documents.domain.manage import (
    BUNDLE_MAX_BYTES,
    ORDER_RECORD,
    Bundle,
    DocumentQuery,
    HistoryEntry,
    SearchHit,
    UploadSettings,
    bundle_expiry,
    check_bundle_ids,
    check_file_count,
    clean_address,
    clean_bundle_name,
    clean_move_note,
    clean_query,
    clean_settings,
    clean_subject,
    kind_refusal,
    openable_bundle,
    page_words,
    zip_files,
)
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.time import utcnow

MAX_PAGE = 200


@dataclass(frozen=True, slots=True)
class Download:
    document: Document
    version: Version
    data: bytes


@dataclass(frozen=True, slots=True)
class NewFile:
    """One file of an upload."""

    kind: str
    title: str
    content_type: str
    data: bytes
    page_count: int = 0


class DocumentService:
    def __init__(
        self,
        store: DocumentStore,
        files: FileStore,
        lists: ListSource,
        *,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
        originals: OriginalsAccess | None = None,
        audit: AuditLog | None = None,
        manage: ManageStore | None = None,
        guards: Sequence[DeactivationGuard] = (),
        notices: OrderDocumentNotice | None = None,
        text: TextLayer | None = None,
        mailer: Mailer | None = None,
        recipients: RecipientCheck | None = None,
    ) -> None:
        """Without `originals` and `audit`, a version from before a redaction is never
        opened. Without `manage`, the platform's limits apply, nothing is indexed and
        searching, moving, emailing and zips are "not set up"."""
        self._store = store
        self._files = files
        self._lists = lists
        self._now = now
        self._new_id = new_id
        self._originals = originals
        self._audit = audit
        self._manage = manage
        self._guards = tuple(guards)
        self._notices = notices
        self._text = text
        self._mailer = mailer
        # The recipient check before patient data leaves (off until switched on). None: not
        # asked, as before.
        self._recipients = recipients

    # ---- what another module (Intake) uses ---------------------------------------------

    async def record(self, document: Document) -> None:
        """Keep a document a module made, whose bytes it stored already."""
        await self._store.add(replace(document, owner_type=clean_owner_type(document.owner_type)))

    async def get(self, tenant_id: UUID, document_id: UUID) -> Document | None:
        return await self._store.get(tenant_id, document_id)

    async def get_many(self, tenant_id: UUID, document_ids: Sequence[UUID]) -> list[Document]:
        return await self._store.get_many(tenant_id, list(dict.fromkeys(document_ids)))

    async def point_at(
        self,
        tenant_id: UUID,
        document_id: UUID,
        *,
        storage_key: str,
        content_type: str,
        page_count: int,
        version: int,
    ) -> None:
        """The document now uses another of its files, after a page edit or an undo. The
        older files and their versions stay kept."""
        found = await self.existing(tenant_id, document_id)
        changed = replace(
            found,
            storage_key=storage_key,
            content_type=content_type,
            page_count=page_count,
            version=version,
        )
        if changed != found:
            await self._store.save(replace(changed, updated_at=self._now()))

    async def versions(self, tenant_id: UUID, document_id: UUID) -> list[Version]:
        """Every recorded version, oldest first. Empty for a document whose pages were
        never changed."""
        return await self._store.versions(tenant_id, document_id)

    async def add_version(self, version: Version) -> None:
        """A version is only ever added. A redaction marks every earlier version of the
        document as restricted: they still show what it painted over."""
        document = await self.existing(version.tenant_id, version.document_id)
        kept = await self._store.versions(document.tenant_id, document.id)
        check_new_version(version, kept)
        await self._store.add_version(replace(version, restricted=False))
        if version.action == "redact":
            await self._store.restrict(
                document.tenant_id,
                document.id,
                [item.number for item in superseded_by(version, kept)],
            )

    async def open_version(
        self, tenant_id: UUID, document_id: UUID, number: int, *, by: UUID | None, via: str
    ) -> Version:
        """One version of a document, to show its pages. A version from before a
        redaction needs `documents.originals.see`, and its opening is audited."""
        found = await self.existing(tenant_id, document_id)
        chosen = pick_version(
            found, history(found, await self._store.versions(tenant_id, found.id)), number
        )
        await self._check_original(found, chosen, by=by, via=via)
        return chosen

    async def _check_original(
        self, document: Document, version: Version, *, by: UUID | None, via: str
    ) -> None:
        if not is_restricted(document, version):
            return
        if (
            by is None
            or self._originals is None
            or self._audit is None
            or not await self._originals.allowed(document.tenant_id, by)
        ):
            raise PermissionDeniedError(ORIGINALS_REFUSED)
        await self._audit.record(
            AuditRecord(
                actor_kind="user",
                actor_id=by,
                action="documents.original_opened",
                target_type="document",
                target_id=str(document.id),
                detail={"version": version.number, "via": via},
            )
        )

    # ---- what a person does -------------------------------------------------------------

    async def existing(self, tenant_id: UUID, document_id: UUID) -> Document:
        found = await self._store.get(tenant_id, document_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that document is not in your records")
        return found

    async def of_owner(
        self,
        tenant_id: UUID,
        owner_type: str,
        owner_id: UUID,
        *,
        include_inactive: bool = False,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Document], int]:
        return await self._store.of_owner(
            tenant_id,
            clean_owner_type(owner_type),
            owner_id,
            include_inactive=include_inactive,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def upload(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        owner_type: str,
        owner_id: UUID,
        kind: str,
        title: str,
        data: bytes,
        content_type: str,
        page_count: int = 0,
        legacy_id: str | None = None,
    ) -> Document:
        """A person adds a file to a record. The bytes go to the file store; the record
        keeps their key, size and SHA-256."""
        check_upload(data, content_type)
        kind = clean_kind(kind, await self._lists.current(tenant_id))
        document_id = self._new_id()
        key = f"documents/{tenant_id}/{document_id}/v1"
        await self._files.put(key=key, data=data, content_type=content_type)
        now = self._now()
        document = Document(
            id=document_id,
            tenant_id=tenant_id,
            kind=kind,
            title=clean_title(title),
            owner_type=clean_owner_type(owner_type),
            owner_id=owner_id,
            content_type=content_type,
            storage_key=key,
            received_at=now,
            updated_at=now,
            size_bytes=len(data),
            page_count=max(page_count, 0),
            sha256=sha256_of(data),
            created_by=by,
            source="legacy" if legacy_id else "person",
            legacy_id=legacy_id or None,
        )
        await self._store.add(document)
        await self._index_text(document, data)
        await self._tell_order(document, document.owner_type, document.owner_id, by=by)
        return document

    async def upload_files(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        owner_type: str,
        owner_id: UUID,
        files: Sequence[NewFile],
    ) -> list[Document]:
        """A person adds one or more files to a record, within the organization's upload
        settings. Every file is checked before any is kept, so a refused file keeps none."""
        settings = await self.upload_settings(tenant_id)
        check_file_count(len(files), settings)
        lists = await self._lists.current(tenant_id)
        for item in files:
            check_upload(
                item.data,
                item.content_type,
                max_bytes=settings.max_bytes,
                content_types=settings.content_types,
            )
            clean_kind(item.kind, lists)
        return [
            await self.upload(
                tenant_id,
                by,
                owner_type=owner_type,
                owner_id=owner_id,
                kind=item.kind,
                title=item.title,
                data=item.data,
                content_type=item.content_type,
                page_count=item.page_count,
            )
            for item in files
        ]

    async def upload_settings(self, tenant_id: UUID) -> UploadSettings:
        """The organization's upload settings, or the platform's limits when it has none."""
        found = await self._manage.settings(tenant_id) if self._manage is not None else None
        return found or UploadSettings(tenant_id=tenant_id)

    async def save_upload_settings(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        max_mb: int,
        content_types: Sequence[str],
        max_files: int,
        notify_order_documents: bool,
        bundle_hours: int,
    ) -> UploadSettings:
        manage = self._managed()
        settings = clean_settings(
            tenant_id,
            max_mb=max_mb,
            content_types=content_types,
            max_files=max_files,
            notify_order_documents=notify_order_documents,
            bundle_hours=bundle_hours,
            at=self._now(),
            by=by,
        )
        await manage.save_settings(settings)
        return settings

    def _managed(self) -> ManageStore:
        if self._manage is None:
            raise ServiceUnavailableError("managing documents is not set up")
        return self._manage

    async def _index_text(self, document: Document, data: bytes) -> None:
        """A file's own text layer goes into the search index. A scanned page has none."""
        if self._manage is None or self._text is None:
            return
        text = self._text
        try:
            pages = await asyncio.to_thread(text.pages, data, document.content_type)
        except Exception:  # A file whose text cannot be read is still kept.
            return
        await self.index_words(document.tenant_id, document.id, document.version, pages)

    async def index_words(
        self, tenant_id: UUID, document_id: UUID, version: int, pages: Sequence[str]
    ) -> None:
        """The words on a document's pages, as read (Intake's document reader for a fax,
        or the file's own text layer), kept as its search index. A later version replaces
        it."""
        if self._manage is None:
            return
        found = await self.existing(tenant_id, document_id)
        if version != found.version:
            return
        await self._manage.index_words(tenant_id, found.id, version, page_words(pages))

    async def _tell_order(
        self, document: Document, owner_type: str, owner_id: UUID, *, by: UUID | None
    ) -> None:
        if self._notices is None or owner_type != ORDER_RECORD:
            return
        settings = await self.upload_settings(document.tenant_id)
        if settings.notify_order_documents:
            await self._notices.document_added(document.tenant_id, owner_id, document, by=by)

    async def deactivate(self, tenant_id: UUID, by: UUID, document_id: UUID) -> Document:
        """A person deactivates a document, unless a rule keeps it active: a completed
        delivery ticket, the proof of a delivered order, or a document of an order with a
        registered device (each asked of its own module)."""
        found = await self.existing(tenant_id, document_id)
        if not found.active:
            return found
        reason = kind_refusal(found)
        if not reason:
            links = await self._store.links(tenant_id, found.id)
            for guard in self._guards:
                reason = await guard.refuses(found, links)
                if reason:
                    break
        if reason:
            raise ConflictError(f"this document cannot be deactivated: {reason}")
        return await self.set_active(tenant_id, found.id, False)

    async def move(
        self,
        tenant_id: UUID,
        by: UUID,
        document_id: UUID,
        *,
        owner_type: str,
        owner_id: UUID,
        note: str,
    ) -> Document:
        """The document now belongs to another record, such as the right patient or order.
        Why, from where and to where are kept in its history. A link to the new record
        becomes the ownership, and the old owner is not linked."""
        manage = self._managed()
        found = await self.existing(tenant_id, document_id)
        kind = clean_owner_type(owner_type)
        if (found.owner_type, found.owner_id) == (kind, owner_id):
            raise ConflictError("the document already belongs to that record")
        text = clean_move_note(note)
        for link in await self._store.links(tenant_id, found.id):
            if (link.owner_type, link.owner_id) == (kind, owner_id):
                await self._store.remove_link(tenant_id, link.id)
        now = self._now()
        moved = replace(found, owner_type=kind, owner_id=owner_id, updated_at=now)
        await self._store.save(moved)
        await manage.add_history(
            HistoryEntry(
                id=self._new_id(),
                tenant_id=tenant_id,
                document_id=found.id,
                action="moved",
                at=now,
                by=by,
                note=text,
                from_owner_type=found.owner_type,
                from_owner_id=found.owner_id,
                to_owner_type=kind,
                to_owner_id=owner_id,
            )
        )
        await self._tell_order(moved, kind, owner_id, by=by)
        return moved

    async def document_history(self, tenant_id: UUID, document_id: UUID) -> list[HistoryEntry]:
        found = await self.existing(tenant_id, document_id)
        if self._manage is None:
            return []
        return await self._manage.history(tenant_id, found.id)

    async def email(
        self,
        tenant_id: UUID,
        by: UUID,
        document_id: UUID,
        *,
        to: str,
        subject: str,
        message: str,
        extension: str = "",
    ) -> HistoryEntry:
        """Email the version in force as an attachment. Who sent it, to whom and when are
        kept in its history; the message itself is not."""
        manage = self._managed()
        if self._mailer is None:
            raise ServiceUnavailableError("email is not set up for documents")
        address = clean_address(to)
        found = await self.download(tenant_id, document_id, by=by)
        if self._recipients is not None:
            why = await self._recipients.waits(
                tenant_id, channel="email", address=address, document=found.document
            )
            if why:
                # Not sent: a "Needs you" item asks a person to confirm the recipient.
                return HistoryEntry(
                    id=self._new_id(),
                    tenant_id=tenant_id,
                    document_id=found.document.id,
                    action="held",
                    at=self._now(),
                    by=by,
                    note=why[:500],
                    sent_to=address,
                )
        await self._mailer.send(
            to=address,
            subject=clean_subject(subject, found.document),
            body=message.strip()[:5000] or "Please find the document attached.",
            attachment=MailFile(
                name=download_name(found.document, extension),
                content_type=found.version.content_type,
                data=found.data,
            ),
        )
        entry = HistoryEntry(
            id=self._new_id(),
            tenant_id=tenant_id,
            document_id=found.document.id,
            action="emailed",
            at=self._now(),
            by=by,
            sent_to=address,
        )
        await manage.add_history(entry)
        return entry

    async def bundle(
        self,
        tenant_id: UUID,
        by: UUID,
        document_ids: Sequence[UUID],
        *,
        extension: Callable[[str], str] = lambda _type: "",
        name: str = "",
    ) -> Bundle:
        """Many documents as one zip, kept until it lapses (the organization's setting).
        Only active documents of this organization go in; a version from before a
        redaction never does."""
        manage = self._managed()
        wanted = check_bundle_ids(document_ids)
        zip_name = clean_bundle_name(name)
        files: list[tuple[str, bytes]] = []
        total = 0
        for document_id in wanted:
            found = await self.download(tenant_id, document_id, by=by)
            total += len(found.data)
            if total > BUNDLE_MAX_BYTES:
                raise ValidationError(
                    f"the documents come to more than {BUNDLE_MAX_BYTES // (1024 * 1024)} MB:"
                    " download fewer at a time"
                )
            name = download_name(found.document, extension(found.version.content_type))
            files.append((name, found.data))
        data = await asyncio.to_thread(zip_files, files)
        settings = await self.upload_settings(tenant_id)
        now = self._now()
        bundle_id = self._new_id()
        key = f"documents/{tenant_id}/bundles/{bundle_id}.zip"
        await self._files.put(key=key, data=data, content_type="application/zip")
        bundle = Bundle(
            id=bundle_id,
            tenant_id=tenant_id,
            created_by=by,
            storage_key=key,
            file_count=len(files),
            size_bytes=len(data),
            created_at=now,
            expires_at=bundle_expiry(now, settings),
            name=zip_name,
        )
        await manage.add_bundle(bundle)
        return bundle

    async def bundles(self, tenant_id: UUID, by: UUID, *, limit: int = 50) -> list[Bundle]:
        """The zips this person asked for, newest first, lapsed ones too (their files are
        no longer downloaded)."""
        return await self._managed().bundles(tenant_id, by, limit=limit)

    async def bundle_file(self, tenant_id: UUID, by: UUID, bundle_id: UUID) -> bytes:
        """The zip, for the person who asked for it, until it lapses."""
        manage = self._managed()
        found = openable_bundle(
            await manage.get_bundle(tenant_id, bundle_id), tenant_id, by, self._now()
        )
        return await self._files.get(key=found.storage_key)

    async def bundle_download(
        self, tenant_id: UUID, by: UUID, bundle_id: UUID
    ) -> tuple[bytes, str]:
        """The zip and the name the person gave it, as `bundle_file`."""
        manage = self._managed()
        found = openable_bundle(
            await manage.get_bundle(tenant_id, bundle_id), tenant_id, by, self._now()
        )
        return await self._files.get(key=found.storage_key), found.name

    async def search(
        self, tenant_id: UUID, query: DocumentQuery, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[SearchHit], int]:
        """Every document of the organization that fits, newest first: by title, the
        words on its pages, kind, record, source and the day received."""
        manage = self._managed()
        cleaned = clean_query(query)
        if cleaned.owner_type:
            cleaned = replace(cleaned, owner_type=clean_owner_type(cleaned.owner_type))
        return await manage.search(
            tenant_id,
            cleaned,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def change(
        self,
        tenant_id: UUID,
        document_id: UUID,
        *,
        kind: str,
        title: str,
        note: str | None = None,
    ) -> Document:
        """The kind and title; the note too when given (None keeps it)."""
        found = await self.existing(tenant_id, document_id)
        changed = replace(
            found,
            kind=clean_kind(kind, await self._lists.current(tenant_id)),
            title=clean_title(title),
            note=found.note if note is None else clean_note(note),
            updated_at=self._now(),
        )
        await self._store.save(changed)
        return changed

    async def set_active(self, tenant_id: UUID, document_id: UUID, active: bool) -> Document:
        found = await self.existing(tenant_id, document_id)
        changed = replace(found, active=active, updated_at=self._now())
        await self._store.save(changed)
        return changed

    async def history(self, tenant_id: UUID, document_id: UUID) -> tuple[Version, ...]:
        found = await self.existing(tenant_id, document_id)
        return history(found, await self._store.versions(tenant_id, found.id))

    async def download(
        self,
        tenant_id: UUID,
        document_id: UUID,
        *,
        version: int | None = None,
        by: UUID | None = None,
    ) -> Download:
        """The bytes of the version in force, or of one version. Only a document of this
        organization that is still active is downloaded. A version from before a
        redaction needs `documents.originals.see` (`by` must hold it), and its download is
        audited."""
        found = downloadable(await self._store.get(tenant_id, document_id), tenant_id)
        kept = history(found, await self._store.versions(tenant_id, found.id))
        chosen = pick_version(found, kept, version)
        await self._check_original(found, chosen, by=by, via="download")
        return Download(found, chosen, await self._files.get(key=chosen.storage_key))

    async def links(self, tenant_id: UUID, document_id: UUID) -> list[Link]:
        found = await self.existing(tenant_id, document_id)
        return await self._store.links(tenant_id, found.id)

    async def link(
        self, tenant_id: UUID, by: UUID, document_id: UUID, owner_type: str, owner_id: UUID
    ) -> Link:
        """The document belongs to one more record. Its own owner, or a record it is linked
        to already, is refused."""
        found = await self.existing(tenant_id, document_id)
        kind = clean_owner_type(owner_type)
        if (found.owner_type, found.owner_id) == (kind, owner_id):
            raise ConflictError("the document already belongs to that record")
        for link in await self._store.links(tenant_id, found.id):
            if (link.owner_type, link.owner_id) == (kind, owner_id):
                raise ConflictError("the document is already linked to that record")
        link = Link(
            id=self._new_id(),
            tenant_id=tenant_id,
            document_id=found.id,
            owner_type=kind,
            owner_id=owner_id,
            created_at=self._now(),
            created_by=by,
        )
        await self._store.add_link(link)
        await self._tell_order(found, kind, owner_id, by=by)
        return link

    async def unlink(self, tenant_id: UUID, document_id: UUID, link_id: UUID) -> None:
        """The document no longer belongs to a linked record. Its own owner stays."""
        found = await self.existing(tenant_id, document_id)
        if not any(link.id == link_id for link in await self._store.links(tenant_id, found.id)):
            raise NotFoundError("that link is not on this document")
        await self._store.remove_link(tenant_id, link_id)
