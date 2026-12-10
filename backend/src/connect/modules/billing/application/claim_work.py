"""Working claims: holds, notes and their comments, appeal and audit records, who a claim is
assigned to, the work list with its buckets, bulk updates, changing a claim's payer,
moving a balance by hand, the write-off work list with a second person's approval, and
paper claim forms with their print history.

A claim's status, its payer and its money are still written only by `ClaimService`; this
service decides who works a claim and what stops it, and keeps what people said about
it. Who may do it is decided before the call, by the route's permission or by the job.
Every call names the organization; a record of another organization is not found.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from connect.modules.billing.application.claims import ClaimService, ClaimView
from connect.modules.billing.application.ports import (
    Files,
    FormFacts,
    Members,
    Payers,
    SheetPrinter,
    WorkStore,
)
from connect.modules.billing.domain.claim_work import (
    APPEAL_DECIDED,
    APPEAL_LABEL,
    APPEAL_MOVES,
    HOLD_LABEL,
    MAX_BULK,
    MAX_REASON,
    Appeal,
    AppealItem,
    AppealKind,
    AppealStatus,
    Assignment,
    BucketCount,
    ClaimHold,
    ClaimNote,
    ClaimWorkDetails,
    HoldKind,
    NoteComment,
    TransferDirection,
    WorkFilter,
    WorkRow,
    WorkSettings,
    WriteOffBatch,
    WriteOffCandidate,
    WriteOffItem,
    appeal_due,
    check_details,
    check_follow_up,
    check_hold,
    check_level,
    check_work_settings,
    clean_text,
)
from connect.modules.billing.domain.claims import ClaimStatus
from connect.modules.billing.domain.forms import (
    FORM_LABEL,
    ClaimForm,
    ClaimFormFacts,
    ClaimPrint,
    PayerForm,
    clean_edi_payer_id,
    clean_filing_code,
    clean_type_of_bill,
    cms1500,
    ub04,
)
from connect.modules.billing.domain.money import clean_cents
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_PAGE = 200
CLAIM_RECORD = "billing_claim"
"""How documents and the work queue name a claim."""
APPEAL_RECORD = "billing_appeal"
WRITE_OFF_SERIES = "WOB"
BulkAction = Literal["assign", "hold", "release", "note", "status"]


@dataclass(frozen=True, slots=True)
class WorkView:
    """Everything a person works on one claim, beside the claim itself."""

    claim_id: UUID
    assignment: Assignment | None
    holds: tuple[ClaimHold, ...]
    notes: tuple[ClaimNote, ...]
    appeals: tuple[Appeal, ...]
    prints: tuple[ClaimPrint, ...]
    form: ClaimForm
    details: ClaimWorkDetails | None = None


@dataclass(frozen=True, slots=True)
class BulkResult:
    claim_id: UUID
    done: bool
    message: str = ""


class ClaimWorkService:
    def __init__(
        self,
        store: WorkStore,
        claims: ClaimService,
        *,
        files: Files | None = None,
        printer: SheetPrinter | None = None,
        form_facts: FormFacts | None = None,
        payers: Payers | None = None,
        members: Members | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._claims = claims
        self._files = files
        self._printer = printer
        self._facts = form_facts
        self._payers = payers
        self._members = members
        self._now = now
        self._new_id = new_id

    def today(self) -> date:
        return self._now().date()

    # ---- settings ------------------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> WorkSettings:
        found = await self._store.work_settings(tenant_id)
        return found or WorkSettings(tenant_id=tenant_id, updated_at=self._now())

    async def save_settings(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        small_balance_cents: int,
        small_balance_days: int,
        print_offset_x: int,
        print_offset_y: int,
        reminders_on: bool,
        reminder_days: Sequence[int],
        reminder_minimum_cents: int,
    ) -> WorkSettings:
        saved = check_work_settings(
            WorkSettings(
                tenant_id=tenant_id,
                updated_at=self._now(),
                small_balance_cents=small_balance_cents,
                small_balance_days=small_balance_days,
                print_offset_x=print_offset_x,
                print_offset_y=print_offset_y,
                reminders_on=reminders_on,
                reminder_days=tuple(reminder_days),
                reminder_minimum_cents=reminder_minimum_cents,
                updated_by=by,
            )
        )
        await self._store.save_work_settings(saved)
        return saved

    # ---- one claim -----------------------------------------------------------------------

    async def _form_of(self, tenant_id: UUID, payer_id: str) -> PayerForm | None:
        return await self._store.payer_form(tenant_id, payer_id) if payer_id else None

    async def overview(self, tenant_id: UUID, claim_id: UUID) -> WorkView:
        view = await self._claims.view(tenant_id, claim_id)
        form = await self._form_of(tenant_id, view.claim.payer_id)
        return WorkView(
            claim_id=claim_id,
            assignment=await self._store.assignment(tenant_id, claim_id),
            holds=tuple(await self._store.holds(tenant_id, claim_id)),
            notes=tuple(await self._store.notes(tenant_id, claim_id)),
            appeals=tuple(await self._store.appeals(tenant_id, claim_id)),
            prints=tuple(await self._store.prints(tenant_id, claim_id)),
            form=form.form if form else "cms1500",
            details=await self._store.details(tenant_id, claim_id),
        )

    async def details(self, tenant_id: UUID, claim_id: UUID) -> ClaimWorkDetails:
        await self._claims.view(tenant_id, claim_id)
        found = await self._store.details(tenant_id, claim_id)
        return found or ClaimWorkDetails(
            claim_id=claim_id, tenant_id=tenant_id, updated_at=self._now()
        )

    async def save_details(
        self, tenant_id: UUID, by: UUID, claim_id: UUID, details: ClaimWorkDetails
    ) -> ClaimWorkDetails:
        """What a biller types on the claim page: the boxes, the reasons, notes, the date
        needed (it puts the claim in the follow-up bucket that day) and whether the claim
        is a letter of protection claim."""
        await self._claims.view(tenant_id, claim_id)
        saved = check_details(
            replace(
                details,
                claim_id=claim_id,
                tenant_id=tenant_id,
                updated_at=self._now(),
                updated_by=by,
            )
        )
        await self._store.save_details(saved)
        return saved

    async def _auto_note(self, tenant_id: UUID, claim_id: UUID, by: UUID | None, text: str) -> None:
        """A closed note that says what was done, so the claim's notes tell its story."""
        now = self._now()
        await self._store.add_note(
            ClaimNote(
                id=self._new_id(),
                tenant_id=tenant_id,
                claim_id=claim_id,
                text=text[:2000],
                status="closed",
                created_at=now,
                created_by=by,
                by_module="" if by else "billing",
                closed_at=now,
                closed_by=by,
            )
        )

    # ---- holds ---------------------------------------------------------------------------

    async def place_hold(
        self,
        tenant_id: UUID,
        by: UUID | None,
        claim_id: UUID,
        kind: HoldKind,
        *,
        reason: str = "",
        until: date | None = None,
        by_module: str = "",
    ) -> ClaimHold:
        claim = (await self._claims.view(tenant_id, claim_id)).claim
        if not claim.live:
            raise ConflictError("a void or corrected claim is not held")
        text = check_hold(kind, reason, until, self.today())
        if any(h.active and h.kind == kind for h in await self._store.holds(tenant_id, claim_id)):
            raise ConflictError(f"the claim already has an open {HOLD_LABEL[kind].lower()}")
        hold = ClaimHold(
            id=self._new_id(),
            tenant_id=tenant_id,
            claim_id=claim_id,
            kind=kind,
            reason=text,
            placed_at=self._now(),
            placed_by=by,
            by_module=by_module,
            until=until,
        )
        await self._store.add_hold(hold)
        return hold

    async def release_hold(
        self,
        tenant_id: UUID,
        by: UUID | None,
        hold_id: UUID,
        *,
        reason: str = "",
    ) -> ClaimHold:
        hold = await self._store.get_hold(tenant_id, hold_id)
        if hold is None or hold.tenant_id != tenant_id:
            raise NotFoundError("hold not found")
        if not hold.active:
            raise ConflictError("the hold is already released")
        released = replace(
            hold,
            released_at=self._now(),
            released_by=by,
            release_reason=clean_text(reason, "reason", limit=MAX_REASON, required=False),
        )
        await self._store.save_hold(released)
        return released

    async def _release_kind(
        self, tenant_id: UUID, claim_id: UUID, kind: HoldKind, by: UUID | None, why: str
    ) -> None:
        for hold in await self._store.holds(tenant_id, claim_id):
            if hold.active and hold.kind == kind:
                await self.release_hold(tenant_id, by, hold.id, reason=why)

    async def release_span_holds(self, tenant_id: UUID) -> int:
        """The job: each span-date hold whose day has come is released. Returns how many."""
        released = 0
        for hold in await self._store.open_holds(tenant_id, kind="span_date"):
            if hold.until is not None and hold.until <= self.today():
                await self.release_hold(tenant_id, None, hold.id, reason="its day came")
                released += 1
        return released

    # ---- notes ---------------------------------------------------------------------------

    async def add_note(
        self,
        tenant_id: UUID,
        by: UUID,
        claim_id: UUID,
        *,
        text: str,
        follow_up_on: date | None = None,
    ) -> ClaimNote:
        await self._claims.view(tenant_id, claim_id)
        note = ClaimNote(
            id=self._new_id(),
            tenant_id=tenant_id,
            claim_id=claim_id,
            text=clean_text(text, "note"),
            status="open",
            created_at=self._now(),
            created_by=by,
            follow_up_on=check_follow_up(follow_up_on, self.today()),
        )
        await self._store.add_note(note)
        return note

    async def _note(self, tenant_id: UUID, note_id: UUID) -> ClaimNote:
        found = await self._store.get_note(tenant_id, note_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("note not found")
        return found

    async def comment(self, tenant_id: UUID, by: UUID, note_id: UUID, *, text: str) -> ClaimNote:
        note = await self._note(tenant_id, note_id)
        if note.status != "open":
            raise ConflictError("a closed note takes no comment: add a new note")
        await self._store.add_comment(
            tenant_id,
            NoteComment(
                id=self._new_id(),
                note_id=note.id,
                text=clean_text(text, "comment"),
                at=self._now(),
                by_user=by,
            ),
        )
        return await self._note(tenant_id, note_id)

    async def close_note(self, tenant_id: UUID, by: UUID, note_id: UUID) -> ClaimNote:
        note = await self._note(tenant_id, note_id)
        if note.status != "open":
            raise ConflictError("the note is already closed")
        closed = replace(note, status="closed", closed_at=self._now(), closed_by=by)
        await self._store.save_note(closed)
        return await self._note(tenant_id, note_id)

    # ---- appeals and audits --------------------------------------------------------------

    async def _denied_on(self, tenant_id: UUID, claim_id: UUID) -> date:
        moves = await self._claims.history(tenant_id, claim_id)
        denied = [m.at.date() for m in moves if m.to_status == "denied"]
        return denied[-1] if denied else self.today()

    async def open_appeal(
        self,
        tenant_id: UUID,
        by: UUID,
        claim_id: UUID,
        *,
        kind: AppealKind,
        level: int,
        reason: str,
        items: Sequence[AppealItem],
        reference: str = "",
        due_on: date | None = None,
        audited_on: date | None = None,
        classification: str = "",
        dme_mac: str = "",
        case_id: str = "",
    ) -> Appeal:
        """An appeal of what the payer decided (due by the payer's appeal days after the
        denial, unless a person names the day), or an audit the payer opened."""
        view = await self._claims.view(tenant_id, claim_id)
        claim = view.claim
        if not claim.live:
            raise ConflictError("a void or corrected claim is not appealed")
        if kind == "appeal" and claim.status not in ("denied", "partly_paid", "paid", "appealed"):
            raise ConflictError("an appeal follows the payer's answer: denied or paid in part")
        lines = {x.id: x for x in view.lines}
        kept: list[AppealItem] = []
        for item in items:
            line = lines.get(item.claim_line_id)
            if line is None:
                raise ValidationError("an appeal's items are lines of the claim")
            amount = clean_cents(item.amount_cents, "a disputed amount")
            if amount > line.amount_cents:
                raise ValidationError(f"line {line.number} is disputed for at most what it billed")
            kept.append(
                AppealItem(
                    line.id, amount, clean_text(item.note, "note", limit=500, required=False)
                )
            )
        if due_on is None and kind == "appeal":
            days = await self._payers.appeal_days(tenant_id, claim.payer_id) if self._payers else 0
            due_on = appeal_due(await self._denied_on(tenant_id, claim_id), days)
        now = self._now()
        appeal = Appeal(
            id=self._new_id(),
            tenant_id=tenant_id,
            claim_id=claim_id,
            kind=kind,
            level=check_level(level),
            status="open",
            reason=clean_text(reason, "reason"),
            opened_on=self.today(),
            created_at=now,
            updated_at=now,
            due_on=due_on,
            reference=" ".join(reference.split())[:60],
            items=tuple(kept),
            created_by=by,
            updated_by=by,
            audited_on=audited_on,
            classification=" ".join(classification.split())[:60],
            dme_mac=" ".join(dme_mac.split())[:60],
            case_id=" ".join(case_id.split())[:60],
        )
        await self._store.add_appeal(appeal)
        return appeal

    async def move_appeal(
        self,
        tenant_id: UUID,
        by: UUID,
        appeal_id: UUID,
        to: AppealStatus,
        *,
        outcome: str = "",
        recovered_cents: int = 0,
        on: date | None = None,
    ) -> Appeal:
        """Sent, then won, partly won, lost, or withdrawn. Sending an appeal moves a denied
        or partly paid claim to appealed; what the payer pays comes on its remittance."""
        appeal = await self._store.get_appeal(tenant_id, appeal_id)
        if appeal is None or appeal.tenant_id != tenant_id:
            raise NotFoundError("appeal not found")
        if to not in APPEAL_MOVES[appeal.status]:
            raise ConflictError(
                f"an appeal that is {APPEAL_LABEL[appeal.status].lower()} cannot be made"
                f" {APPEAL_LABEL[to].lower()}"
            )
        day = on or self.today()
        if day > self.today():
            raise ValidationError("the day is today or earlier")
        said = clean_text(outcome, "outcome", limit=1000, required=to in APPEAL_DECIDED)
        changed = replace(
            appeal,
            status=to,
            updated_at=self._now(),
            updated_by=by,
            sent_on=day if to == "sent" else appeal.sent_on,
            decided_on=day if to in APPEAL_DECIDED else appeal.decided_on,
            outcome=said or appeal.outcome,
            recovered_cents=clean_cents(recovered_cents, "the amount recovered")
            if to in ("won", "partly_won")
            else appeal.recovered_cents,
        )
        await self._store.save_appeal(changed)
        if to == "sent" and appeal.kind == "appeal":
            claim = (await self._claims.view(tenant_id, appeal.claim_id)).claim
            if claim.status in ("denied", "partly_paid"):
                await self._claims.move(
                    tenant_id, by, claim.id, "appealed", reason=f"appeal level {appeal.level} sent"
                )
        return changed

    # ---- assignment ----------------------------------------------------------------------

    async def assign(
        self, tenant_id: UUID, by: UUID, claim_id: UUID, to: UUID | None
    ) -> Assignment | None:
        """The person who works the claim, or nobody. Assigning releases an unassigned
        hold."""
        await self._claims.view(tenant_id, claim_id)
        if to is None:
            await self._store.unassign(tenant_id, claim_id)
            return None
        if self._members is not None and not await self._members.is_member(tenant_id, to):
            raise ValidationError("choose one of the organization's people")
        assignment = Assignment(
            claim_id=claim_id,
            tenant_id=tenant_id,
            assigned_to=to,
            assigned_at=self._now(),
            assigned_by=by,
        )
        await self._store.assign(assignment)
        await self._release_kind(tenant_id, claim_id, "unassigned", by, "assigned")
        return assignment

    # ---- the work list -------------------------------------------------------------------

    async def work_list(
        self, tenant_id: UUID, where: WorkFilter, *, limit: int = 50, offset: int = 0
    ) -> tuple[builtins.list[WorkRow], int]:
        return await self._store.work_rows(
            tenant_id,
            where,
            today=self.today(),
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def buckets(
        self, tenant_id: UUID, *, assigned_to: UUID | None = None
    ) -> builtins.list[BucketCount]:
        return await self._store.buckets(tenant_id, today=self.today(), assigned_to=assigned_to)

    async def bulk(
        self,
        tenant_id: UUID,
        by: UUID,
        claim_ids: Sequence[UUID],
        action: BulkAction,
        *,
        assign_to: UUID | None = None,
        hold_kind: HoldKind | None = None,
        reason: str = "",
        until: date | None = None,
        text: str = "",
        follow_up_on: date | None = None,
        to: ClaimStatus | None = None,
    ) -> builtins.list[BulkResult]:
        """One action on many claims. Each claim is tried on its own: one that cannot take
        it is reported with why, the others are done."""
        chosen = list(dict.fromkeys(claim_ids))
        if not chosen:
            raise ValidationError("choose at least one claim")
        if len(chosen) > MAX_BULK:
            raise ValidationError(f"choose at most {MAX_BULK} claims at once")
        if action == "hold" and hold_kind is None:
            raise ValidationError("say which hold")
        if action == "status" and to is None:
            raise ValidationError("say which status")
        results: list[BulkResult] = []
        for claim_id in chosen:
            try:
                if action == "assign":
                    await self.assign(tenant_id, by, claim_id, assign_to)
                elif action == "hold" and hold_kind is not None:
                    await self.place_hold(
                        tenant_id, by, claim_id, hold_kind, reason=reason, until=until
                    )
                elif action == "release":
                    open_ = [
                        h
                        for h in await self._store.holds(tenant_id, claim_id)
                        if h.active and (hold_kind is None or h.kind == hold_kind)
                    ]
                    if not open_:
                        raise ConflictError("no open hold to release")
                    for hold in open_:
                        await self.release_hold(tenant_id, by, hold.id, reason=reason)
                elif action == "note":
                    await self.add_note(
                        tenant_id, by, claim_id, text=text, follow_up_on=follow_up_on
                    )
                elif action == "status" and to is not None:
                    await self._claims.move(tenant_id, by, claim_id, to, reason=reason)
                results.append(BulkResult(claim_id, True))
            except (ConflictError, ValidationError, NotFoundError) as error:
                results.append(BulkResult(claim_id, False, str(error)))
        return results

    # ---- payer and balance ---------------------------------------------------------------

    async def change_payer(
        self, tenant_id: UUID, by: UUID, claim_id: UUID, policy_id: UUID, *, reason: str
    ) -> ClaimView:
        before = (await self._claims.view(tenant_id, claim_id)).claim
        after = await self._claims.change_payer(tenant_id, by, claim_id, policy_id, reason=reason)
        text = f"Payer changed from {before.payer_id or 'none'} to {after.claim.payer_id}: {reason}"
        await self._auto_note(tenant_id, claim_id, by, text)
        if after.claim.id != claim_id:
            await self._auto_note(
                tenant_id, after.claim.id, by, f"Made in place of claim {before.number}: {reason}"
            )
        return after

    async def transfer(
        self,
        tenant_id: UUID,
        by: UUID,
        claim_id: UUID,
        direction: TransferDirection,
        amount_cents: int,
        *,
        reason: str,
    ) -> ClaimView:
        view = await self._claims.transfer_balance(
            tenant_id, by, claim_id, direction, amount_cents, reason=reason
        )
        where = "to the patient" if direction == "to_patient" else "back to the payer"
        whole, part = divmod(amount_cents, 100)
        await self._auto_note(
            tenant_id, claim_id, by, f"Moved ${whole:,}.{part:02d} {where}: {reason}"
        )
        return view

    # ---- write-offs ----------------------------------------------------------------------

    async def write_off_candidates(
        self,
        tenant_id: UUID,
        *,
        max_cents: int | None = None,
        older_than_days: int | None = None,
        limit: int = 200,
    ) -> builtins.list[WriteOffCandidate]:
        """Small balances old enough to write off: on claims (what a payer owes) and on
        charges (what a patient owes)."""
        settings = await self.settings(tenant_id)
        cap = settings.small_balance_cents if max_cents is None else max_cents
        days = settings.small_balance_days if older_than_days is None else older_than_days
        return await self._store.write_off_candidates(
            tenant_id,
            max_cents=clean_cents(cap, "the largest balance"),
            older_than=self.today() - timedelta(days=max(0, days)),
            today=self.today(),
            limit=max(1, min(limit, 1000)),
        )

    async def propose_write_offs(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        items: Sequence[WriteOffCandidate],
        reason: str,
    ) -> WriteOffBatch:
        """A batch of write-offs for a second person to approve. Nothing is written off
        yet."""
        text = clean_text(reason, "reason", limit=MAX_REASON)
        if not items:
            raise ValidationError("choose at least one balance")
        if len(items) > MAX_BULK * 5:
            raise ValidationError("a batch has at most 1000 balances")
        batch_id = self._new_id()
        kept: list[WriteOffItem] = []
        seen: set[tuple[UUID | None, UUID | None]] = set()
        for item in items:
            if (item.claim_id is None) == (item.charge_id is None):
                raise ValidationError("each balance is a claim's or a charge's")
            key = (item.claim_id, item.charge_id)
            if key in seen:
                raise ValidationError("a balance is in the batch once")
            seen.add(key)
            # The contact is the claim's or the charge's own, never the caller's word.
            if item.claim_id is not None:
                contact_id = (await self._claims.view(tenant_id, item.claim_id)).claim.contact_id
            else:
                assert item.charge_id is not None
                contact_id = (await self._claims.charge(tenant_id, item.charge_id)).contact_id
            kept.append(
                WriteOffItem(
                    id=self._new_id(),
                    batch_id=batch_id,
                    contact_id=contact_id,
                    amount_cents=clean_cents(item.owed_cents, "a write-off", allow_zero=False),
                    claim_id=item.claim_id,
                    charge_id=item.charge_id,
                )
            )
        batch = WriteOffBatch(
            id=batch_id,
            tenant_id=tenant_id,
            number=await self._store.next_number(tenant_id, WRITE_OFF_SERIES),
            status="proposed",
            reason=text,
            proposed_at=self._now(),
            proposed_by=by,
            items=tuple(kept),
        )
        await self._store.add_batch(batch)
        return batch

    async def decide_write_offs(
        self, tenant_id: UUID, by: UUID, batch_id: UUID, *, approve: bool, note: str = ""
    ) -> WriteOffBatch:
        """A second person approves (each balance is written off, never more than it owes
        now) or refuses the batch. The person who proposed it does not decide it."""
        batch = await self._store.lock_batch(tenant_id, batch_id)
        if batch is None or batch.tenant_id != tenant_id:
            raise NotFoundError("write-off batch not found")
        if batch.status != "proposed":
            raise ConflictError("the batch is already decided")
        if batch.proposed_by == by:
            raise ConflictError(
                "a second person decides a write-off batch: not the one who proposed it"
            )
        said = clean_text(note, "note", limit=MAX_REASON, required=not approve)
        items: list[WriteOffItem] = []
        if approve:
            why = f"write-off batch {batch.number}: {batch.reason}"
            for item in batch.items:
                items.append(await self._post_item(tenant_id, by, item, why))
        decided = replace(
            batch,
            status="approved" if approve else "refused",
            decided_at=self._now(),
            decided_by=by,
            decision_note=said,
            items=tuple(items) if approve else batch.items,
        )
        await self._store.save_batch(decided)
        return decided

    async def _post_item(
        self, tenant_id: UUID, by: UUID, item: WriteOffItem, why: str
    ) -> WriteOffItem:
        try:
            if item.claim_id is not None:
                owed = await self._claims.claim_balance(tenant_id, item.claim_id)
                take = min(owed, item.amount_cents)
                if take <= 0:
                    return replace(item, message="nothing is owed now")
                await self._claims.write_off(tenant_id, by, item.claim_id, take, reason=why)
            elif item.charge_id is not None:
                owed = await self._claims.patient_owed(tenant_id, item.charge_id)
                take = min(owed, item.amount_cents)
                if take <= 0:
                    return replace(item, message="nothing is owed now")
                await self._claims.write_off_patient(
                    tenant_id, by, item.charge_id, take, reason=why
                )
            else:
                return replace(item, message="names no balance")
        except (ConflictError, ValidationError, NotFoundError) as error:
            return replace(item, message=str(error)[:300])
        return replace(
            item, posted_cents=take, message="" if take == item.amount_cents else "less was owed"
        )

    async def batches(
        self, tenant_id: UUID, *, status: str | None = None, limit: int = 50, offset: int = 0
    ) -> tuple[builtins.list[WriteOffBatch], int]:
        return await self._store.batches(
            tenant_id, status=status, limit=max(1, min(limit, MAX_PAGE)), offset=max(0, offset)
        )

    async def batch(self, tenant_id: UUID, batch_id: UUID) -> WriteOffBatch:
        found = await self._store.lock_batch(tenant_id, batch_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("write-off batch not found")
        return found

    # ---- claim forms ---------------------------------------------------------------------

    async def payer_forms(self, tenant_id: UUID) -> builtins.list[PayerForm]:
        return await self._store.payer_forms(tenant_id)

    async def save_payer_form(
        self,
        tenant_id: UUID,
        by: UUID,
        payer_id: str,
        *,
        form: ClaimForm,
        type_of_bill: str,
        edi_payer_id: str = "",
        filing_code: str = "",
    ) -> PayerForm:
        payer = payer_id.strip()
        if not payer:
            raise ValidationError("choose a payer")
        bill = clean_type_of_bill(type_of_bill)
        if form == "ub04" and not bill:
            raise ValidationError("a payer that takes the UB-04 needs its type of bill")
        saved = PayerForm(
            tenant_id=tenant_id,
            payer_id=payer,
            form=form,
            updated_at=self._now(),
            type_of_bill=bill if form == "ub04" else "",
            updated_by=by,
            edi_payer_id=clean_edi_payer_id(edi_payer_id),
            filing_code=clean_filing_code(filing_code),
        )
        await self._store.save_payer_form(saved)
        return saved

    async def remove_payer_form(self, tenant_id: UUID, payer_id: str) -> None:
        await self._store.remove_payer_form(tenant_id, payer_id.strip())

    async def print_claim(
        self,
        tenant_id: UUID,
        by: UUID,
        claim_id: UUID,
        *,
        data_only: bool,
        form: ClaimForm | None = None,
        reason: str = "",
    ) -> ClaimPrint:
        """The claim on its payer's paper form (or the one named), kept as a PDF document
        of the claim with a print history line. Printing it again needs a reason; printing
        releases a reprint hold."""
        if self._printer is None or self._files is None:
            raise ValidationError("printing is not set up")
        view = await self._claims.view(tenant_id, claim_id)
        claim = view.claim
        if claim.status == "void" and claim.frequency != "void":
            raise ConflictError("a void claim is not printed")
        if not view.lines:
            raise ConflictError("the claim has no line")
        earlier = await self._store.prints(tenant_id, claim_id)
        text = clean_text(reason, "reason", limit=MAX_REASON, required=bool(earlier))
        payer_form = await self._form_of(tenant_id, claim.payer_id)
        chosen: ClaimForm = form or (payer_form.form if payer_form else "cms1500")
        facts = await self._facts.facts(tenant_id, claim) if self._facts else ClaimFormFacts()
        settings = await self.settings(tenant_id)
        offset = (float(settings.print_offset_x), float(settings.print_offset_y))
        if chosen == "ub04":
            bill = payer_form.type_of_bill if payer_form else ""
            if not bill:
                raise ValidationError("set the payer's UB-04 type of bill before printing it")
            sheet = ub04(
                claim,
                view.lines,
                facts,
                type_of_bill=bill,
                data_only=data_only,
                printed_on=self.today(),
                offset=offset,
            )
        else:
            sheet = cms1500(
                claim,
                view.lines,
                facts,
                data_only=data_only,
                printed_on=self.today(),
                offset=offset,
            )
        number = len(earlier) + 1
        document_id = await self._files.keep(
            tenant_id,
            by,
            owner_type=CLAIM_RECORD,
            owner_id=claim.id,
            title=f"{FORM_LABEL[chosen]} {claim.number} print {number}",
            data=self._printer.pdf(sheet),
            content_type="application/pdf",
        )
        printed = ClaimPrint(
            id=self._new_id(),
            tenant_id=tenant_id,
            claim_id=claim.id,
            form=chosen,
            number=number,
            printed_at=self._now(),
            data_only=data_only,
            pages=len(sheet.pages),
            printed_by=by,
            document_id=document_id,
            reason=text,
        )
        await self._store.add_print(printed)
        await self._release_kind(tenant_id, claim.id, "reprint", by, "printed")
        return printed

    async def prints(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[ClaimPrint]:
        await self._claims.view(tenant_id, claim_id)
        return await self._store.prints(tenant_id, claim_id)
