"""CMN tools on an order's paperwork, and draft prescriptions.

- One paper on several orders: a paper of one order is linked to another order of the same
  contact (for the whole order or one item), and the linked order's paperwork counts it.
  Unlinking keeps the row. Recertifying or revising moves the links to the new paper
  (`CmnPaperLinks.relink`, called by `PaperworkService`).
- Question sets: the built-in sets and the client's own; a paper's answers are sealed with
  its other content in the order's medical part; the printed CMN is a document of the order.
- Rx drafts: prepared per contact (and order), printed for the prescriber, opened in the
  e-prescribing vendor's screen through the `EPrescribing` port, then marked prescribed or
  cancelled by a person.

The paperwork content (answers, diagnoses) and an Rx draft's body are medical: the routes
ask `orders.medical.*`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from uuid import UUID, uuid4

from connect.modules.orders.application.paperwork import PaperworkService
from connect.modules.orders.application.ports import Contacts, OrderStore, PaperworkStore
from connect.modules.orders.application.type_ports import (
    CmnStore,
    PaperPrinter,
    People,
    Prescribing,
    PrescribingScreen,
    PrintedQuestion,
    TypeFiles,
)
from connect.modules.orders.domain.cmn import (
    BUILT_IN,
    SET_KEY,
    PaperLink,
    QuestionSet,
    RxBody,
    RxDraft,
    RxStatus,
    check_open,
    clean_prescriber,
    clean_question_set,
    clean_rx_body,
    clean_set_answers,
)
from connect.modules.orders.domain.orders import Order, clean_text
from connect.modules.orders.domain.paperwork import Paper
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.time import utcnow

ORDER_OWNER = "order"
CONTACT_OWNER = "contact"
CMN_KIND = "CMN"
RX_KIND = "OFRM"


@dataclass(frozen=True, slots=True)
class LinkedPaper:
    """A paper of another order that this order uses."""

    link: PaperLink
    paper: Paper
    from_number: str


@dataclass(frozen=True, slots=True)
class PaperAnswers:
    question_set: QuestionSet | None
    answers: Mapping[str, str]
    diagnoses: tuple[str, ...]


class CmnPaperLinks:
    """The papers linked into an order, as that order's paperwork sees them (the item is the
    linked order's own), and moving links to a paper that replaces another."""

    def __init__(self, store: CmnStore, papers: PaperworkStore) -> None:
        self._store = store
        self._papers = papers

    async def linked(self, order: Order) -> list[Paper]:
        found: list[Paper] = []
        for link in await self._store.links_of_order(order.tenant_id, order.id):
            paper = await self._papers.get(order.tenant_id, link.paper_id)
            if paper is not None and paper.tenant_id == order.tenant_id:
                found.append(replace(paper, item_id=link.item_id))
        return found

    async def relink(self, tenant_id: UUID, old_paper: UUID, new_paper: UUID) -> int:
        return await self._store.relink(tenant_id, old_paper, new_paper, utcnow())


class CmnService:
    def __init__(
        self,
        store: CmnStore,
        papers: PaperworkStore,
        orders: OrderStore,
        paperwork: PaperworkService,
        *,
        contacts: Contacts | None = None,
        people: People | None = None,
        printer: PaperPrinter | None = None,
        files: TypeFiles | None = None,
        prescribing: Prescribing | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._papers = papers
        self._orders = orders
        self._paperwork = paperwork
        self._contacts = contacts
        self._people = people
        self._printer = printer
        self._files = files
        self._prescribing = prescribing
        self._now = now
        self._new_id = new_id

    async def _order(self, tenant_id: UUID, order_id: UUID) -> Order:
        found = await self._orders.get(tenant_id, order_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that order is not in your records")
        return found

    # ---- links ---------------------------------------------------------------------------------

    async def links_of_paper(
        self, tenant_id: UUID, order_id: UUID, paper_id: UUID
    ) -> list[tuple[PaperLink, str]]:
        """Every link of the paper, live and ended, with the linked order's number."""
        paper = await self._paperwork.existing(tenant_id, order_id, paper_id)
        links = await self._store.links_of_paper(tenant_id, paper.id)
        orders = {
            o.id: o.number
            for o in await self._orders.get_many(tenant_id, [x.order_id for x in links])
        }
        return [(link, orders.get(link.order_id, "")) for link in links]

    async def linked_into(self, tenant_id: UUID, order_id: UUID) -> list[LinkedPaper]:
        order = await self._order(tenant_id, order_id)
        found: list[LinkedPaper] = []
        for link in await self._store.links_of_order(tenant_id, order.id):
            paper = await self._papers.get(tenant_id, link.paper_id)
            if paper is None or paper.tenant_id != tenant_id:
                continue
            source = await self._orders.get(tenant_id, paper.order_id)
            found.append(LinkedPaper(link, paper, source.number if source else ""))
        return found

    async def conjoin(
        self,
        tenant_id: UUID,
        by: UUID,
        order_id: UUID,
        paper_id: UUID,
        target_order_id: UUID,
        item_id: UUID | None = None,
    ) -> PaperLink:
        """Use this order's paper on another order of the same contact."""
        order = await self._order(tenant_id, order_id)
        paper = await self._paperwork.existing(tenant_id, order.id, paper_id)
        if paper.replaced:
            raise ConflictError("this paper was replaced: link the paper that replaced it")
        if target_order_id == order.id:
            raise ValidationError("choose another order")
        target = await self._order(tenant_id, target_order_id)
        if target.contact_id != order.contact_id:
            raise ValidationError("a paper is shared only between orders of the same contact")
        if target.closed:
            raise ConflictError("a completed or cancelled order is changed only after reopening")
        if item_id is not None and not any(item.id == item_id for item in target.items):
            raise NotFoundError("that item is not on the other order")
        live = [x for x in await self._store.links_of_paper(tenant_id, paper.id) if x.live]
        if any(x.order_id == target.id for x in live):
            raise ConflictError("the paper is already linked to that order")
        link = PaperLink(
            id=self._new_id(),
            tenant_id=tenant_id,
            paper_id=paper.id,
            order_id=target.id,
            item_id=item_id,
            linked_at=self._now(),
            linked_by=by,
        )
        await self._store.add_link(link)
        return link

    async def unlink(
        self, tenant_id: UUID, by: UUID, order_id: UUID, paper_id: UUID, link_id: UUID
    ) -> None:
        """The other order no longer uses the paper. The link is kept as history."""
        paper = await self._paperwork.existing(tenant_id, order_id, paper_id)
        live = [x for x in await self._store.links_of_paper(tenant_id, paper.id) if x.live]
        if not any(x.id == link_id for x in live):
            raise NotFoundError("that link is not on this paper")
        await self._store.end_link(tenant_id, link_id, by=by, at=self._now())

    # ---- question sets -------------------------------------------------------------------------

    async def question_sets(self, tenant_id: UUID) -> list[QuestionSet]:
        own = sorted(await self._store.question_sets(tenant_id), key=lambda s: s.title.casefold())
        return [*BUILT_IN, *own]

    async def question_set(self, tenant_id: UUID, key: str) -> QuestionSet:
        found = next((s for s in await self.question_sets(tenant_id) if s.key == key), None)
        if found is None:
            raise NotFoundError("that question set is not in your records")
        return found

    async def save_question_set(self, tenant_id: UUID, by: UUID, found: QuestionSet) -> QuestionSet:
        cleaned = clean_question_set(replace(found, updated_at=self._now(), updated_by=by))
        await self._store.save_question_set(tenant_id, cleaned)
        return cleaned

    async def remove_question_set(self, tenant_id: UUID, key: str) -> None:
        """Answers already given keep their set's key; the set is no longer offered."""
        if not await self._store.remove_question_set(tenant_id, key):
            raise NotFoundError("that question set is not one of yours")

    async def answers(self, tenant_id: UUID, order_id: UUID, paper_id: UUID) -> PaperAnswers:
        content = await self._paperwork.medical(tenant_id, order_id, paper_id)
        key = content.answers.get(SET_KEY, "")
        chosen = (
            next((s for s in await self.question_sets(tenant_id) if s.key == key), None)
            if key
            else None
        )
        answers = {k: v for k, v in content.answers.items() if k != SET_KEY}
        return PaperAnswers(chosen, answers, content.diagnoses)

    async def put_answers(
        self,
        tenant_id: UUID,
        by: UUID,
        order_id: UUID,
        paper_id: UUID,
        set_key: str,
        values: Mapping[str, str],
    ) -> PaperAnswers:
        """Answer a question set on the paper. Its diagnoses stay as they are."""
        chosen = await self.question_set(tenant_id, set_key)
        content = await self._paperwork.medical(tenant_id, order_id, paper_id)
        await self._paperwork.put_medical(
            tenant_id,
            by,
            order_id,
            paper_id,
            diagnoses=content.diagnoses,
            answers=clean_set_answers(chosen, values),
        )
        return await self.answers(tenant_id, order_id, paper_id)

    def _need_print(self) -> tuple[PaperPrinter, People, TypeFiles]:
        if self._printer is None or self._people is None or self._files is None:
            raise ServiceUnavailableError("printing is not configured")
        return self._printer, self._people, self._files

    async def print_paper(self, tenant_id: UUID, by: UUID, order_id: UUID, paper_id: UUID) -> UUID:
        """The paper with its question set's answers, its diagnoses and items, and a block
        for the prescriber's signature, kept as a document of the order (kind CMN)."""
        printer, people, files = self._need_print()
        order = await self._order(tenant_id, order_id)
        paper = await self._paperwork.existing(tenant_id, order.id, paper_id)
        found = await self.answers(tenant_id, order.id, paper.id)
        header = replace(
            await people.header(tenant_id, order.contact_id, order.branch_id),
            order_number=order.number,
            printed_on=self._now().date(),
        )
        items = ", ".join(
            f"{i.code} x {i.quantity}"
            for i in order.items
            if paper.item_id is None or i.id == paper.item_id
        )
        facts = [
            ("Paper", paper.kind),
            ("Purpose", paper.purpose.replace("_", " ").capitalize()),
            ("Items", items),
            ("Diagnoses", ", ".join(found.diagnoses or order.medical.diagnoses)),
            ("Prescriber", order.prescriber_name),
            ("Prescriber NPI", order.prescriber_npi),
            (
                "Length of need",
                f"{paper.length_of_need_months} months" if paper.length_of_need_months else "",
            ),
        ]
        questions = found.question_set.questions if found.question_set else ()
        printed = [
            PrintedQuestion(q.section, q.text, found.answers.get(q.key, "")) for q in questions
        ]
        title = found.question_set.title if found.question_set else f"{paper.kind} for the order"
        data = printer.questions(header, title, facts, printed)
        return await files.keep(
            tenant_id,
            owner_type=ORDER_OWNER,
            owner_id=order.id,
            kind=CMN_KIND,
            title=f"{title}, order {order.number}",
            data=data,
            by=by,
        )

    # ---- Rx drafts -----------------------------------------------------------------------------

    async def drafts(
        self, tenant_id: UUID, *, contact_id: UUID | None = None, order_id: UUID | None = None
    ) -> list[RxDraft]:
        if contact_id is None and order_id is None:
            raise ValidationError("name the contact or the order")
        if order_id is not None:
            await self._order(tenant_id, order_id)
        return await self._store.drafts(tenant_id, contact_id=contact_id, order_id=order_id)

    async def draft(self, tenant_id: UUID, draft_id: UUID) -> RxDraft:
        found = await self._store.draft(tenant_id, draft_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that prescription draft is not in your records")
        return found

    async def add_draft(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        contact_id: UUID,
        order_id: UUID | None,
        body: RxBody,
        prescriber_id: UUID | None = None,
        prescriber_name: str = "",
        prescriber_npi: str = "",
    ) -> RxDraft:
        if order_id is not None:
            order = await self._order(tenant_id, order_id)
            if order.contact_id != contact_id:
                raise ValidationError("the order is not that contact's")
            name, npi = clean_prescriber(
                prescriber_name or order.prescriber_name, prescriber_npi or order.prescriber_npi
            )
        else:
            if (
                self._contacts is not None
                and await self._contacts.state(tenant_id, contact_id) is None
            ):
                raise ValidationError("that contact is not in your records")
            name, npi = clean_prescriber(prescriber_name, prescriber_npi)
        now = self._now()
        draft = RxDraft(
            id=self._new_id(),
            tenant_id=tenant_id,
            contact_id=contact_id,
            order_id=order_id,
            status="draft",
            body=clean_rx_body(body),
            created_at=now,
            updated_at=now,
            prescriber_id=prescriber_id,
            prescriber_name=name,
            prescriber_npi=npi,
            created_by=by,
            updated_by=by,
        )
        await self._store.save_draft(draft)
        return draft

    async def change_draft(
        self,
        tenant_id: UUID,
        by: UUID,
        draft_id: UUID,
        *,
        body: RxBody,
        prescriber_id: UUID | None,
        prescriber_name: str,
        prescriber_npi: str,
    ) -> RxDraft:
        found = await self.draft(tenant_id, draft_id)
        check_open(found)
        name, npi = clean_prescriber(prescriber_name, prescriber_npi)
        changed = replace(
            found,
            body=clean_rx_body(body),
            prescriber_id=prescriber_id,
            prescriber_name=name,
            prescriber_npi=npi,
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_draft(changed)
        return changed

    async def print_draft(self, tenant_id: UUID, by: UUID, draft_id: UUID) -> RxDraft:
        """The draft printed for the prescriber to sign, kept as a document of its order (or
        of its contact)."""
        printer, people, files = self._need_print()
        found = await self.draft(tenant_id, draft_id)
        check_open(found)
        order = await self._order(tenant_id, found.order_id) if found.order_id else None
        header = replace(
            await people.header(tenant_id, found.contact_id, order.branch_id if order else None),
            order_number=order.number if order else "",
            printed_on=self._now().date(),
        )
        body = found.body
        facts = [
            ("Prescriber", found.prescriber_name),
            ("Prescriber NPI", found.prescriber_npi),
            ("Diagnoses", ", ".join(body.diagnoses)),
            ("Settings", body.settings),
            (
                "Length of need",
                f"{body.length_of_need_months} months" if body.length_of_need_months else "",
            ),
            ("Notes", body.notes),
        ]
        lines = [
            PrintedQuestion(
                "Prescribed",
                line.item,
                "; ".join(
                    part
                    for part in (
                        line.directions,
                        f"quantity {line.quantity}" if line.quantity else "",
                        f"{line.refills} refills" if line.refills else "",
                    )
                    if part
                ),
            )
            for line in body.lines
        ]
        data = printer.questions(header, "Prescription for signature", facts, lines)
        document_id = await files.keep(
            tenant_id,
            owner_type=ORDER_OWNER if order else CONTACT_OWNER,
            owner_id=order.id if order else found.contact_id,
            kind=RX_KIND,
            title=f"Prescription draft{f', order {order.number}' if order else ''}",
            data=data,
            by=by,
        )
        changed = replace(found, document_id=document_id, updated_at=self._now(), updated_by=by)
        await self._store.save_draft(changed)
        return changed

    async def open_prescribing(
        self, tenant_id: UUID, by: UUID, draft_id: UUID
    ) -> tuple[RxDraft, PrescribingScreen]:
        """Open the e-prescribing vendor's screen for the draft's contact, with the lines as
        the medicines to see. Prescribing happens on the vendor's screen."""
        if self._prescribing is None or not self._prescribing.configured:
            raise ServiceUnavailableError("e-prescribing is not set up for your organization")
        found = await self.draft(tenant_id, draft_id)
        check_open(found)
        screen = await self._prescribing.screen(
            tenant_id, by, found.contact_id, [line.item for line in found.body.lines]
        )
        changed = replace(found, handed_at=self._now(), updated_at=self._now(), updated_by=by)
        await self._store.save_draft(changed)
        return changed, screen

    async def close_draft(
        self,
        tenant_id: UUID,
        by: UUID,
        draft_id: UUID,
        status: RxStatus,
        *,
        note: str = "",
        external_ref: str = "",
    ) -> RxDraft:
        """Mark the draft prescribed (signed or sent by the prescriber) or cancel it, with a
        note. Cancelling needs a reason."""
        if status not in ("prescribed", "cancelled"):
            raise ValidationError("mark the draft prescribed or cancelled")
        found = await self.draft(tenant_id, draft_id)
        check_open(found)
        said = clean_text(note, 500)
        if status == "cancelled" and not said:
            raise ValidationError("say why the draft is cancelled")
        now = self._now()
        changed = replace(
            found,
            status=status,
            closed_at=now,
            closed_by=by,
            close_note=said,
            external_ref=clean_text(external_ref, 120),
            updated_at=now,
            updated_by=by,
        )
        await self._store.save_draft(changed)
        return changed
