"""The paperwork use cases: what an order needs, the rows on file, asking for a paper and
asking again, receiving it, signing it with its dates, rejecting and recertifying it, its
history, its sealed medical content, the papers about to expire, and the client's settings.

Who may do it is decided before the call, by the route's permission or by the calling
module. Every call names the organization, and an order or a paper that is not that
organization's is answered as not found. A paper of a cancelled order is not changed.
Every change writes a history line. Nothing is deleted.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

from connect.modules.orders.application.ports import (
    Coverage,
    ListSource,
    OrderStore,
    PaperDocuments,
    PaperworkQueue,
    PaperworkRules,
    PaperworkStore,
)
from connect.modules.orders.application.type_ports import PaperLinks
from connect.modules.orders.domain.orders import MedicalPart, Order, clean_diagnoses
from connect.modules.orders.domain.paperwork import (
    EXPIRY_WARNING_DAYS,
    Need,
    Paper,
    PaperAction,
    PaperMedical,
    PaperMove,
    PaperSource,
    PaperState,
    PaperworkSettings,
    Purpose,
    RequestedHow,
    check_move,
    check_signed,
    check_windows,
    clean_answers,
    clean_kind,
    clean_kinds,
    clean_reason,
    current,
    required,
    satisfied,
    validity,
)
from connect.modules.reference.domain.lists import allows
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_PAGE = 200
KIND_LIST = "paperwork_kind"


@dataclass(frozen=True, slots=True)
class NeedState:
    """One paper the order needs, with the paper on file for it."""

    need: Need
    paper: Paper | None
    valid: bool
    expiring: bool


class PaperworkService:
    def __init__(
        self,
        store: PaperworkStore,
        orders: OrderStore,
        lists: ListSource,
        *,
        documents: PaperDocuments | None = None,
        coverage: Coverage | None = None,
        rules: PaperworkRules | None = None,
        queue: PaperworkQueue | None = None,
        links: PaperLinks | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._orders = orders
        self._lists = lists
        self._documents = documents
        self._coverage = coverage
        self._rules = rules
        self._queue = queue
        # Papers of other orders linked into an order (one CMN on several orders); None:
        # an order counts only its own.
        self._links = links
        self._now = now
        self._new_id = new_id

    async def _counted(self, order: Order) -> list[Paper]:
        """The order's own papers and those of other orders linked into it."""
        own = await self._store.of_order(order.tenant_id, order.id)
        if self._links is None:
            return own
        return [*own, *await self._links.linked(order)]

    def today(self) -> date:
        return self._now().date()

    # ---- settings -------------------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> PaperworkSettings:
        return await self._store.settings(tenant_id) or PaperworkSettings(tenant_id=tenant_id)

    async def _kinds(self, tenant_id: UUID, values: Sequence[object]) -> tuple[str, ...]:
        kinds = clean_kinds(values)
        lists = await self._lists.current(tenant_id)
        for kind in kinds:
            if not allows(lists, KIND_LIST, kind):
                raise ValidationError(f"choose the paperwork kind {kind} from the list")
        return kinds

    async def save_settings(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        by_type: Mapping[str, Sequence[str]],
        by_item: Mapping[str, Sequence[str]],
        signed_window_days: int,
        reask_limit: int,
        reask_days: int,
    ) -> PaperworkSettings:
        """Which papers an order needs per order type and per item code, and the windows.
        An empty list needs nothing."""
        check_windows(signed_window_days, reask_limit, reask_days)
        lists = await self._lists.current(tenant_id)
        types: dict[str, tuple[str, ...]] = {}
        for order_type, kinds in by_type.items():
            code = order_type.strip()
            if not code or not allows(lists, "order_type", code):
                raise ValidationError("choose the order type from the list")
            types[code] = await self._kinds(tenant_id, kinds)
        items: dict[str, tuple[str, ...]] = {}
        for code, kinds in by_item.items():
            key = "".join(code.split()).upper()
            if not key or len(key) > 20:
                raise ValidationError(f"{code[:24]} is not an item code")
            items[key] = await self._kinds(tenant_id, kinds)
        saved = PaperworkSettings(
            tenant_id=tenant_id,
            by_type={k: v for k, v in types.items() if v},
            by_item={k: v for k, v in items.items() if v},
            signed_window_days=signed_window_days,
            reask_limit=reask_limit,
            reask_days=reask_days,
            updated_at=self._now(),
            updated_by=by,
        )
        await self._store.save_settings(saved)
        return saved

    # ---- what an order needs --------------------------------------------------------------

    async def _order(self, tenant_id: UUID, order_id: UUID) -> Order:
        found = await self._orders.get(tenant_id, order_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that order is not in your records")
        return found

    async def required_for(self, order: Order) -> tuple[Need, ...]:
        """The papers the order needs: its type's and its items' from the settings, each
        part replaced by the primary payer's own paperwork when a current rule set names
        it. A self-pay order has no payer."""
        day = self.today()
        payer = None
        if not order.self_pay and self._coverage is not None and self._rules is not None:
            payer_id = await self._coverage.primary_payer(order.tenant_id, order.contact_id, day)
            if payer_id:
                payer = await self._rules.paperwork(
                    order.tenant_id, payer_id, order.order_type, day
                )
        return required(
            order.order_type,
            [(item.id, item.code) for item in order.items],
            await self.settings(order.tenant_id),
            payer,
        )

    async def required(self, tenant_id: UUID, order_id: UUID) -> list[NeedState]:
        order = await self._order(tenant_id, order_id)
        papers = await self._counted(order)
        day = self.today()
        found: list[NeedState] = []
        for need in await self.required_for(order):
            paper = current(papers, need)
            found.append(
                NeedState(
                    need=need,
                    paper=paper,
                    valid=satisfied(papers, need, day),
                    expiring=paper is not None and paper.expiring_on(day),
                )
            )
        return found

    async def missing(self, order: Order, day: date) -> tuple[str, ...]:
        """For the order checks: each paper the order needs that is not valid on the day."""
        papers = await self._counted(order)
        return tuple(
            need.label
            for need in await self.required_for(order)
            if not satisfied(papers, need, day)
        )

    async def expiring(self, order: Order, day: date) -> tuple[str, ...]:
        """For the order checks: each paper the order needs that expires within 30 days
        with no recertification on file."""
        papers = await self._counted(order)
        found: list[str] = []
        for need in await self.required_for(order):
            paper = current(papers, need)
            if paper is not None and paper.expiring_on(day):
                found.append(f"{need.label} on {paper.valid_until}")
        return tuple(found)

    # ---- the papers on file ---------------------------------------------------------------

    async def of_order(self, tenant_id: UUID, order_id: UUID) -> list[Paper]:
        order = await self._order(tenant_id, order_id)
        return await self._store.of_order(tenant_id, order.id)

    async def existing(self, tenant_id: UUID, order_id: UUID, paper_id: UUID) -> Paper:
        found = await self._store.get(tenant_id, paper_id)
        if found is None or found.tenant_id != tenant_id or found.order_id != order_id:
            raise NotFoundError("that paper is not on this order")
        return found

    async def history(self, tenant_id: UUID, order_id: UUID, paper_id: UUID) -> list[PaperMove]:
        found = await self.existing(tenant_id, order_id, paper_id)
        return await self._store.moves(tenant_id, found.id)

    async def expiring_page(
        self,
        tenant_id: UUID,
        *,
        within: int = EXPIRY_WARNING_DAYS,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Paper], int]:
        """Valid papers whose last day is within `within` days, not replaced, of orders
        that are not cancelled; the soonest first."""
        day = self.today()
        return await self._store.expiring(
            tenant_id,
            day=day,
            until=day + timedelta(days=max(0, min(within, 365))),
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    # ---- changing -------------------------------------------------------------------------

    async def _open(self, tenant_id: UUID, order_id: UUID) -> Order:
        order = await self._order(tenant_id, order_id)
        if order.status == "cancelled":
            raise ConflictError("the paperwork of a cancelled order is not changed")
        return order

    async def _locked(self, tenant_id: UUID, order_id: UUID, paper_id: UUID) -> Paper:
        found = await self._store.lock(tenant_id, paper_id)
        if found is None or found.tenant_id != tenant_id or found.order_id != order_id:
            raise NotFoundError("that paper is not on this order")
        return found

    async def _note(
        self,
        before: Paper | None,
        after: Paper,
        action: PaperAction,
        *,
        by: UUID | None,
        by_module: str,
        note: str = "",
    ) -> None:
        await self._store.add_move(
            PaperMove(
                id=self._new_id(),
                tenant_id=after.tenant_id,
                order_id=after.order_id,
                paper_id=after.id,
                action=action,
                from_state=before.state if before is not None else None,
                to_state=after.state,
                at=self._now(),
                by_user=by,
                by_module=by_module,
                note=note,
            )
        )

    async def _save(
        self,
        before: Paper,
        after: Paper,
        action: PaperAction,
        *,
        by: UUID | None,
        by_module: str,
        note: str = "",
    ) -> Paper:
        saved = replace(after, updated_at=self._now(), updated_by=by or before.updated_by)
        await self._store.save(saved)
        await self._note(before, saved, action, by=by, by_module=by_module, note=note)
        return saved

    async def _new(
        self,
        order: Order,
        kind: str,
        item_id: UUID | None,
        *,
        purpose: Purpose,
        by: UUID | None,
        by_module: str,
        source: PaperSource,
        replaces: Paper | None = None,
    ) -> Paper:
        if item_id is not None and not any(item.id == item_id for item in order.items):
            raise NotFoundError("that item is not on this order")
        papers = await self._store.of_order(order.tenant_id, order.id)
        if replaces is None and any(p.key == (kind, item_id) and not p.replaced for p in papers):
            raise ConflictError(f"a {kind} is already on file for this; recertify it instead")
        now = self._now()
        paper = Paper(
            id=self._new_id(),
            tenant_id=order.tenant_id,
            order_id=order.id,
            kind=kind,
            state="needed",
            created_at=now,
            updated_at=now,
            item_id=item_id,
            purpose=purpose,
            replaces_id=replaces.id if replaces is not None else None,
            created_by=by,
            updated_by=by,
            source=source,
        )
        if replaces is not None:
            # The old one is marked first, so only one paper of a need is ever current.
            old = replace(replaces, replaced_by_id=paper.id)
            await self._save(replaces, old, "replaced", by=by, by_module=by_module)
        await self._store.add(paper)
        if replaces is not None and self._links is not None:
            # Other orders that used the old paper use the new one.
            await self._links.relink(order.tenant_id, replaces.id, paper.id)
        await self._note(
            None,
            paper,
            "recertified" if purpose == "recertification" else "added",
            by=by,
            by_module=by_module,
        )
        return paper

    async def add(
        self,
        tenant_id: UUID,
        by: UUID,
        order_id: UUID,
        kind: str,
        *,
        item_id: UUID | None = None,
        purpose: Purpose = "initial",
    ) -> Paper:
        """A person adds a paper the order needs. One paper of a kind is on file for the
        order or for one item; a new one replaces it only by recertifying."""
        if purpose == "recertification":
            raise ValidationError("recertify the paper on file instead")
        order = await self._open(tenant_id, order_id)
        (code,) = await self._kinds(tenant_id, [kind])
        return await self._new(
            order, code, item_id, purpose=purpose, by=by, by_module="", source="person"
        )

    async def sync(
        self, tenant_id: UUID, order_id: UUID, *, by: UUID | None = None, by_module: str = ""
    ) -> list[Paper]:
        """Add a needed paper for each one the order needs that has none on file."""
        order = await self._open(tenant_id, order_id)
        papers = await self._store.of_order(tenant_id, order.id)
        made: list[Paper] = []
        for need in await self.required_for(order):
            if current(papers, need) is None:
                made.append(
                    await self._new(
                        order,
                        need.kind,
                        need.item_id,
                        purpose="initial",
                        by=by,
                        by_module=by_module,
                        source="orders",
                    )
                )
        return made

    async def request(
        self,
        tenant_id: UUID,
        order_id: UUID,
        paper_id: UUID,
        *,
        how: RequestedHow,
        requested_from: UUID | None = None,
        by: UUID | None = None,
        by_module: str = "",
        reask_limit: int | None = None,
        next_reask_on: date | None = None,
    ) -> Paper:
        """Ask for the paper, or ask again. Asking again counts, up to the client's limit
        (or the calling module's own), and sets the next day to ask."""
        await self._open(tenant_id, order_id)
        found = await self._locked(tenant_id, order_id, paper_id)
        if found.replaced:
            raise ConflictError("this paper was replaced; ask for the one on file")
        check_move(found.state, "requested")
        settings = await self.settings(tenant_id)
        limit = settings.reask_limit if reask_limit is None else reask_limit
        again = found.state == "requested"
        if again and found.reask_count >= limit:
            raise ConflictError(f"this paper was asked for again {found.reask_count} times")
        now = self._now()
        asked = replace(
            found,
            state="requested",
            requested_how=how,
            requested_from=requested_from or found.requested_from,
            requested_at=now,
            reask_count=found.reask_count + 1 if again else 0,
            next_reask_on=next_reask_on or now.date() + timedelta(days=settings.reask_days),
        )
        return await self._save(
            found, asked, "reasked" if again else "requested", by=by, by_module=by_module
        )

    async def receive(
        self,
        tenant_id: UUID,
        order_id: UUID,
        paper_id: UUID,
        document_id: UUID,
        *,
        by: UUID | None = None,
        by_module: str = "",
    ) -> Paper:
        """The paper came back: a document of the organization, asked of `documents`."""
        await self._open(tenant_id, order_id)
        found = await self._locked(tenant_id, order_id, paper_id)
        check_move(found.state, "received")
        if self._documents is None or not await self._documents.exists(tenant_id, document_id):
            raise ValidationError("that document is not in your records")
        got = replace(
            found,
            state="received",
            document_id=document_id,
            received_at=self._now(),
            next_reask_on=None,
        )
        return await self._save(found, got, "received", by=by, by_module=by_module)

    async def sign(
        self,
        tenant_id: UUID,
        order_id: UUID,
        paper_id: UUID,
        *,
        signed_on: date,
        valid_from: date | None = None,
        valid_until: date | None = None,
        length_of_need: int | None = None,
        by: UUID | None = None,
        by_module: str = "",
    ) -> Paper:
        """The received paper is signed: its signed date (not in the future, not before the
        order date less the client's window) and its validity. One already past its last
        day is kept as expired."""
        order = await self._open(tenant_id, order_id)
        found = await self._locked(tenant_id, order_id, paper_id)
        if found.state != "received":
            raise ConflictError("only a received paper is signed")
        settings = await self.settings(tenant_id)
        today = self.today()
        order_day = (
            date.fromisoformat(order.order_date) if order.order_date else order.created_at.date()
        )
        signed = check_signed(signed_on, today, order_day, settings.signed_window_days)
        start, end, months = validity(
            found.kind,
            signed,
            valid_from=valid_from,
            valid_until=valid_until,
            length_of_need=length_of_need,
        )
        state: PaperState = "expired" if end is not None and end < today else "valid"
        done = replace(
            found,
            state=state,
            signed_on=signed,
            valid_from=start,
            valid_until=end,
            length_of_need_months=months,
        )
        return await self._save(found, done, "signed", by=by, by_module=by_module)

    async def reject(
        self,
        tenant_id: UUID,
        order_id: UUID,
        paper_id: UUID,
        reason: str,
        *,
        by: UUID | None = None,
        by_module: str = "",
    ) -> Paper:
        """The received or signed paper will not do: it is needed again, with the reason
        kept. The document stays in `documents` and in the history."""
        await self._open(tenant_id, order_id)
        found = await self._locked(tenant_id, order_id, paper_id)
        if found.state not in ("received", "valid"):
            raise ConflictError("only a received or signed paper is rejected")
        cleaned = clean_reason(reason)
        back = replace(
            found,
            state="needed",
            rejected_reason=cleaned,
            document_id=None,
            received_at=None,
            signed_on=None,
            valid_from=None,
            valid_until=None,
            length_of_need_months=None,
            reask_count=0,
            next_reask_on=None,
            warned_on=None,
        )
        note = f"{cleaned} (document {found.document_id})" if found.document_id else cleaned
        return await self._save(found, back, "rejected", by=by, by_module=by_module, note=note)

    async def recertify(
        self, tenant_id: UUID, order_id: UUID, paper_id: UUID, *, by: UUID | None = None
    ) -> Paper:
        """A new paper of the same kind for the same need, which replaces the signed or
        expired one; the old one stays as history and counts while it is still valid."""
        order = await self._open(tenant_id, order_id)
        found = await self._locked(tenant_id, order_id, paper_id)
        if found.replaced:
            raise ConflictError("this paper was already replaced")
        if found.state not in ("valid", "expired"):
            raise ConflictError("only a signed or expired paper is recertified")
        return await self._new(
            order,
            found.kind,
            found.item_id,
            purpose="recertification",
            by=by,
            by_module="",
            source="person",
            replaces=found,
        )

    # ---- what a module (Intake) records ---------------------------------------------------

    async def _for_kind(
        self, order: Order, kind: str, *, by_module: str, source: PaperSource
    ) -> Paper:
        """The paper of this kind on file for the whole order, else a new needed one."""
        code = clean_kind(kind)
        papers = await self._store.of_order(order.tenant_id, order.id)
        found = next((p for p in papers if p.key == (code, None) and not p.replaced), None)
        if found is not None:
            return found
        return await self._new(
            order, code, None, purpose="initial", by=None, by_module=by_module, source=source
        )

    async def record_asked(
        self,
        tenant_id: UUID,
        order_id: UUID,
        kind: str,
        *,
        how: RequestedHow,
        by_module: str,
        reask_limit: int,
        next_reask_on: date | None = None,
        source: PaperSource = "intake",
    ) -> Paper:
        """A module asked for a paper of the whole order, or asked again. A paper already
        received or signed is left as it is."""
        order = await self._open(tenant_id, order_id)
        paper = await self._for_kind(order, kind, by_module=by_module, source=source)
        if paper.state not in ("needed", "requested"):
            return paper
        return await self.request(
            tenant_id,
            order_id,
            paper.id,
            how=how,
            by_module=by_module,
            reask_limit=reask_limit,
            next_reask_on=next_reask_on,
        )

    async def record_received(
        self,
        tenant_id: UUID,
        order_id: UUID,
        kind: str,
        *,
        document_id: UUID,
        signed_on: date | None,
        by_module: str,
        source: PaperSource = "intake",
    ) -> Paper:
        """A module found the paper among its documents, and its signed date when it read
        one. A paper already received or signed is left as it is."""
        order = await self._open(tenant_id, order_id)
        paper = await self._for_kind(order, kind, by_module=by_module, source=source)
        if paper.state in ("needed", "requested"):
            paper = await self.receive(
                tenant_id, order_id, paper.id, document_id, by_module=by_module
            )
        if paper.state == "received" and signed_on is not None:
            paper = await self.sign(
                tenant_id, order_id, paper.id, signed_on=signed_on, by_module=by_module
            )
        return paper

    # ---- the sealed medical content -------------------------------------------------------

    async def medical(self, tenant_id: UUID, order_id: UUID, paper_id: UUID) -> PaperMedical:
        found = await self.existing(tenant_id, order_id, paper_id)
        order = await self._order(tenant_id, order_id)
        return order.medical.paper(found.id)

    async def put_medical(
        self,
        tenant_id: UUID,
        by: UUID,
        order_id: UUID,
        paper_id: UUID,
        *,
        diagnoses: Sequence[str],
        answers: Mapping[str, str],
    ) -> PaperMedical:
        """Replace what the paper says: its diagnoses and the answers on it. Sealed with the
        order's medical part."""
        await self._open(tenant_id, order_id)
        found = await self.existing(tenant_id, order_id, paper_id)
        order = await self._orders.lock(tenant_id, order_id)
        if order is None:
            raise NotFoundError("that order is not in your records")
        content = PaperMedical(
            diagnoses=clean_diagnoses(diagnoses, found.kind), answers=clean_answers(answers)
        )
        papers = {**order.medical.papers, str(found.id): content}
        medical = MedicalPart(
            lines=order.medical.lines,
            necessity=order.medical.necessity,
            details=order.medical.details,
            papers=papers,
        )
        await self._orders.save(
            replace(order, medical=medical, updated_at=self._now(), updated_by=by)
        )
        return content

    # ---- the daily pass -------------------------------------------------------------------

    async def watch(self, tenant_id: UUID) -> int:
        """Keep as expired each signed paper past its last day, and raise a "Needs you" item
        once for each paper that expires within 30 days. Returns how many changed."""
        day = self.today()
        changed = 0
        for paper in await self._store.past_due(tenant_id, day):
            found = await self._store.lock(tenant_id, paper.id)
            if found is None or found.state != "valid":
                continue
            await self._save(
                found, replace(found, state="expired"), "expired", by=None, by_module="orders"
            )
            changed += 1
        warned, _total = await self._store.expiring(
            tenant_id,
            day=day,
            until=day + timedelta(days=EXPIRY_WARNING_DAYS),
            limit=500,
            offset=0,
            unwarned=True,
        )
        for paper in warned:
            order = await self._orders.get(tenant_id, paper.order_id)
            if order is None:
                continue
            if self._queue is not None:
                await self._queue.raise_expiring(
                    tenant_id,
                    order,
                    paper,
                    f"{paper.kind} on order {order.number} expires on {paper.valid_until}",
                )
            await self._save(
                paper,
                replace(paper, warned_on=day),
                "warned",
                by=None,
                by_module="orders",
                note=f"expires on {paper.valid_until}",
            )
            changed += 1
        return changed
