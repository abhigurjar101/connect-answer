"""An order's Documents tab: the files on the order, the required-documents checklist,
documents that may belong here ("Suggested order"), attaching files, and the "What is
waiting" summary at the top of the case.

A file a person attaches goes through the same sorter and readers as a fax, is filed on
this order without matching, and the order checks its documents again. A late document
without a barcode is never filed on a score: it waits as a "Which order" item, and a person
says File here or Not this order. The timeline says who attached a file; the audit log
holds counts only, never a file name or a patient detail.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID

from connect.modules.intake.application.engine import ATTACHED_BY, Engine
from connect.modules.intake.application.ports import Store, Workers
from connect.modules.intake.domain.case import Activity, Case, Fax, NeedsYou
from connect.modules.intake.domain.case_documents import (
    ChecklistLine,
    WaitLine,
    checklist,
    waiting_lines,
)
from connect.modules.intake.domain.orders import DOCUMENT_LABEL, Document
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

WHICH_ORDER = "which_order"


@dataclass(frozen=True, slots=True)
class FileToAttach:
    """A file a person chose, already checked for its type and size."""

    name: str
    content_type: str
    data: bytes


@dataclass(frozen=True, slots=True)
class AttachOutcome:
    """What became of one attached file."""

    name: str
    filed: bool
    pages: int
    documents: tuple[Document, ...]
    detail: str
    fax_id: UUID
    case_id: UUID | None


@dataclass(frozen=True, slots=True)
class OrderFile:
    """One fax or file whose pages are on the order."""

    fax_id: UUID
    own: bool
    """True for the order's own fax; False for one filed on it later."""
    received_at: datetime | None
    source: str
    added_by: str
    """Who attached it, for a file attached on the order. Empty otherwise."""
    documents: tuple[Document, ...]
    """Its documents on this order, with their pages on that fax."""
    pictures: bool
    """True when it has page pictures (a PDF or an image)."""
    state: str


@dataclass(frozen=True, slots=True)
class Suggestion:
    """A late document that may belong to an order, waiting for a person to say so."""

    item_id: UUID
    fax_case_id: UUID
    fax_case_number: str
    received_at: datetime | None
    documents: tuple[Document, ...]
    order_id: UUID
    order_number: str
    order_case_id: UUID | None
    reason: str
    """Why it may belong there, in one sentence (the overlap)."""


@dataclass(frozen=True, slots=True)
class DocumentsView:
    case: Case
    order_number: str
    files: tuple[OrderFile, ...]
    checklist: tuple[ChecklistLine, ...]
    suggestions: tuple[Suggestion, ...]
    """For a fax waiting to be filed: the orders it may be for. For an order: the late
    documents that may be for it."""
    waiting: tuple[WaitLine, ...]
    attach_problem: str
    """Why files cannot be attached on this case now. Empty when they can."""


class CaseDocuments:
    def __init__(
        self,
        store: Store,
        engine: Engine,
        *,
        workers: Workers | None = None,
        audit: AuditLog | None = None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._engine = engine
        self._workers = workers
        self._audit = audit
        self._now = now

    async def _case(self, tenant_id: UUID, case_id: UUID) -> Case:
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        return case

    async def _names(self, tenant_id: UUID) -> dict[UUID, str]:
        if self._workers is None:
            return {}
        return {worker.user_id: worker.name for worker in await self._workers.who(tenant_id)}

    async def attach_problem(self, case: Case) -> str:
        """Why files cannot be attached on this case now, in plain words. Empty when they
        can."""
        if case.state in ("done", "closed"):
            return "This order is finished or closed. A manager can reopen it first."
        if case.order_id is None:
            return (
                "This fax is not an order yet, so files cannot be filed on it. Add them on "
                "Fax processing instead."
            )
        order = await self._store.get_order(case.tenant_id, case.order_id)
        if order is None or order.state != "open":
            number = order.number if order else "this order"
            return f"Order {number} is closed. A manager can reopen it first."
        return ""

    # ---- the view -----------------------------------------------------------------------

    async def view(self, tenant_id: UUID, case_id: UUID) -> DocumentsView:
        case = await self._case(tenant_id, case_id)
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("Intake is not hired")
        order = await self._store.get_order(tenant_id, case.order_id) if case.order_id else None
        later = [d.fax_id for d in case.documents if d.fax_id is not None]
        ids = list(dict.fromkeys([case.fax_id, *later]))
        faxes = {fax.id: fax for fax in await self._store.get_faxes(tenant_id, ids)}
        received: dict[UUID | None, datetime] = {
            fax_id: fax.received_at for fax_id, fax in faxes.items()
        }
        own = faxes.get(case.fax_id)
        if own is not None:
            received[None] = own.received_at
        asked_at = case.step_since if case.stage == "documents" else None
        names = await self._names(tenant_id)
        items = await self._store.items(tenant_id, open_only=True, case_id=case.id)
        upcoming = self._engine.reminders_ahead(case, agent.settings)
        next_reminder = (
            f"{upcoming[0].label} on {upcoming[0].on:%b} {upcoming[0].on.day}" if upcoming else ""
        )
        return DocumentsView(
            case=case,
            order_number=order.number if order else "",
            files=await self._files(case, faxes, names),
            checklist=checklist(case, received, asked_at),
            suggestions=await self._suggestions(case),
            waiting=waiting_lines(
                case,
                items,
                names=names,
                doctor=order.physician_name if order else "",
                next_reminder=next_reminder,
            ),
            attach_problem=await self.attach_problem(case),
        )

    async def _files(
        self, case: Case, faxes: dict[UUID, Fax], names: dict[UUID, str]
    ) -> tuple[OrderFile, ...]:
        later = [fax_id for fax_id in faxes if fax_id != case.fax_id]
        by: dict[UUID, str] = {}
        for filed in await self._store.cases_of_faxes(case.tenant_id, later) if later else []:
            who = next(
                (m.removeprefix(ATTACHED_BY) for m in filed.marks if m.startswith(ATTACHED_BY)), ""
            )
            if who:
                try:
                    by[filed.fax_id] = names.get(UUID(who), "") or "A team member"
                except ValueError:
                    by[filed.fax_id] = "A team member"
        files: list[OrderFile] = []
        for fax_id, fax in faxes.items():
            own = fax_id == case.fax_id
            documents = tuple(
                d
                for d in case.documents
                if (d.fax_id is None and own) or (d.fax_id == fax_id and not own)
            )
            files.append(
                OrderFile(
                    fax_id=fax_id,
                    own=own,
                    received_at=fax.received_at,
                    source=fax.source,
                    added_by=by.get(fax_id, ""),
                    documents=documents,
                    pictures=fax.content_type != "text/plain",
                    state=fax.state,
                )
            )
        files.sort(key=lambda f: (not f.own, f.received_at is None, f.received_at or self._now()))
        return tuple(files)

    async def _suggestions(self, case: Case) -> tuple[Suggestion, ...]:
        tenant_id = case.tenant_id
        found: list[Suggestion] = []
        if case.state == "needs_person":
            # This fax may be for one of the patient's open orders.
            fax = await self._store.get_fax(tenant_id, case.fax_id)
            for item in await self._store.items(tenant_id, open_only=True, case_id=case.id):
                if item.reason != WHICH_ORDER:
                    continue
                for choice in item.choices:
                    order_id = _uuid(choice.key)
                    if order_id is None:
                        continue
                    order = await self._store.get_order(tenant_id, order_id)
                    if order is None:
                        continue
                    target = await self._store.case_for_order(tenant_id, order_id)
                    found.append(
                        Suggestion(
                            item_id=item.id,
                            fax_case_id=case.id,
                            fax_case_number=case.number,
                            received_at=fax.received_at if fax else case.created_at,
                            documents=case.documents,
                            order_id=order_id,
                            order_number=order.number,
                            order_case_id=target.id if target else None,
                            reason=choice.why,
                        )
                    )
        if case.order_id is not None and case.state not in ("done", "closed"):
            # Late documents that may be for this order.
            wanted = str(case.order_id)
            order = await self._store.get_order(tenant_id, case.order_id)
            for item in await self._store.items(tenant_id, open_only=True):
                if item.reason != WHICH_ORDER or item.case_id == case.id:
                    continue
                choice = next((c for c in item.choices if c.key == wanted), None)
                if choice is None:
                    continue
                incoming = await self._store.get_case(tenant_id, item.case_id)
                if incoming is None:
                    continue
                fax = await self._store.get_fax(tenant_id, incoming.fax_id)
                found.append(
                    Suggestion(
                        item_id=item.id,
                        fax_case_id=incoming.id,
                        fax_case_number=incoming.number,
                        received_at=fax.received_at if fax else incoming.created_at,
                        documents=incoming.documents,
                        order_id=case.order_id,
                        order_number=order.number if order else "",
                        order_case_id=case.id,
                        reason=choice.why,
                    )
                )
        return tuple(found)

    # ---- attaching ----------------------------------------------------------------------

    async def attach(
        self, tenant_id: UUID, user_id: UUID, case_id: UUID, files: Sequence[FileToAttach]
    ) -> tuple[AttachOutcome, ...]:
        """Attach files on an order. Each is kept like a fax, sorted and read, and filed on
        this order without matching; the order checks its documents again. The timeline
        says who attached each file; the audit entry holds counts only."""
        if not files:
            raise ValidationError("choose a file to attach")
        target = await self._case(tenant_id, case_id)
        problem = await self.attach_problem(target)
        if problem:
            raise ConflictError(problem)
        assert target.order_id is not None
        names = await self._names(tenant_id)
        who = names.get(user_id) or "A team member"
        outcomes: list[AttachOutcome] = []
        for file in files:
            fax, cases = await self._engine.attach(
                tenant_id,
                target,
                data=file.data,
                content_type=file.content_type,
                name=file.name,
                by=user_id,
            )
            filed = next((c for c in cases if c.filed_on == target.order_id), None)
            documents = cases[0].documents if cases else ()
            pages = fax.page_count or sum(len(d.pages) for d in documents)
            if filed is not None:
                kinds = ", ".join(dict.fromkeys(_label(d) for d in documents)) or "no pages"
                detail = (
                    f"{who} attached a file ({pages} page{'s' if pages != 1 else ''}: {kinds}). "
                    "It was read and filed on this order, and the order checked its documents "
                    "again."
                )
            elif not cases:
                detail = (
                    f"{who} attached a file that could not be read. It is kept on Fax "
                    "processing, where a person can look at it."
                )
            else:
                detail = (
                    f"{who} attached a file, but it could not be filed on this order. It waits "
                    "for a person on Fax processing."
                )
            await self._say(tenant_id, target.id, detail)
            outcomes.append(
                AttachOutcome(
                    name=file.name,
                    filed=filed is not None,
                    pages=pages,
                    documents=documents,
                    detail=detail,
                    fax_id=fax.id,
                    case_id=cases[0].id if cases else None,
                )
            )
            # A later file sees the order as the last one left it.
            target = await self._case(tenant_id, case_id)
        if self._audit is not None:
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=user_id,
                    action="intake.documents.attached",
                    target_type="intake_case",
                    target_id=str(case_id),
                    detail={
                        "files": len(outcomes),
                        "filed": sum(o.filed for o in outcomes),
                        "pages": sum(o.pages for o in outcomes),
                        "unreadable": sum(o.case_id is None for o in outcomes),
                    },
                )
            )
        return tuple(outcomes)

    # ---- "Not this order" -----------------------------------------------------------------

    async def not_this_order(
        self, tenant_id: UUID, user_id: UUID, item_id: UUID, order_id: UUID
    ) -> NeedsYou:
        """A person said a late document is not for this order: the order is taken off the
        item's choices. The item stays open for the person to file it elsewhere, make a new
        order or close it. Nothing is filed."""
        item = await self._store.get_item(tenant_id, item_id)
        if item is None:
            raise NotFoundError("item not found")
        if item.reason != WHICH_ORDER or item.state != "open":
            raise ConflictError("this document is no longer waiting to be filed")
        key = str(order_id)
        if not any(choice.key == key for choice in item.choices):
            raise ValidationError("that order is not suggested for this document")
        left = tuple(choice for choice in item.choices if choice.key != key)
        detail = item.detail
        if not any(_uuid(choice.key) is not None for choice in left):
            detail = (
                "None of the patient's open orders is right for this fax. Create a new order, "
                "or close it."
            )
        # An item's choices are kept as it was raised: the old one is withdrawn and the
        # same question is raised again without that order, keeping when it was first asked.
        await self._store.save_item(
            replace(
                item,
                state="withdrawn",
                resolved_at=self._now(),
                resolved_by=user_id,
                resolution="Not this order",
            )
        )
        item = replace(item, id=new_id(), choices=left, detail=detail)
        await self._store.add_item(item)
        order = await self._store.get_order(tenant_id, order_id)
        number = order.number if order else "the suggested order"
        names = await self._names(tenant_id)
        who = names.get(user_id) or "A team member"
        await self._say(tenant_id, item.case_id, f"{who} said this fax is not for order {number}.")
        target = await self._store.case_for_order(tenant_id, order_id)
        incoming = await self._store.get_case(tenant_id, item.case_id)
        if target is not None and incoming is not None:
            await self._say(
                tenant_id, target.id, f"{who} said fax {incoming.number} is not for this order."
            )
        return item

    async def _say(self, tenant_id: UUID, case_id: UUID, text: str) -> None:
        await self._store.add_activity(
            Activity(
                id=new_id(),
                tenant_id=tenant_id,
                case_id=case_id,
                at=self._now(),
                sub="intake",
                kind="info",
                text=text,
            )
        )


def _label(document: Document) -> str:
    return DOCUMENT_LABEL[document.kind]


def _uuid(text: str) -> UUID | None:
    try:
        return UUID(text)
    except ValueError:
        return None
