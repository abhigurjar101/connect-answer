"""Reviewing how a fax was split: patients, then documents, then pages.

What a person sees: every open order made from one fax (one per patient), each with its
documents and their pages. What a person may do, while no order from the fax has gone past
reading (the same rule as the page tools): move a page to another document or patient, add
a patient (a new order from the same fax), change a document's type, merge two documents,
split one in two, and approve the split.

The fax file is never changed: only which order and which document a page belongs to. An
order whose pages changed is read again on its own, from its new pages; the others are
left as they are. An order still waiting at "Check how the pages were sorted" is not read
until a person approves the split. Each change is a line in the live activity (no patient
detail) and an entry in the organization's audit log with who made it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from connect.modules.intake.application.engine import DIRECTORY_CHECKED, DIRECTORY_SETTLED, Engine
from connect.modules.intake.application.ports import Store
from connect.modules.intake.domain.case import Activity, Case, Fax, PageClass, Resolution
from connect.modules.intake.domain.decisions import CHOSEN, MARK_PREFIX
from connect.modules.intake.domain.orders import (
    DOCUMENT_KINDS,
    Document,
    DocumentKind,
    PatientPart,
)
from connect.modules.intake.domain.pages import OPEN_STAGES, STARTED
from connect.modules.intake.domain.splits import (
    Change,
    add_patient,
    divide,
    merge,
    move_page,
    other_documents,
    own_documents,
    retype,
)
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

CHECK_SORTING = "check_sorting"
READ_AGAIN = "A person changed this order's pages, so it is being read again."
EMPTIED = "Every page of this order was moved to another patient's order."
ORDER_KINDS = frozenset({"new_order", "other", "authorization_reply"})
"""The kinds of case whose kind follows its documents. An inbox document keeps its kind."""
# Marks that come from reading the pages: a case read again starts without them.
_READ_MARKS = frozenset({"fields_confirmed", DIRECTORY_CHECKED, DIRECTORY_SETTLED})
_READ_PREFIXES = (*MARK_PREFIX.values(), CHOSEN)


@dataclass(frozen=True, slots=True)
class SplitCase:
    case: Case
    documents: tuple[Document, ...]
    """Its documents on this fax."""
    waiting: bool
    """It waits for a person to check the sorting."""


@dataclass(frozen=True, slots=True)
class SplitView:
    fax: Fax
    cases: tuple[SplitCase, ...]
    editable: bool
    why_not: str
    """Why the split cannot change now. Empty when it can."""
    checking: bool
    """An order from the fax waits at "Check how the pages were sorted"."""


def patient_words(case: Case) -> str:
    """The patient as the fax names them, for the screen only (never the activity)."""
    name = " ".join(
        part
        for part in (case.written("patient_first_name"), case.written("patient_last_name"))
        if part
    )
    return name or f"Patient {case.part}"


class SplitDesk:
    def __init__(
        self,
        store: Store,
        engine: Engine,
        *,
        audit: AuditLog | None = None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._engine = engine
        self._audit = audit
        self._now = now

    # ---- looking ------------------------------------------------------------------

    async def view(self, tenant_id: UUID, case_id: UUID) -> SplitView:
        fax, cases = await self._load(tenant_id, case_id)
        items = {
            case.id: {
                item.reason
                for item in await self._store.items(tenant_id, case_id=case.id)
                if item.state == "open"
            }
            for case in cases
        }
        late = [case for case in cases if case.stage not in OPEN_STAGES]
        return SplitView(
            fax=fax,
            cases=tuple(
                SplitCase(
                    case, own_documents(case.documents, fax.id), CHECK_SORTING in items[case.id]
                )
                for case in cases
            ),
            editable=not late,
            why_not=STARTED if late else "",
            checking=any(CHECK_SORTING in found for found in items.values()),
        )

    async def _load(self, tenant_id: UUID, case_id: UUID) -> tuple[Fax, list[Case]]:
        if await self._store.agent(tenant_id) is None:
            raise NotFoundError("the Intake employee is not hired")
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        fax = await self._store.get_fax(tenant_id, case.fax_id)
        if fax is None:
            raise NotFoundError("fax not found")
        cases = [
            found
            for found in await self._store.cases_of_faxes(tenant_id, [fax.id])
            if found.state != "closed" and found.fax_id == fax.id
        ]
        return fax, sorted(cases, key=lambda found: (found.part, found.number))

    # ---- changing -----------------------------------------------------------------

    async def move(
        self,
        tenant_id: UUID,
        by: UUID,
        case_id: UUID,
        *,
        page: int,
        to_case: UUID,
        to_document: int | None,
        kind: str = "",
    ) -> SplitView:
        """Move a page to a document (by its position) of an order from the same fax, or to
        a new document there when `to_document` is None."""
        return await self._change(
            tenant_id,
            by,
            case_id,
            "move",
            lambda layout: move_page(
                layout,
                page,
                to_case=to_case,
                to_document=to_document,
                kind=_kind(kind) if kind else None,
            ),
        )

    async def retype(
        self, tenant_id: UUID, by: UUID, case_id: UUID, *, document: int, kind: str
    ) -> SplitView:
        chosen = _kind(kind)
        return await self._change(
            tenant_id,
            by,
            case_id,
            "retype",
            lambda layout: retype(layout, case_id, document, chosen),
        )

    async def merge(
        self, tenant_id: UUID, by: UUID, case_id: UUID, *, first: int, second: int
    ) -> SplitView:
        return await self._change(
            tenant_id, by, case_id, "merge", lambda layout: merge(layout, case_id, first, second)
        )

    async def divide(
        self, tenant_id: UUID, by: UUID, case_id: UUID, *, document: int, at_page: int
    ) -> SplitView:
        return await self._change(
            tenant_id,
            by,
            case_id,
            "divide",
            lambda layout: divide(layout, case_id, document, at_page),
        )

    async def add_patient(
        self, tenant_id: UUID, by: UUID, case_id: UUID, *, pages: Sequence[int]
    ) -> tuple[SplitView, Case]:
        """Take these pages into a new order for another patient on the same fax. The new
        order shares the fax, read-only, as every order split from a fax does."""
        new_case_id = new_id()
        view = await self._change(
            tenant_id,
            by,
            case_id,
            "add_patient",
            lambda layout: add_patient(layout, pages, new_case_id),
            new_case=new_case_id,
        )
        created = await self._store.get_case(tenant_id, new_case_id)
        if created is None:
            raise NotFoundError("case not found")
        return view, created

    async def approve(self, tenant_id: UUID, by: UUID, case_id: UUID) -> SplitView:
        """The split is right: every order from the fax waiting at "Check how the pages were
        sorted" goes on, through the same answer as on that item."""
        _fax, cases = await self._load(tenant_id, case_id)
        answered = 0
        for case in cases:
            for item in await self._store.items(tenant_id, case_id=case.id):
                if item.state == "open" and item.reason == CHECK_SORTING:
                    await self._engine.resolve(
                        tenant_id, item.id, Resolution("sorting_right"), by=by
                    )
                    answered += 1
        if not answered:
            raise ConflictError("no order from this fax is waiting for its sorting to be checked")
        first = cases[0]
        await self._record(first, by, "approve", "A person approved how a fax was split.")
        return await self.view(tenant_id, case_id)

    async def _change(
        self,
        tenant_id: UUID,
        by: UUID,
        case_id: UUID,
        action: str,
        work: Callable[[Mapping[UUID, tuple[Document, ...]]], Change],
        *,
        new_case: UUID | None = None,
    ) -> SplitView:
        fax, cases = await self._load(tenant_id, case_id)
        if any(case.stage not in OPEN_STAGES for case in cases):
            raise ConflictError(STARTED)
        by_id = {case.id: case for case in cases}
        if case_id not in by_id:
            raise ValidationError("that order is not open")
        layout = {case.id: own_documents(case.documents, fax.id) for case in cases}
        change = work(layout)
        now = self._now()
        affected = sorted(change.affected, key=str)
        for affected_id in affected:
            documents = change.layout.get(affected_id, ())
            if affected_id == new_case:
                await self._open_new(fax, cases, affected_id, documents, now)
                continue
            case = by_id[affected_id]
            moved = _classified(case, cases, documents, by, now, action == "retype")
            await self._apply(case, documents, moved, fax.id, now)
        names = ", ".join(by_id[i].number if i in by_id else "a new order" for i in affected)
        await self._record(
            by_id[case_id],
            by,
            action,
            f"A person changed how a fax was split: "
            f"{change.detail[:1].lower()}{change.detail[1:]} ({names}).",
        )
        return await self.view(tenant_id, case_id)

    async def _apply(
        self,
        case: Case,
        documents: tuple[Document, ...],
        classified: tuple[PageClass, ...],
        fax_id: UUID,
        now: datetime,
    ) -> None:
        """Keep the order's new documents, then read it again on its own, or close it when it
        has no page left."""
        kept = (*documents, *other_documents(case.documents, fax_id))
        if not documents:
            await self._withdraw(case)
            await self._store.save_case(
                replace(
                    case,
                    documents=kept,
                    state="closed",
                    reason=None,
                    detail=EMPTIED,
                    updated_at=now,
                )
            )
            return
        kind = PatientPart(case.part, documents).fax_kind if case.kind in ORDER_KINDS else case.kind
        changed = replace(case, documents=kept, kind=kind, classified=classified, updated_at=now)
        if (case.state == "needs_person" and case.reason == CHECK_SORTING) or kind == "other":
            # Read once a person approves the split. A case with no page of an order left
            # is not read: it stays where it is for a person to name.
            await self._store.save_case(changed)
            return
        await self._withdraw(case)
        await self._store.save_case(
            replace(
                changed,
                stage="read",
                state="running",
                reason=None,
                detail=READ_AGAIN,
                values=(),
                marks=frozenset(
                    m
                    for m in case.marks
                    if m not in _READ_MARKS and not m.startswith(_READ_PREFIXES)
                ),
                steps=tuple(step for step in case.steps if step.stage not in ("read", "sort")),
                entered="",
            ).rated("sort", "confirmed", "A person checked how the pages were split.")
        )
        await self._engine.advance(case.tenant_id, case.id)

    async def _open_new(
        self,
        fax: Fax,
        cases: Sequence[Case],
        case_id: UUID,
        documents: tuple[Document, ...],
        now: datetime,
    ) -> None:
        """A new order for another patient on the fax, made the way sorting makes one."""
        pages = {page for document in documents for page in document.pages}
        part = max((case.part for case in cases), default=0) + 1
        case = Case(
            id=case_id,
            tenant_id=fax.tenant_id,
            fax_id=fax.id,
            number=await self._store.next_number(fax.tenant_id, "IN"),
            part=part,
            kind=PatientPart(part, documents).fax_kind,
            documents=documents,
            stage="read",
            state="running",
            created_at=now,
            updated_at=now,
            classified=tuple(
                item for case in cases for item in case.classified if item.page in pages
            ),
        ).rated("sort", "confirmed", "A person split this patient's pages off the fax.")
        await self._store.add_case(case)
        await self._engine.advance(case.tenant_id, case.id)

    async def _withdraw(self, case: Case) -> None:
        for item in await self._store.items(case.tenant_id, case_id=case.id):
            if item.state == "open":
                await self._store.save_item(
                    replace(item, state="withdrawn", resolved_at=self._now())
                )

    async def _record(self, case: Case, by: UUID, action: str, text: str) -> None:
        await self._store.add_activity(
            Activity(
                new_id(), case.tenant_id, case.id, self._now(), "document_sorter", "info", text
            )
        )
        if self._audit is not None:
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=by,
                    action=f"intake.split.{action}",
                    target_type="intake_fax",
                    target_id=str(case.fax_id),
                    detail={"case": str(case.id)},
                )
            )


def _kind(value: str) -> DocumentKind:
    kinds: dict[str, DocumentKind] = {str(kind): kind for kind in DOCUMENT_KINDS}
    found = kinds.get(value)
    if found is None:
        raise ValidationError("choose a document type from the list")
    return found


def _classified(
    case: Case,
    cases: Sequence[Case],
    documents: Sequence[Document],
    by: UUID,
    now: datetime,
    retyped: bool,
) -> tuple[PageClass, ...]:
    """The pages a person classified that are now on this order. Pages moved in bring
    their classification; after a retype, every page of a retyped document is the person's
    word."""
    pages: dict[int, DocumentKind] = {
        page: document.kind for document in documents for page in document.pages
    }
    known = {item.page: item for other in cases for item in other.classified}
    kept: list[PageClass] = []
    for page, kind in sorted(pages.items()):
        item = known.get(page)
        if retyped and (item is None or item.kind != kind):
            was = next((d.kind for d in case.documents if page in d.pages), None)
            if was != kind:
                kept.append(PageClass(page, kind, by, now))
                continue
        if item is not None:
            kept.append(item if item.kind == kind else PageClass(page, kind, by, now))
    return tuple(kept)
