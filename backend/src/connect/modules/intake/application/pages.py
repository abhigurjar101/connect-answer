"""Page tools on a fax: pictures of its pages, and fixing it before it is worked.

A person may turn a page, delete one, split a fax in two, add another fax's pages, redact
an area, and undo. Every edit writes a new file and keeps the old ones (see
`domain/pages.py`). An edit is allowed only while no order from the fax has gone past
reading; the fax is then sorted and read again from the new file, so nothing read from the
old pages is kept.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import datetime
from uuid import UUID

from connect.integrations.ports import (
    PAGE_FILE_TYPES,
    DocumentReadError,
    EditedDocument,
    NotConnected,
    PageBox,
    PageEditor,
    PageImages,
)
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.engine import Engine
from connect.modules.intake.application.ports import Outside, Store
from connect.modules.intake.domain.case import Activity, Case, Fax, PageClass
from connect.modules.intake.domain.pages import (
    STARTED,
    FaxEdit,
    FaxVersion,
    blocking,
    history,
    in_force,
    page_list,
    undo_step,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

THUMBNAIL_WIDTH = 160
PAGE_WIDTH = 1000
MAX_WIDTH = 1600
MAX_PAGES_SHOWN = 100
MAX_BOXES = 20
NOT_A_PICTURE = "Page tools work on PDF, TIFF, PNG and JPEG faxes only."
READ_AGAIN = "The fax pages were changed, so the fax is being sorted and read again."


def _width(width: int) -> int:
    return max(32, min(MAX_WIDTH, width))


class PageTools:
    def __init__(
        self,
        store: Store,
        engine: Engine,
        outside: Outside,
        *,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._engine = engine
        self._outside = outside
        self._now = now

    # ---- looking ------------------------------------------------------------------

    async def versions(self, tenant_id: UUID, fax_id: UUID) -> tuple[Fax, tuple[FaxVersion, ...]]:
        fax = await self._fax(tenant_id, fax_id)
        return fax, history(fax, await self._store.fax_versions(tenant_id, fax_id))

    async def pictures(self, tenant_id: UUID, fax_id: UUID, *, width: int) -> list[bytes]:
        """Every page of the fax as it is now, small, for choosing a page."""
        fax = await self._fax(tenant_id, fax_id)
        data = await self._file(fax.file_key)
        images = self._images()
        kind = self._kind(fax.content_type)

        def draw() -> list[bytes]:
            count = min(images.count(data, kind), MAX_PAGES_SHOWN)
            return [
                images.render(data, kind, page, width=_width(width)) for page in range(1, count + 1)
            ]

        return await self._run(draw)

    async def file(self, tenant_id: UUID, fax_id: UUID) -> tuple[Fax, bytes]:
        """The fax's file as it is now (the version in force), to download."""
        fax = await self._fax(tenant_id, fax_id)
        return fax, await self._file(fax.file_key)

    async def picture(self, tenant_id: UUID, fax_id: UUID, page: int, *, width: int) -> bytes:
        """One page of the fax as it is now."""
        fax = await self._fax(tenant_id, fax_id)
        return await self._draw(fax.file_key, fax.content_type, page, width)

    async def version_picture(
        self, tenant_id: UUID, actor: Actor, fax_id: UUID, number: int, page: int, *, width: int
    ) -> bytes:
        """One page of an earlier version, such as the original before a redaction. Only an
        owner or admin may open one; a version from before a redaction also needs
        `documents.originals.see`, which documents checks and audits."""
        self._administrator(actor, "only an owner or admin can open an earlier version")
        _fax, versions = await self.versions(tenant_id, fax_id)
        if not any(item.number == number for item in versions):
            raise NotFoundError("there is no such version of this fax")
        version = await self._store.open_fax_version(tenant_id, fax_id, number, by=actor.user_id)
        return await self._draw(version.file_key, version.content_type, page, width)

    # ---- editing ------------------------------------------------------------------

    async def rotate(
        self, tenant_id: UUID, actor: Actor, fax_id: UUID, *, page: int, degrees: int
    ) -> Fax:
        turn = degrees % 360
        if turn not in (90, 180, 270):
            raise ValidationError("a page turns by 90, 180 or 270 degrees")
        fax = await self._fax(tenant_id, fax_id)
        way = {90: "to the right", 180: "upside down", 270: "to the left"}[turn]
        editor = self._editor()
        return await self._edit(
            fax,
            actor,
            "rotate",
            f"Page {page} turned {way}.",
            lambda data, kind: editor.rotate(data, kind, page=page, degrees=turn),
            page=page,
        )

    async def delete_page(self, tenant_id: UUID, actor: Actor, fax_id: UUID, *, page: int) -> Fax:
        fax = await self._fax(tenant_id, fax_id)
        editor = self._editor()
        return await self._edit(
            fax,
            actor,
            "delete",
            f"Page {page} deleted.",
            lambda data, kind: editor.remove(data, kind, pages=[page]),
            page=page,
            leaves_one=True,
        )

    async def redact(
        self,
        tenant_id: UUID,
        actor: Actor,
        fax_id: UUID,
        *,
        page: int,
        boxes: Sequence[tuple[float, float, float, float]],
    ) -> Fax:
        """Paint areas of a page black. The page is kept as a picture, so the words under
        the areas are gone from the working copy. The original keeps them."""
        fax = await self._fax(tenant_id, fax_id)
        areas = _areas(boxes)
        editor = self._editor()
        count = len(areas)
        return await self._edit(
            fax,
            actor,
            "redact",
            f"{count} area{'s' if count != 1 else ''} on page {page} redacted.",
            lambda data, kind: editor.redact(data, kind, page=page, boxes=areas),
            page=page,
        )

    async def crop(
        self,
        tenant_id: UUID,
        actor: Actor,
        fax_id: UUID,
        *,
        page: int,
        box: tuple[float, float, float, float],
    ) -> Fax:
        """Keep only an area of a page, such as the card on a scanned sheet. A new version
        is kept; the earlier file stays and Undo brings it back, as with the other page
        tools."""
        fax = await self._fax(tenant_id, fax_id)
        left, top, right, bottom = box
        if not all(0.0 <= value <= 1.0 for value in box):
            raise ValidationError("the area must be inside the page")
        if abs(right - left) < 0.02 or abs(bottom - top) < 0.02:
            raise ValidationError("choose a larger area to keep")
        area = PageBox(min(left, right), min(top, bottom), max(left, right), max(top, bottom))
        editor = self._editor()
        return await self._edit(
            fax,
            actor,
            "crop",
            f"Page {page} cropped.",
            lambda data, kind: editor.crop(data, kind, page=page, box=area),
            page=page,
        )

    async def split(
        self, tenant_id: UUID, actor: Actor, fax_id: UUID, *, pages: Sequence[int]
    ) -> tuple[Fax, Fax]:
        """Move these pages to a new fax. Both faxes are sorted and read again."""
        fax = await self._fax(tenant_id, fax_id)
        chosen = sorted(set(pages))
        if not chosen:
            raise ValidationError("choose the pages for the new fax")
        cases = await self._may_edit(fax)
        editor = self._editor()
        data = await self._file(fax.file_key)
        kind = self._kind(fax.content_type)
        count = await self._count(data, kind)
        for page in chosen:
            self._page(page, count)
        if len(chosen) >= count:
            raise ValidationError("leave at least one page on this fax")
        taken = await self._run(lambda: editor.keep(data, kind, pages=chosen))
        left = await self._run(lambda: editor.remove(data, kind, pages=chosen))
        now = self._now()
        new_fax_id = new_id()
        new = Fax(
            id=new_fax_id,
            tenant_id=fax.tenant_id,
            source=fax.source,
            sender=fax.sender,
            file_key=f"intake/{fax.tenant_id}/faxes/{new_fax_id}/document",
            content_type=taken.content_type,
            received_at=fax.received_at,
            page_count=taken.page_count,
            priority=fax.priority,
            tag=fax.tag,
            assigned_to=fax.assigned_to,
            split_from=fax.id,
        )
        await self._put(new.file_key, taken)
        await self._store.add_fax(new)
        which = page_list(chosen)
        await self._store.add_fax_version(
            FaxVersion(
                tenant_id=new.tenant_id,
                fax_id=new.id,
                number=1,
                action="split_off",
                file_key=new.file_key,
                content_type=new.content_type,
                page_count=new.page_count,
                made_at=now,
                made_by=actor.user_id,
                other_fax_id=fax.id,
                detail=f"Made from {which} of another fax.",
            )
        )
        fax = await self._new_version(
            fax, actor, "split", f"{which[:1].upper()}{which[1:]} moved to a new fax.", left, new.id
        )
        await self._say(fax, f"A person split {which} off a fax into a new fax.")
        await self._read_again(fax, cases)
        await self._read_again(new, [])
        return fax, new

    async def merge(self, tenant_id: UUID, actor: Actor, fax_id: UUID, *, other_id: UUID) -> Fax:
        """Add every page of another fax after this one's. The other fax is kept, marked as
        merged, and its open orders are closed."""
        if other_id == fax_id:
            raise ValidationError("choose another fax to add")
        fax = await self._fax(tenant_id, fax_id)
        other = await self._fax(tenant_id, other_id)
        if other.state == "merged":
            raise ConflictError("that fax was already added to another fax")
        cases = await self._may_edit(fax)
        other_cases = await self._may_edit(other)
        editor = self._editor()
        data = await self._file(fax.file_key)
        extra = await self._file(other.file_key)
        kind, other_kind = self._kind(fax.content_type), self._kind(other.content_type)
        joined = await self._run(
            lambda: editor.append(data, kind, other=extra, other_type=other_kind)
        )
        added = joined.page_count - await self._count(data, kind)
        fax = await self._new_version(
            fax,
            actor,
            "merge",
            f"{added} page{'s' if added != 1 else ''} of another fax added at the end.",
            joined,
            other.id,
        )
        await self._close(other_cases, "The fax was added to another fax.")
        await self._store.save_fax(replace(other, state="merged", merged_into=fax.id))
        await self._say(fax, "A person added the pages of another fax to a fax.")
        await self._read_again(fax, cases)
        return fax

    async def undo(self, tenant_id: UUID, actor: Actor, fax_id: UUID) -> Fax:
        """Go back to the version before the last change. Taking back a redaction shows the
        words again, so only an owner or admin may do that."""
        fax, versions = await self.versions(tenant_id, fax_id)
        step = undo_step(versions)
        if step is None:
            raise ConflictError("there is nothing to undo on this fax")
        edit, target = step
        if edit.action == "redact":
            self._administrator(actor, "only an owner or admin can take back a redaction")
        cases = await self._may_edit(fax)
        partner = (
            await self._store.get_fax(tenant_id, edit.other_fax_id) if edit.other_fax_id else None
        )
        if partner is not None and edit.action == "split" and partner.state != "merged":
            # The pages that were split off come back, so the new fax is folded in again.
            partner_cases = await self._may_edit(partner)
            await self._close(partner_cases, "The split was undone.")
            await self._store.save_fax(replace(partner, state="merged", merged_into=fax.id))
        number = versions[-1].number + 1
        await self._store.add_fax_version(
            FaxVersion(
                tenant_id=fax.tenant_id,
                fax_id=fax.id,
                number=number,
                action="undo",
                file_key=target.file_key,
                content_type=target.content_type,
                page_count=target.page_count,
                made_at=self._now(),
                made_by=actor.user_id,
                previous=edit.number,
                restores=target.number,
                other_fax_id=edit.other_fax_id,
                detail=f"Back to version {target.number}.",
            )
        )
        fax = replace(
            fax,
            file_key=target.file_key,
            content_type=target.content_type,
            page_count=target.page_count,
            version=number,
        )
        await self._say(fax, "A person undid the last change to a fax's pages.")
        await self._read_again(fax, cases)
        if (
            partner is not None
            and edit.action == "merge"
            and partner.state == "merged"
            and partner.merged_into == fax.id
        ):
            # The added fax stands on its own again.
            await self._read_again(replace(partner, state="received", merged_into=None), [])
        return (await self._store.get_fax(tenant_id, fax_id)) or fax

    # ---- helpers ------------------------------------------------------------------

    async def _edit(
        self,
        fax: Fax,
        actor: Actor,
        action: FaxEdit,
        detail: str,
        make: Callable[[bytes, str], EditedDocument],
        *,
        page: int,
        leaves_one: bool = False,
    ) -> Fax:
        cases = await self._may_edit(fax)
        data = await self._file(fax.file_key)
        kind = self._kind(fax.content_type)
        count = await self._count(data, kind)
        self._page(page, count)
        if leaves_one and count <= 1:
            raise ValidationError("a fax needs at least one page. Reject the fax instead")
        # The file as it stands came from the newest version. Orders read before it were
        # read from older pages: their page kinds and numbers no longer hold.
        since = history(fax, await self._store.fax_versions(fax.tenant_id, fax.id))[-1].made_at
        edited = await self._run(lambda: make(data, kind))
        fax = await self._new_version(fax, actor, action, detail, edited)
        await self._say(fax, f"A person changed a fax: {detail[:1].lower()}{detail[1:]}")
        # Turning, redacting or cropping a page keeps every page where it was, so the pages a person
        # classified keep their kind. Other edits move pages, and the sorter starts afresh.
        # Only the orders read from the pages as they stand count, never one closed by an
        # earlier change: after a page was deleted, its numbers are out of date.
        keep = (
            [
                item
                for case in cases
                if case.created_at >= since and case.detail != READ_AGAIN
                for item in case.classified
            ]
            if action in ("rotate", "redact", "crop")
            else []
        )
        await self._read_again(fax, cases, classified=keep)
        return (await self._store.get_fax(fax.tenant_id, fax.id)) or fax

    async def _new_version(
        self,
        fax: Fax,
        actor: Actor,
        action: FaxEdit,
        detail: str,
        edited: EditedDocument,
        other: UUID | None = None,
    ) -> Fax:
        """Write the new file beside the old ones and point the fax at it."""
        stored = await self._store.fax_versions(fax.tenant_id, fax.id)
        versions = history(fax, stored)
        if not stored:
            # Record the original before the first change, so it is always listed.
            await self._store.add_fax_version(versions[0])
        number = versions[-1].number + 1
        key = f"intake/{fax.tenant_id}/faxes/{fax.id}/v{number}"
        await self._put(key, edited)
        await self._store.add_fax_version(
            FaxVersion(
                tenant_id=fax.tenant_id,
                fax_id=fax.id,
                number=number,
                action=action,
                file_key=key,
                content_type=edited.content_type,
                page_count=edited.page_count,
                made_at=self._now(),
                made_by=actor.user_id,
                previous=in_force(versions).number,
                other_fax_id=other,
                detail=detail,
            )
        )
        return replace(
            fax,
            file_key=key,
            content_type=edited.content_type,
            page_count=edited.page_count,
            version=number,
        )

    async def _may_edit(self, fax: Fax) -> list[Case]:
        """The orders from this fax, when its pages may still change."""
        if fax.state == "merged":
            raise ConflictError("this fax was added to another fax. Change that fax instead")
        # Every order from this fax, however many cases the client has (B3).
        cases = await self._store.cases_of_faxes(fax.tenant_id, [fax.id])
        if blocking(cases):
            raise ConflictError(STARTED)
        return cases

    async def _close(self, cases: Sequence[Case], why: str) -> None:
        for case in cases:
            if case.state == "closed":
                continue
            for item in await self._store.items(case.tenant_id, case_id=case.id):
                await self._store.save_item(replace(item, state="withdrawn"))
            await self._store.save_case(
                replace(
                    case,
                    state="closed",
                    reason=None,
                    detail=why,
                    wait_until=None,
                    waiting_for="",
                    updated_at=self._now(),
                )
            )

    async def _read_again(
        self, fax: Fax, cases: Sequence[Case], *, classified: Sequence[PageClass] = ()
    ) -> None:
        """Close what was read from the old pages, then sort and read the new file. A fax
        that was rejected or could not be read waits until a person takes it back in."""
        await self._close(cases, READ_AGAIN)
        if fax.state not in ("received", "sorted"):
            await self._store.save_fax(fax)
            return
        await self._store.save_fax(replace(fax, state="received", problem=""))
        for case in await self._engine.sort(fax.tenant_id, fax.id, classified=classified):
            await self._engine.advance(fax.tenant_id, case.id)

    async def _say(self, fax: Fax, text: str) -> None:
        await self._store.add_activity(
            Activity(new_id(), fax.tenant_id, None, self._now(), "document_sorter", "info", text)
        )

    async def _fax(self, tenant_id: UUID, fax_id: UUID) -> Fax:
        if await self._store.agent(tenant_id) is None:
            raise NotFoundError("the Intake employee is not hired")
        fax = await self._store.get_fax(tenant_id, fax_id)
        if fax is None:
            raise NotFoundError("fax not found")
        return fax

    async def _file(self, key: str) -> bytes:
        try:
            return await self._outside.files.get(key=key)
        except NotConnected as error:
            raise ServiceUnavailableError(str(error)) from error

    async def _put(self, key: str, edited: EditedDocument) -> None:
        try:
            await self._outside.files.put(
                key=key, data=edited.data, content_type=edited.content_type
            )
        except NotConnected as error:
            raise ServiceUnavailableError(str(error)) from error

    async def _draw(self, key: str, content_type: str, page: int, width: int) -> bytes:
        data = await self._file(key)
        images = self._images()
        kind = self._kind(content_type)
        return await self._run(lambda: images.render(data, kind, page, width=_width(width)))

    @staticmethod
    async def _run[T](work: Callable[[], T]) -> T:
        try:
            return await asyncio.to_thread(work)
        except DocumentReadError as error:
            raise ValidationError(str(error)) from error

    def _images(self) -> PageImages:
        if self._outside.pages is None:
            raise ServiceUnavailableError("Page pictures are not connected yet")
        return self._outside.pages

    def _editor(self) -> PageEditor:
        if self._outside.editor is None:
            raise ServiceUnavailableError("Page tools are not connected yet")
        return self._outside.editor

    @staticmethod
    def _kind(content_type: str) -> str:
        kind = content_type.split(";")[0].strip().lower()
        if kind not in PAGE_FILE_TYPES:
            raise ValidationError(NOT_A_PICTURE)
        return kind

    async def _count(self, data: bytes, kind: str) -> int:
        images = self._images()
        return await self._run(lambda: images.count(data, kind))

    @staticmethod
    def _page(page: int, count: int) -> None:
        if not 1 <= page <= count:
            raise ValidationError(f"this fax has no page {page}")

    @staticmethod
    def _administrator(actor: Actor, message: str) -> None:
        if not actor.administrator:
            raise PermissionDeniedError(message)


def _areas(boxes: Sequence[tuple[float, float, float, float]]) -> tuple[PageBox, ...]:
    if not boxes:
        raise ValidationError("draw the area to redact")
    if len(boxes) > MAX_BOXES:
        raise ValidationError(f"redact at most {MAX_BOXES} areas at a time")
    areas: list[PageBox] = []
    for left, top, right, bottom in boxes:
        if not all(0.0 <= value <= 1.0 for value in (left, top, right, bottom)):
            raise ValidationError("an area must be inside the page")
        if right - left < 0.002 or bottom - top < 0.002:
            raise ValidationError("an area to redact must have a width and a height")
        areas.append(PageBox(left, top, right, bottom))
    return tuple(areas)
