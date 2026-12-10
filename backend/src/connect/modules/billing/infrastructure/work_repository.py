"""Working claims, paper forms, statement cycles, facility invoices and reminders in the
tenant's database.

The work list reads each claim's balance from the ledger (what its payer still owes), its
open holds, its earliest open follow-up and its earliest appeal due day, all in one query.
The write-off list reads small balances the same way, on claims (what a payer owes) and on
charges (what a patient owes), leaving out ones already in a batch waiting for a decision.
"""

from __future__ import annotations

import builtins
from datetime import date, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Date as SqlDate
from sqlalchemy import (
    and_,
    case,
    cast,
    delete,
    exists,
    func,
    not_,
    or_,
    select,
    union_all,
    update,
)
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from connect.modules.billing.domain.claim_work import (
    APPEAL_STATUSES,
    BUCKET_STATUSES,
    BUCKETS,
    HOLD_KINDS,
    WORKED,
    Appeal,
    AppealItem,
    AppealStatus,
    Assignment,
    BatchStatus,
    Bucket,
    BucketCount,
    ClaimHold,
    ClaimNote,
    ClaimWorkDetails,
    HoldKind,
    NoteComment,
    WorkFilter,
    WorkRow,
    WorkSettings,
    WriteOffBatch,
    WriteOffCandidate,
    WriteOffItem,
)
from connect.modules.billing.domain.claims import CLAIM_STATUSES, ClaimStatus
from connect.modules.billing.domain.forms import ClaimForm, ClaimPrint, PayerForm
from connect.modules.billing.domain.payments import Invoice
from connect.modules.billing.domain.statements import (
    Aging,
    BalanceReminder,
    FacilityInvoice,
    FacilityLine,
    FacilityPayment,
    FacilityStatus,
    ReminderStatus,
    StatementCycle,
    StatementDetail,
    StatementPrint,
    StatementRun,
)
from connect.modules.billing.infrastructure.models import (
    ChargeRow,
    ClaimLineRow,
    ClaimRow,
    CounterRow,
    InvoiceRow,
    LedgerEntryRow,
)
from connect.modules.billing.infrastructure.payments_repository import SqlPaymentStore
from connect.modules.billing.infrastructure.work_models import (
    AppealRow,
    AssignmentRow,
    BalanceReminderRow,
    ClaimDetailsRow,
    ClaimHoldRow,
    ClaimNoteRow,
    ClaimPrintRow,
    FacilityInvoiceRow,
    FacilityLineRow,
    FacilityPaymentRow,
    NoteCommentRow,
    PayerFormRow,
    StatementCycleRow,
    StatementDetailRow,
    StatementPrintRow,
    StatementRunRow,
    WorkSettingsRow,
    WriteOffBatchRow,
    WriteOffItemRow,
)

_PAYER_OWES = ("submitted", "accepted", "denied", "partly_paid", "appealed")
"""Claims whose small leftover balance the write-off list offers."""


def _claim_status(value: str) -> ClaimStatus:
    for status in CLAIM_STATUSES:
        if status == value:
            return status
    return "draft"


def _hold_kind(value: str) -> HoldKind:
    for kind in HOLD_KINDS:
        if kind == value:
            return kind
    return "manual"


def _appeal_status(value: str) -> AppealStatus:
    for status in APPEAL_STATUSES:
        if status == value:
            return status
    return "open"


def _batch_status(value: str) -> BatchStatus:
    return "approved" if value == "approved" else "refused" if value == "refused" else "proposed"


def _form(value: str) -> ClaimForm:
    return "ub04" if value == "ub04" else "cms1500"


def _hold(row: ClaimHoldRow) -> ClaimHold:
    return ClaimHold(
        id=row.id,
        tenant_id=row.tenant_id,
        claim_id=row.claim_id,
        kind=_hold_kind(row.kind),
        reason=row.reason,
        placed_at=row.placed_at,
        placed_by=row.placed_by,
        by_module=row.by_module,
        until=row.until,
        released_at=row.released_at,
        released_by=row.released_by,
        release_reason=row.release_reason,
    )


def _appeal(row: AppealRow) -> Appeal:
    return Appeal(
        id=row.id,
        tenant_id=row.tenant_id,
        claim_id=row.claim_id,
        kind="audit" if row.kind == "audit" else "appeal",
        level=row.level,
        status=_appeal_status(row.status),
        reason=row.reason,
        opened_on=row.opened_on,
        created_at=row.created_at,
        updated_at=row.updated_at,
        due_on=row.due_on,
        sent_on=row.sent_on,
        decided_on=row.decided_on,
        outcome=row.outcome,
        recovered_cents=row.recovered_cents,
        reference=row.reference,
        items=tuple(
            AppealItem(
                claim_line_id=UUID(str(item["claim_line_id"])),
                amount_cents=int(item["amount_cents"]),
                note=str(item.get("note", "")),
            )
            for item in row.items
        ),
        created_by=row.created_by,
        updated_by=row.updated_by,
        audited_on=row.audited_on,
        classification=row.classification,
        dme_mac=row.dme_mac,
        case_id=row.case_id,
    )


def _appeal_values(appeal: Appeal) -> dict[str, Any]:
    return {
        "id": appeal.id,
        "tenant_id": appeal.tenant_id,
        "claim_id": appeal.claim_id,
        "kind": appeal.kind,
        "level": appeal.level,
        "status": appeal.status,
        "reason": appeal.reason,
        "opened_on": appeal.opened_on,
        "due_on": appeal.due_on,
        "sent_on": appeal.sent_on,
        "decided_on": appeal.decided_on,
        "outcome": appeal.outcome,
        "recovered_cents": appeal.recovered_cents,
        "reference": appeal.reference,
        "items": [
            {
                "claim_line_id": str(i.claim_line_id),
                "amount_cents": i.amount_cents,
                "note": i.note,
            }
            for i in appeal.items
        ],
        "created_at": appeal.created_at,
        "updated_at": appeal.updated_at,
        "created_by": appeal.created_by,
        "updated_by": appeal.updated_by,
        "audited_on": appeal.audited_on,
        "classification": appeal.classification,
        "dme_mac": appeal.dme_mac,
        "case_id": appeal.case_id,
    }


def _details(row: ClaimDetailsRow) -> ClaimWorkDetails:
    return ClaimWorkDetails(
        claim_id=row.claim_id,
        tenant_id=row.tenant_id,
        updated_at=row.updated_at,
        date_needed=row.date_needed,
        audit_status=row.audit_status,
        void_reason_type=row.void_reason_type,
        delay_reason=row.delay_reason,
        box_10d=row.box_10d,
        box_10=row.box_10,
        box_24ia=row.box_24ia,
        box_24jb=row.box_24jb,
        eclaims_attachment=row.eclaims_attachment,
        attachment_id=row.attachment_id,
        zero_on_void=row.zero_on_void,
        notes=row.notes,
        lop=row.lop,
        updated_by=row.updated_by,
    )


def _payer_form(row: PayerFormRow) -> PayerForm:
    return PayerForm(
        tenant_id=row.tenant_id,
        payer_id=row.payer_id,
        form=_form(row.form),
        updated_at=row.updated_at,
        type_of_bill=row.type_of_bill,
        updated_by=row.updated_by,
        edi_payer_id=row.edi_payer_id,
        filing_code=row.filing_code,
    )


def _print(row: ClaimPrintRow) -> ClaimPrint:
    return ClaimPrint(
        id=row.id,
        tenant_id=row.tenant_id,
        claim_id=row.claim_id,
        form=_form(row.form),
        number=row.number,
        printed_at=row.printed_at,
        data_only=row.data_only,
        pages=row.pages,
        printed_by=row.printed_by,
        document_id=row.document_id,
        reason=row.reason,
    )


async def _next_number(session: AsyncSession, tenant_id: UUID, series: str) -> str:
    value = await session.scalar(
        insert(CounterRow)
        .values(tenant_id=tenant_id, series=series, next_value=2)
        .on_conflict_do_update(
            index_elements=["tenant_id", "series"],
            set_={"next_value": CounterRow.next_value + 1},
        )
        .returning(CounterRow.next_value)
    )
    return f"{series}-{int(value or 2) - 1:06d}"


class SqlClaimWorkStore:
    """Billing's `WorkStore`."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    # ---- holds ---------------------------------------------------------------------------

    async def add_hold(self, hold: ClaimHold) -> None:
        self._session.add(
            ClaimHoldRow(
                id=hold.id,
                tenant_id=hold.tenant_id,
                claim_id=hold.claim_id,
                kind=hold.kind,
                reason=hold.reason,
                placed_at=hold.placed_at,
                placed_by=hold.placed_by,
                by_module=hold.by_module,
                until=hold.until,
            )
        )
        await self._session.flush()

    async def save_hold(self, hold: ClaimHold) -> None:
        await self._session.execute(
            update(ClaimHoldRow)
            .where(ClaimHoldRow.tenant_id == hold.tenant_id, ClaimHoldRow.id == hold.id)
            .values(
                released_at=hold.released_at,
                released_by=hold.released_by,
                release_reason=hold.release_reason,
            )
        )

    async def get_hold(self, tenant_id: UUID, hold_id: UUID) -> ClaimHold | None:
        row = await self._session.scalar(
            select(ClaimHoldRow)
            .where(ClaimHoldRow.tenant_id == tenant_id, ClaimHoldRow.id == hold_id)
            .execution_options(populate_existing=True)
        )
        return _hold(row) if row is not None else None

    async def holds(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[ClaimHold]:
        rows = await self._session.scalars(
            select(ClaimHoldRow)
            .where(ClaimHoldRow.tenant_id == tenant_id, ClaimHoldRow.claim_id == claim_id)
            .order_by(ClaimHoldRow.placed_at.desc())
            .execution_options(populate_existing=True)
        )
        return [_hold(row) for row in rows]

    async def open_holds(
        self, tenant_id: UUID, *, kind: str | None = None
    ) -> builtins.list[ClaimHold]:
        query = select(ClaimHoldRow).where(
            ClaimHoldRow.tenant_id == tenant_id, ClaimHoldRow.released_at.is_(None)
        )
        if kind is not None:
            query = query.where(ClaimHoldRow.kind == kind)
        rows = await self._session.scalars(
            query.order_by(ClaimHoldRow.placed_at).execution_options(populate_existing=True)
        )
        return [_hold(row) for row in rows]

    # ---- notes ---------------------------------------------------------------------------

    async def add_note(self, note: ClaimNote) -> None:
        self._session.add(
            ClaimNoteRow(
                id=note.id,
                tenant_id=note.tenant_id,
                claim_id=note.claim_id,
                text=note.text,
                status=note.status,
                created_at=note.created_at,
                created_by=note.created_by,
                by_module=note.by_module,
                follow_up_on=note.follow_up_on,
                closed_at=note.closed_at,
                closed_by=note.closed_by,
            )
        )
        await self._session.flush()

    async def save_note(self, note: ClaimNote) -> None:
        await self._session.execute(
            update(ClaimNoteRow)
            .where(ClaimNoteRow.tenant_id == note.tenant_id, ClaimNoteRow.id == note.id)
            .values(
                status=note.status,
                follow_up_on=note.follow_up_on,
                closed_at=note.closed_at,
                closed_by=note.closed_by,
            )
        )

    async def _comments(self, note_ids: builtins.list[UUID]) -> dict[UUID, list[NoteComment]]:
        found: dict[UUID, list[NoteComment]] = {}
        if not note_ids:
            return found
        rows = await self._session.scalars(
            select(NoteCommentRow)
            .where(NoteCommentRow.note_id.in_(note_ids))
            .order_by(NoteCommentRow.seq)
        )
        for row in rows:
            found.setdefault(row.note_id, []).append(
                NoteComment(
                    id=row.id, note_id=row.note_id, text=row.text, at=row.at, by_user=row.by_user
                )
            )
        return found

    def _note(self, row: ClaimNoteRow, comments: list[NoteComment]) -> ClaimNote:
        return ClaimNote(
            id=row.id,
            tenant_id=row.tenant_id,
            claim_id=row.claim_id,
            text=row.text,
            status="closed" if row.status == "closed" else "open",
            created_at=row.created_at,
            created_by=row.created_by,
            by_module=row.by_module,
            follow_up_on=row.follow_up_on,
            closed_at=row.closed_at,
            closed_by=row.closed_by,
            comments=tuple(comments),
        )

    async def get_note(self, tenant_id: UUID, note_id: UUID) -> ClaimNote | None:
        row = await self._session.scalar(
            select(ClaimNoteRow)
            .where(ClaimNoteRow.tenant_id == tenant_id, ClaimNoteRow.id == note_id)
            .execution_options(populate_existing=True)
        )
        if row is None:
            return None
        return self._note(row, (await self._comments([row.id])).get(row.id, []))

    async def notes(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[ClaimNote]:
        rows = list(
            await self._session.scalars(
                select(ClaimNoteRow)
                .where(ClaimNoteRow.tenant_id == tenant_id, ClaimNoteRow.claim_id == claim_id)
                .order_by(ClaimNoteRow.created_at.desc())
                .execution_options(populate_existing=True)
            )
        )
        comments = await self._comments([row.id for row in rows])
        return [self._note(row, comments.get(row.id, [])) for row in rows]

    async def add_comment(self, tenant_id: UUID, comment: NoteComment) -> None:
        self._session.add(
            NoteCommentRow(
                id=comment.id,
                tenant_id=tenant_id,
                note_id=comment.note_id,
                text=comment.text,
                at=comment.at,
                by_user=comment.by_user,
            )
        )
        await self._session.flush()

    # ---- appeals -------------------------------------------------------------------------

    async def add_appeal(self, appeal: Appeal) -> None:
        self._session.add(AppealRow(**_appeal_values(appeal)))
        await self._session.flush()

    async def save_appeal(self, appeal: Appeal) -> None:
        values = _appeal_values(appeal)
        for key in ("id", "tenant_id", "claim_id", "created_at", "created_by"):
            values.pop(key)
        await self._session.execute(
            update(AppealRow)
            .where(AppealRow.tenant_id == appeal.tenant_id, AppealRow.id == appeal.id)
            .values(**values)
        )

    async def get_appeal(self, tenant_id: UUID, appeal_id: UUID) -> Appeal | None:
        row = await self._session.scalar(
            select(AppealRow)
            .where(AppealRow.tenant_id == tenant_id, AppealRow.id == appeal_id)
            .execution_options(populate_existing=True)
        )
        return _appeal(row) if row is not None else None

    async def appeals(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[Appeal]:
        rows = await self._session.scalars(
            select(AppealRow)
            .where(AppealRow.tenant_id == tenant_id, AppealRow.claim_id == claim_id)
            .order_by(AppealRow.created_at.desc())
            .execution_options(populate_existing=True)
        )
        return [_appeal(row) for row in rows]

    # ---- what a biller types on a claim ----------------------------------------------------

    async def details(self, tenant_id: UUID, claim_id: UUID) -> ClaimWorkDetails | None:
        row = await self._session.scalar(
            select(ClaimDetailsRow)
            .where(ClaimDetailsRow.tenant_id == tenant_id, ClaimDetailsRow.claim_id == claim_id)
            .execution_options(populate_existing=True)
        )
        return _details(row) if row is not None else None

    async def save_details(self, details: ClaimWorkDetails) -> None:
        values: dict[str, Any] = {
            "claim_id": details.claim_id,
            "tenant_id": details.tenant_id,
            "date_needed": details.date_needed,
            "audit_status": details.audit_status,
            "void_reason_type": details.void_reason_type,
            "delay_reason": details.delay_reason,
            "box_10d": details.box_10d,
            "box_10": details.box_10,
            "box_24ia": details.box_24ia,
            "box_24jb": details.box_24jb,
            "eclaims_attachment": details.eclaims_attachment,
            "attachment_id": details.attachment_id,
            "zero_on_void": details.zero_on_void,
            "notes": details.notes,
            "lop": details.lop,
            "updated_at": details.updated_at,
            "updated_by": details.updated_by,
        }
        changed = {k: v for k, v in values.items() if k not in ("claim_id", "tenant_id")}
        await self._session.execute(
            insert(ClaimDetailsRow)
            .values(**values)
            .on_conflict_do_update(index_elements=["claim_id"], set_=changed)
        )

    # ---- assignment ----------------------------------------------------------------------

    async def assignment(self, tenant_id: UUID, claim_id: UUID) -> Assignment | None:
        row = await self._session.scalar(
            select(AssignmentRow)
            .where(AssignmentRow.tenant_id == tenant_id, AssignmentRow.claim_id == claim_id)
            .execution_options(populate_existing=True)
        )
        if row is None:
            return None
        return Assignment(
            claim_id=row.claim_id,
            tenant_id=row.tenant_id,
            assigned_to=row.assigned_to,
            assigned_at=row.assigned_at,
            assigned_by=row.assigned_by,
        )

    async def assign(self, assignment: Assignment) -> None:
        values = {
            "claim_id": assignment.claim_id,
            "tenant_id": assignment.tenant_id,
            "assigned_to": assignment.assigned_to,
            "assigned_at": assignment.assigned_at,
            "assigned_by": assignment.assigned_by,
        }
        await self._session.execute(
            insert(AssignmentRow)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["claim_id"],
                set_={k: v for k, v in values.items() if k not in ("claim_id", "tenant_id")},
            )
        )

    async def unassign(self, tenant_id: UUID, claim_id: UUID) -> None:
        await self._session.execute(
            delete(AssignmentRow).where(
                AssignmentRow.tenant_id == tenant_id, AssignmentRow.claim_id == claim_id
            )
        )

    # ---- the work list -------------------------------------------------------------------

    def _facts(self, tenant_id: UUID) -> Any:
        """One row per claim with its balance, open holds, follow-up and appeal due day."""
        answered = LedgerEntryRow.kind.in_(("payer_payment", "contractual"))
        contractual = case(
            (LedgerEntryRow.kind == "contractual", LedgerEntryRow.amount_cents), else_=0
        )
        balance = (
            select(
                LedgerEntryRow.claim_id.label("claim_id"),
                func.sum(LedgerEntryRow.amount_cents).label("balance"),
                func.sum(contractual).label("contractual"),
                func.bool_or(answered).label("answered"),
            )
            .where(
                LedgerEntryRow.tenant_id == tenant_id,
                LedgerEntryRow.party == "insurance",
                LedgerEntryRow.claim_id.is_not(None),
            )
            .group_by(LedgerEntryRow.claim_id)
            .subquery()
        )
        holds = (
            select(
                ClaimHoldRow.claim_id.label("claim_id"),
                func.array_agg(ClaimHoldRow.kind).label("kinds"),
            )
            .where(ClaimHoldRow.tenant_id == tenant_id, ClaimHoldRow.released_at.is_(None))
            .group_by(ClaimHoldRow.claim_id)
            .subquery()
        )
        needed = union_all(
            select(
                ClaimNoteRow.claim_id.label("claim_id"),
                ClaimNoteRow.follow_up_on.label("day"),
            ).where(ClaimNoteRow.tenant_id == tenant_id, ClaimNoteRow.status == "open"),
            select(
                ClaimDetailsRow.claim_id.label("claim_id"),
                ClaimDetailsRow.date_needed.label("day"),
            ).where(
                ClaimDetailsRow.tenant_id == tenant_id, ClaimDetailsRow.date_needed.is_not(None)
            ),
        ).subquery()
        follow = (
            select(
                needed.c.claim_id.label("claim_id"),
                func.min(needed.c.day).label("follow_up_on"),
            )
            .group_by(needed.c.claim_id)
            .subquery()
        )
        due = (
            select(
                AppealRow.claim_id.label("claim_id"),
                func.min(AppealRow.due_on).label("due_on"),
            )
            .where(AppealRow.tenant_id == tenant_id, AppealRow.status.in_(("open", "sent")))
            .group_by(AppealRow.claim_id)
            .subquery()
        )
        return balance, holds, follow, due

    async def work_rows(
        self, tenant_id: UUID, where: WorkFilter, *, today: date, limit: int, offset: int
    ) -> tuple[builtins.list[WorkRow], int]:
        balance, holds, follow, due = self._facts(tenant_id)
        since = func.coalesce(ClaimRow.status_changed_at, ClaimRow.created_at)
        query = (
            select(
                ClaimRow,
                func.coalesce(balance.c.balance, 0).label("balance"),
                holds.c.kinds,
                follow.c.follow_up_on,
                due.c.due_on,
                AssignmentRow.assigned_to,
                balance.c.contractual,
                balance.c.answered,
            )
            .outerjoin(balance, balance.c.claim_id == ClaimRow.id)
            .outerjoin(holds, holds.c.claim_id == ClaimRow.id)
            .outerjoin(follow, follow.c.claim_id == ClaimRow.id)
            .outerjoin(due, due.c.claim_id == ClaimRow.id)
            .outerjoin(AssignmentRow, AssignmentRow.claim_id == ClaimRow.id)
            .where(ClaimRow.tenant_id == tenant_id, ClaimRow.status.in_(sorted(WORKED)))
        )
        if where.bucket is not None:
            query = query.where(
                self._in_bucket(where.bucket, today, holds.c.kinds, follow.c.follow_up_on)
            )
        if where.assigned_to is not None:
            query = query.where(AssignmentRow.assigned_to == where.assigned_to)
        if where.unassigned:
            query = query.where(AssignmentRow.assigned_to.is_(None))
        if where.payer_id:
            query = query.where(ClaimRow.payer_id == where.payer_id)
        if where.contact_id is not None:
            query = query.where(ClaimRow.contact_id == where.contact_id)
        if where.older_than_days > 0:
            query = query.where(
                cast(since, SqlDate) <= today - timedelta(days=where.older_than_days)
            )
        if where.lop:
            query = query.where(
                exists().where(
                    ClaimDetailsRow.claim_id == ClaimRow.id,
                    ClaimDetailsRow.tenant_id == tenant_id,
                    ClaimDetailsRow.lop.is_(True),
                )
            )
        total = await self._session.scalar(select(func.count()).select_from(query.subquery()))
        result = await self._session.execute(
            query.order_by(since, ClaimRow.number).limit(limit).offset(offset)
        )
        rows: list[WorkRow] = []
        for (
            claim,
            owed,
            kinds,
            follow_up_on,
            due_on,
            assigned_to,
            written,
            answered,
        ) in result.all():
            rows.append(
                WorkRow(
                    claim_id=claim.id,
                    number=claim.number,
                    contact_id=claim.contact_id,
                    payer_id=claim.payer_id,
                    status=_claim_status(claim.status),
                    total_cents=claim.total_cents,
                    balance_cents=int(owed or 0),
                    currency=claim.currency,
                    status_changed_at=claim.status_changed_at or claim.created_at,
                    assigned_to=assigned_to,
                    holds=tuple(sorted(_hold_kind(k) for k in (kinds or []))),
                    follow_up_on=follow_up_on,
                    appeal_due_on=due_on,
                    order_id=claim.order_id,
                    policy_id=claim.policy_id,
                    billing_branch_id=claim.billing_branch_id,
                    level=claim.level,
                    allowed_cents=claim.total_cents + int(written or 0) if answered else None,
                )
            )
        return rows, int(total or 0)

    def _in_bucket(
        self, bucket: Bucket, today: date, kinds: Any, follow_up_on: Any
    ) -> ColumnElement[bool]:
        if bucket == "held":
            return kinds.is_not(None)
        if bucket == "follow_up":
            return and_(follow_up_on.is_not(None), follow_up_on <= today)
        if bucket == "unassigned":
            return AssignmentRow.assigned_to.is_(None)
        return ClaimRow.status.in_(sorted(BUCKET_STATUSES[bucket]))

    async def buckets(
        self, tenant_id: UUID, *, today: date, assigned_to: UUID | None
    ) -> builtins.list[BucketCount]:
        balance, holds, follow, _due = self._facts(tenant_id)
        owed = func.coalesce(balance.c.balance, 0)
        columns: list[Any] = []
        for bucket in BUCKETS:
            test = self._in_bucket(bucket, today, holds.c.kinds, follow.c.follow_up_on)
            columns.append(func.count().filter(test))
            columns.append(func.coalesce(func.sum(owed).filter(test), 0))
        query = (
            select(*columns)
            .select_from(ClaimRow)
            .outerjoin(balance, balance.c.claim_id == ClaimRow.id)
            .outerjoin(holds, holds.c.claim_id == ClaimRow.id)
            .outerjoin(follow, follow.c.claim_id == ClaimRow.id)
            .outerjoin(AssignmentRow, AssignmentRow.claim_id == ClaimRow.id)
            .where(ClaimRow.tenant_id == tenant_id, ClaimRow.status.in_(sorted(WORKED)))
        )
        if assigned_to is not None:
            query = query.where(AssignmentRow.assigned_to == assigned_to)
        values = (await self._session.execute(query)).one()
        return [
            BucketCount(bucket, int(values[2 * i] or 0), int(values[2 * i + 1] or 0))
            for i, bucket in enumerate(BUCKETS)
        ]

    # ---- write-offs ----------------------------------------------------------------------

    async def write_off_candidates(
        self, tenant_id: UUID, *, max_cents: int, older_than: date, today: date, limit: int
    ) -> builtins.list[WriteOffCandidate]:
        waiting = (
            select(WriteOffItemRow.claim_id, WriteOffItemRow.charge_id)
            .join(WriteOffBatchRow, WriteOffBatchRow.id == WriteOffItemRow.batch_id)
            .where(WriteOffItemRow.tenant_id == tenant_id, WriteOffBatchRow.status == "proposed")
            .subquery()
        )
        claim_owed = func.sum(LedgerEntryRow.amount_cents)
        since = cast(func.coalesce(ClaimRow.status_changed_at, ClaimRow.created_at), SqlDate)
        claims = await self._session.execute(
            select(ClaimRow, claim_owed, since)
            .join(LedgerEntryRow, LedgerEntryRow.claim_id == ClaimRow.id)
            .where(
                ClaimRow.tenant_id == tenant_id,
                ClaimRow.status.in_(_PAYER_OWES),
                LedgerEntryRow.party == "insurance",
                since <= older_than,
                not_(exists().where(waiting.c.claim_id == ClaimRow.id)),
            )
            .group_by(ClaimRow.id)
            .having(and_(claim_owed > 0, claim_owed <= max_cents))
            .order_by(since)
            .limit(limit)
        )
        claim_rows = claims.all()
        claim_ids = [claim.id for claim, _owed, _day in claim_rows]
        claim_money = await self._money_of("claim", claim_ids)
        first_days: dict[UUID, date] = {}
        assigned: dict[UUID, UUID] = {}
        if claim_ids:
            for claim_id, first in await self._session.execute(
                select(ClaimLineRow.claim_id, func.min(ClaimLineRow.service_from))
                .where(ClaimLineRow.tenant_id == tenant_id, ClaimLineRow.claim_id.in_(claim_ids))
                .group_by(ClaimLineRow.claim_id)
            ):
                first_days[claim_id] = first
            for claim_id, person in await self._session.execute(
                select(AssignmentRow.claim_id, AssignmentRow.assigned_to).where(
                    AssignmentRow.tenant_id == tenant_id, AssignmentRow.claim_id.in_(claim_ids)
                )
            ):
                assigned[claim_id] = person
        found: list[WriteOffCandidate] = []
        for claim, owed, day in claim_rows:
            paid, written, adjustments = claim_money.get(claim.id, (0, 0, ()))
            found.append(
                WriteOffCandidate(
                    contact_id=claim.contact_id,
                    owed_cents=int(owed),
                    age_days=(today - day).days,
                    claim_id=claim.id,
                    claim_number=claim.number,
                    payer_id=claim.payer_id,
                    status=claim.status,
                    policy_id=claim.policy_id,
                    charge_cents=claim.total_cents,
                    allowed_cents=claim.total_cents - written if paid or written else None,
                    paid_cents=paid,
                    service_from=first_days.get(claim.id),
                    branch_id=claim.billing_branch_id,
                    prescriber_name=claim.prescriber_name,
                    assigned_to=assigned.get(claim.id),
                    adjustments=adjustments,
                )
            )
        patient_owed = func.sum(LedgerEntryRow.amount_cents)
        charges = await self._session.execute(
            select(ChargeRow, patient_owed)
            .join(LedgerEntryRow, LedgerEntryRow.charge_id == ChargeRow.id)
            .where(
                ChargeRow.tenant_id == tenant_id,
                ChargeRow.status != "void",
                LedgerEntryRow.party == "patient",
                ChargeRow.service_from <= older_than,
                not_(exists().where(waiting.c.charge_id == ChargeRow.id)),
            )
            .group_by(ChargeRow.id)
            .having(and_(patient_owed > 0, patient_owed <= max_cents))
            .order_by(ChargeRow.service_from)
            .limit(max(0, limit - len(found)))
        )
        charge_rows = charges.all()
        charge_money = await self._money_of("charge", [charge.id for charge, _owed in charge_rows])
        for charge, owed in charge_rows:
            paid, _written, adjustments = charge_money.get(charge.id, (0, 0, ()))
            found.append(
                WriteOffCandidate(
                    contact_id=charge.contact_id,
                    owed_cents=int(owed),
                    age_days=(today - charge.service_from).days,
                    charge_id=charge.id,
                    code=charge.code,
                    status=charge.status,
                    charge_cents=charge.amount_cents,
                    allowed_cents=charge.allowed_cents,
                    paid_cents=paid,
                    service_from=charge.service_from,
                    adjustments=adjustments,
                )
            )
        return found

    async def _money_of(
        self, by: str, ids: builtins.list[UUID]
    ) -> dict[UUID, tuple[int, int, tuple[tuple[str, int], ...]]]:
        """For each claim (or charge): what was paid on it, what the payer wrote down by
        contract, and each adjustment reason with what it wrote off."""
        if not ids:
            return {}
        key = LedgerEntryRow.claim_id if by == "claim" else LedgerEntryRow.charge_id
        paid_kinds = ("payer_payment", "takeback") if by == "claim" else ("patient_payment",)
        rows = await self._session.execute(
            select(
                key,
                LedgerEntryRow.kind,
                LedgerEntryRow.group_code,
                LedgerEntryRow.reason_code,
                func.sum(LedgerEntryRow.amount_cents),
            )
            .where(key.in_(ids))
            .group_by(
                key, LedgerEntryRow.kind, LedgerEntryRow.group_code, LedgerEntryRow.reason_code
            )
        )
        money: dict[UUID, tuple[int, int, dict[str, int]]] = {}
        for owner, kind, group, reason, amount in rows.all():
            if owner is None:
                continue
            paid, written, codes = money.get(owner, (0, 0, {}))
            cents = int(amount or 0)
            if kind in paid_kinds:
                paid -= cents
            if kind == "contractual":
                written -= cents
            if reason and kind not in paid_kinds:
                code = f"{group}-{reason}" if group else str(reason)
                codes[code] = codes.get(code, 0) - cents
            money[owner] = (paid, written, codes)
        return {
            owner: (paid, written, tuple(sorted(codes.items())))
            for owner, (paid, written, codes) in money.items()
        }

    async def add_batch(self, batch: WriteOffBatch) -> None:
        self._session.add(
            WriteOffBatchRow(
                id=batch.id,
                tenant_id=batch.tenant_id,
                number=batch.number,
                status=batch.status,
                reason=batch.reason,
                proposed_at=batch.proposed_at,
                proposed_by=batch.proposed_by,
                decided_at=batch.decided_at,
                decided_by=batch.decided_by,
                decision_note=batch.decision_note,
                currency=batch.currency,
            )
        )
        await self._session.flush()
        self._session.add_all(
            WriteOffItemRow(
                id=item.id,
                tenant_id=batch.tenant_id,
                batch_id=batch.id,
                number=number,
                contact_id=item.contact_id,
                claim_id=item.claim_id,
                charge_id=item.charge_id,
                amount_cents=item.amount_cents,
                posted_cents=item.posted_cents,
                message=item.message,
            )
            for number, item in enumerate(batch.items, start=1)
        )
        await self._session.flush()

    async def save_batch(self, batch: WriteOffBatch) -> None:
        await self._session.execute(
            update(WriteOffBatchRow)
            .where(WriteOffBatchRow.tenant_id == batch.tenant_id, WriteOffBatchRow.id == batch.id)
            .values(
                status=batch.status,
                decided_at=batch.decided_at,
                decided_by=batch.decided_by,
                decision_note=batch.decision_note,
            )
        )
        for item in batch.items:
            await self._session.execute(
                update(WriteOffItemRow)
                .where(WriteOffItemRow.id == item.id, WriteOffItemRow.batch_id == batch.id)
                .values(posted_cents=item.posted_cents, message=item.message)
            )

    async def _batch(self, row: WriteOffBatchRow) -> WriteOffBatch:
        items = await self._session.scalars(
            select(WriteOffItemRow)
            .where(WriteOffItemRow.batch_id == row.id)
            .order_by(WriteOffItemRow.number)
            .execution_options(populate_existing=True)
        )
        return WriteOffBatch(
            id=row.id,
            tenant_id=row.tenant_id,
            number=row.number,
            status=_batch_status(row.status),
            reason=row.reason,
            proposed_at=row.proposed_at,
            proposed_by=row.proposed_by,
            items=tuple(
                WriteOffItem(
                    id=item.id,
                    batch_id=item.batch_id,
                    contact_id=item.contact_id,
                    amount_cents=item.amount_cents,
                    claim_id=item.claim_id,
                    charge_id=item.charge_id,
                    posted_cents=item.posted_cents,
                    message=item.message,
                )
                for item in items
            ),
            decided_at=row.decided_at,
            decided_by=row.decided_by,
            decision_note=row.decision_note,
            currency=row.currency,
        )

    async def lock_batch(self, tenant_id: UUID, batch_id: UUID) -> WriteOffBatch | None:
        row = await self._session.scalar(
            select(WriteOffBatchRow)
            .where(WriteOffBatchRow.tenant_id == tenant_id, WriteOffBatchRow.id == batch_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return await self._batch(row) if row is not None else None

    async def batches(
        self, tenant_id: UUID, *, status: str | None, limit: int, offset: int
    ) -> tuple[builtins.list[WriteOffBatch], int]:
        query = select(WriteOffBatchRow).where(WriteOffBatchRow.tenant_id == tenant_id)
        if status is not None:
            query = query.where(WriteOffBatchRow.status == status)
        total = await self._session.scalar(select(func.count()).select_from(query.subquery()))
        rows = list(
            await self._session.scalars(
                query.order_by(WriteOffBatchRow.proposed_at.desc())
                .limit(limit)
                .offset(offset)
                .execution_options(populate_existing=True)
            )
        )
        return [await self._batch(row) for row in rows], int(total or 0)

    async def next_number(self, tenant_id: UUID, series: str) -> str:
        return await _next_number(self._session, tenant_id, series)

    # ---- forms ---------------------------------------------------------------------------

    async def add_print(self, printed: ClaimPrint) -> None:
        self._session.add(
            ClaimPrintRow(
                id=printed.id,
                tenant_id=printed.tenant_id,
                claim_id=printed.claim_id,
                form=printed.form,
                number=printed.number,
                printed_at=printed.printed_at,
                data_only=printed.data_only,
                pages=printed.pages,
                printed_by=printed.printed_by,
                document_id=printed.document_id,
                reason=printed.reason,
            )
        )
        await self._session.flush()

    async def prints(self, tenant_id: UUID, claim_id: UUID) -> builtins.list[ClaimPrint]:
        rows = await self._session.scalars(
            select(ClaimPrintRow)
            .where(ClaimPrintRow.tenant_id == tenant_id, ClaimPrintRow.claim_id == claim_id)
            .order_by(ClaimPrintRow.number.desc())
        )
        return [_print(row) for row in rows]

    async def payer_forms(self, tenant_id: UUID) -> builtins.list[PayerForm]:
        rows = await self._session.scalars(
            select(PayerFormRow)
            .where(PayerFormRow.tenant_id == tenant_id)
            .order_by(PayerFormRow.payer_id)
            .execution_options(populate_existing=True)
        )
        return [_payer_form(row) for row in rows]

    async def payer_form(self, tenant_id: UUID, payer_id: str) -> PayerForm | None:
        row = await self._session.scalar(
            select(PayerFormRow)
            .where(PayerFormRow.tenant_id == tenant_id, PayerFormRow.payer_id == payer_id)
            .execution_options(populate_existing=True)
        )
        return _payer_form(row) if row is not None else None

    async def save_payer_form(self, form: PayerForm) -> None:
        values = {
            "tenant_id": form.tenant_id,
            "payer_id": form.payer_id,
            "form": form.form,
            "type_of_bill": form.type_of_bill,
            "edi_payer_id": form.edi_payer_id,
            "filing_code": form.filing_code,
            "updated_at": form.updated_at,
            "updated_by": form.updated_by,
        }
        await self._session.execute(
            insert(PayerFormRow)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["tenant_id", "payer_id"],
                set_={k: v for k, v in values.items() if k not in ("tenant_id", "payer_id")},
            )
        )

    async def remove_payer_form(self, tenant_id: UUID, payer_id: str) -> None:
        await self._session.execute(
            delete(PayerFormRow).where(
                PayerFormRow.tenant_id == tenant_id, PayerFormRow.payer_id == payer_id
            )
        )

    # ---- settings ------------------------------------------------------------------------

    async def work_settings(self, tenant_id: UUID) -> WorkSettings | None:
        row = await self._session.scalar(
            select(WorkSettingsRow)
            .where(WorkSettingsRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        if row is None:
            return None
        return WorkSettings(
            tenant_id=row.tenant_id,
            updated_at=row.updated_at,
            small_balance_cents=row.small_balance_cents,
            small_balance_days=row.small_balance_days,
            print_offset_x=row.print_offset_x,
            print_offset_y=row.print_offset_y,
            reminders_on=row.reminders_on,
            reminder_days=tuple(row.reminder_days),
            reminder_minimum_cents=row.reminder_minimum_cents,
            updated_by=row.updated_by,
        )

    async def save_work_settings(self, settings: WorkSettings) -> None:
        values = {
            "tenant_id": settings.tenant_id,
            "small_balance_cents": settings.small_balance_cents,
            "small_balance_days": settings.small_balance_days,
            "print_offset_x": settings.print_offset_x,
            "print_offset_y": settings.print_offset_y,
            "reminders_on": settings.reminders_on,
            "reminder_days": list(settings.reminder_days),
            "reminder_minimum_cents": settings.reminder_minimum_cents,
            "updated_at": settings.updated_at,
            "updated_by": settings.updated_by,
        }
        await self._session.execute(
            insert(WorkSettingsRow)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["tenant_id"],
                set_={k: v for k, v in values.items() if k != "tenant_id"},
            )
        )


# ---- statements ------------------------------------------------------------------------


def _cycle(row: StatementCycleRow) -> StatementCycle:
    return StatementCycle(
        id=row.id,
        tenant_id=row.tenant_id,
        name=row.name,
        day_of_month=row.day_of_month,
        minimum_cents=row.minimum_cents,
        max_statements=row.max_statements,
        due_in_days=row.due_in_days,
        message=row.message,
        disclaimer=row.disclaimer,
        active=row.active,
        created_at=row.created_at,
        updated_at=row.updated_at,
        updated_by=row.updated_by,
    )


def _run(row: StatementRunRow) -> StatementRun:
    return StatementRun(
        id=row.id,
        tenant_id=row.tenant_id,
        cycle_id=row.cycle_id,
        run_on=row.run_on,
        status="sent" if row.status == "sent" else "prepared",
        created_at=row.created_at,
        statements=row.statements,
        total_cents=row.total_cents,
        skipped=row.skipped,
        prepared_by=row.prepared_by,
        by_module=row.by_module,
        sent_at=row.sent_at,
        sent_by=row.sent_by,
        emailed=row.emailed,
        print_document_id=row.print_document_id,
    )


def _run_values(run: StatementRun) -> dict[str, Any]:
    return {
        "status": run.status,
        "statements": run.statements,
        "total_cents": run.total_cents,
        "skipped": run.skipped,
        "sent_at": run.sent_at,
        "sent_by": run.sent_by,
        "emailed": run.emailed,
        "print_document_id": run.print_document_id,
    }


def _detail(row: StatementDetailRow) -> StatementDetail:
    return StatementDetail(
        invoice_id=row.invoice_id,
        tenant_id=row.tenant_id,
        contact_id=row.contact_id,
        aging=Aging(tuple(int(x) for x in row.aging)),
        sequence=row.sequence,
        run_id=row.run_id,
        cycle_id=row.cycle_id,
        message=row.message,
        disclaimer=row.disclaimer,
        insurance_cents=row.insurance_cents,
    )


def _facility_status(value: str) -> FacilityStatus:
    return "paid" if value == "paid" else "void" if value == "void" else "open"


def _reminder_status(value: str) -> ReminderStatus:
    return "blocked" if value == "blocked" else "no_address" if value == "no_address" else "sent"


class SqlStatementStore:
    """Billing's `StatementStore`."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session
        self._payments = SqlPaymentStore(session)

    # ---- cycles and runs -----------------------------------------------------------------

    async def cycles(self, tenant_id: UUID) -> builtins.list[StatementCycle]:
        rows = await self._session.scalars(
            select(StatementCycleRow)
            .where(StatementCycleRow.tenant_id == tenant_id)
            .order_by(StatementCycleRow.day_of_month, StatementCycleRow.name)
            .execution_options(populate_existing=True)
        )
        return [_cycle(row) for row in rows]

    async def get_cycle(self, tenant_id: UUID, cycle_id: UUID) -> StatementCycle | None:
        row = await self._session.scalar(
            select(StatementCycleRow)
            .where(StatementCycleRow.tenant_id == tenant_id, StatementCycleRow.id == cycle_id)
            .execution_options(populate_existing=True)
        )
        return _cycle(row) if row is not None else None

    async def save_cycle(self, cycle: StatementCycle) -> None:
        values = {
            "id": cycle.id,
            "tenant_id": cycle.tenant_id,
            "name": cycle.name,
            "day_of_month": cycle.day_of_month,
            "minimum_cents": cycle.minimum_cents,
            "max_statements": cycle.max_statements,
            "due_in_days": cycle.due_in_days,
            "message": cycle.message,
            "disclaimer": cycle.disclaimer,
            "active": cycle.active,
            "created_at": cycle.created_at,
            "updated_at": cycle.updated_at,
            "updated_by": cycle.updated_by,
        }
        await self._session.execute(
            insert(StatementCycleRow)
            .values(**values)
            .on_conflict_do_update(
                index_elements=["id"],
                set_={
                    k: v for k, v in values.items() if k not in ("id", "tenant_id", "created_at")
                },
                where=StatementCycleRow.tenant_id == cycle.tenant_id,
            )
        )

    async def add_run(self, run: StatementRun) -> None:
        self._session.add(
            StatementRunRow(
                id=run.id,
                tenant_id=run.tenant_id,
                cycle_id=run.cycle_id,
                run_on=run.run_on,
                created_at=run.created_at,
                prepared_by=run.prepared_by,
                by_module=run.by_module,
                **_run_values(run),
            )
        )
        await self._session.flush()

    async def run_on(self, tenant_id: UUID, cycle_id: UUID, day: date) -> StatementRun | None:
        row = await self._session.scalar(
            select(StatementRunRow)
            .where(
                StatementRunRow.tenant_id == tenant_id,
                StatementRunRow.cycle_id == cycle_id,
                StatementRunRow.run_on == day,
            )
            .execution_options(populate_existing=True)
        )
        return _run(row) if row is not None else None

    async def lock_run(self, tenant_id: UUID, run_id: UUID) -> StatementRun | None:
        row = await self._session.scalar(
            select(StatementRunRow)
            .where(StatementRunRow.tenant_id == tenant_id, StatementRunRow.id == run_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return _run(row) if row is not None else None

    async def save_run(self, run: StatementRun) -> None:
        await self._session.execute(
            update(StatementRunRow)
            .where(StatementRunRow.tenant_id == run.tenant_id, StatementRunRow.id == run.id)
            .values(**_run_values(run))
        )

    async def runs(
        self, tenant_id: UUID, *, limit: int, offset: int
    ) -> tuple[builtins.list[StatementRun], int]:
        query = select(StatementRunRow).where(StatementRunRow.tenant_id == tenant_id)
        total = await self._session.scalar(select(func.count()).select_from(query.subquery()))
        rows = await self._session.scalars(
            query.order_by(StatementRunRow.run_on.desc(), StatementRunRow.created_at.desc())
            .limit(limit)
            .offset(offset)
            .execution_options(populate_existing=True)
        )
        return [_run(row) for row in rows], int(total or 0)

    async def add_detail(self, detail: StatementDetail) -> None:
        self._session.add(
            StatementDetailRow(
                invoice_id=detail.invoice_id,
                tenant_id=detail.tenant_id,
                contact_id=detail.contact_id,
                aging=list(detail.aging.buckets),
                sequence=detail.sequence,
                run_id=detail.run_id,
                cycle_id=detail.cycle_id,
                message=detail.message,
                disclaimer=detail.disclaimer,
                insurance_cents=detail.insurance_cents,
            )
        )
        await self._session.flush()

    async def detail(self, tenant_id: UUID, invoice_id: UUID) -> StatementDetail | None:
        row = await self._session.scalar(
            select(StatementDetailRow).where(
                StatementDetailRow.tenant_id == tenant_id,
                StatementDetailRow.invoice_id == invoice_id,
            )
        )
        return _detail(row) if row is not None else None

    async def details_of_run(self, tenant_id: UUID, run_id: UUID) -> builtins.list[StatementDetail]:
        rows = await self._session.scalars(
            select(StatementDetailRow)
            .where(StatementDetailRow.tenant_id == tenant_id, StatementDetailRow.run_id == run_id)
            .order_by(StatementDetailRow.contact_id)
        )
        return [_detail(row) for row in rows]

    async def last_details(
        self, tenant_id: UUID, contact_id: UUID, cycle_id: UUID
    ) -> builtins.list[StatementDetail]:
        rows = await self._session.scalars(
            select(StatementDetailRow)
            .join(InvoiceRow, InvoiceRow.id == StatementDetailRow.invoice_id)
            .where(
                StatementDetailRow.tenant_id == tenant_id,
                StatementDetailRow.contact_id == contact_id,
                StatementDetailRow.cycle_id == cycle_id,
            )
            .order_by(InvoiceRow.created_at.desc())
            .limit(30)
        )
        return [_detail(row) for row in rows]

    async def add_print(self, printed: StatementPrint) -> None:
        self._session.add(
            StatementPrintRow(
                id=printed.id,
                tenant_id=printed.tenant_id,
                invoice_id=printed.invoice_id,
                contact_id=printed.contact_id,
                printed_at=printed.printed_at,
                document_id=printed.document_id,
                printed_by=printed.printed_by,
                run_id=printed.run_id,
            )
        )
        await self._session.flush()

    async def prints(
        self, tenant_id: UUID, *, contact_id: UUID | None, limit: int, offset: int
    ) -> tuple[builtins.list[StatementPrint], int]:
        query = select(StatementPrintRow).where(StatementPrintRow.tenant_id == tenant_id)
        if contact_id is not None:
            query = query.where(StatementPrintRow.contact_id == contact_id)
        total = await self._session.scalar(select(func.count()).select_from(query.subquery()))
        rows = await self._session.scalars(
            query.order_by(StatementPrintRow.printed_at.desc()).limit(limit).offset(offset)
        )
        return [
            StatementPrint(
                id=row.id,
                tenant_id=row.tenant_id,
                invoice_id=row.invoice_id,
                contact_id=row.contact_id,
                printed_at=row.printed_at,
                document_id=row.document_id,
                printed_by=row.printed_by,
                run_id=row.run_id,
            )
            for row in rows
        ], int(total or 0)

    async def patient_balances(self, tenant_id: UUID) -> builtins.list[tuple[UUID, int]]:
        owed = func.sum(LedgerEntryRow.amount_cents)
        result = await self._session.execute(
            select(LedgerEntryRow.contact_id, owed)
            .where(LedgerEntryRow.tenant_id == tenant_id, LedgerEntryRow.party == "patient")
            .group_by(LedgerEntryRow.contact_id)
            .having(owed > 0)
            .order_by(LedgerEntryRow.contact_id)
        )
        return [(contact_id, int(cents)) for contact_id, cents in result.all()]

    async def last_patient_payment(self, tenant_id: UUID, contact_id: UUID) -> datetime | None:
        return await self._session.scalar(
            select(func.max(LedgerEntryRow.at)).where(
                LedgerEntryRow.tenant_id == tenant_id,
                LedgerEntryRow.contact_id == contact_id,
                or_(
                    LedgerEntryRow.kind == "patient_payment",
                    and_(
                        LedgerEntryRow.kind == "facility_payment",
                        LedgerEntryRow.party == "facility",
                    ),
                ),
            )
        )

    async def open_statements(self, tenant_id: UUID) -> builtins.list[Invoice]:
        ids = await self._session.scalars(
            select(InvoiceRow.id)
            .where(
                InvoiceRow.tenant_id == tenant_id,
                InvoiceRow.kind == "statement",
                InvoiceRow.status == "open",
            )
            .order_by(InvoiceRow.issued_on, InvoiceRow.number)
        )
        found: list[Invoice] = []
        for invoice_id in list(ids):
            invoice = await self._payments.get_invoice(tenant_id, invoice_id)
            if invoice is not None:
                found.append(invoice)
        return found

    # ---- facility invoices ---------------------------------------------------------------

    async def _facility(self, row: FacilityInvoiceRow) -> FacilityInvoice:
        lines = await self._session.scalars(
            select(FacilityLineRow)
            .where(FacilityLineRow.invoice_id == row.id)
            .order_by(FacilityLineRow.number)
            .execution_options(populate_existing=True)
        )
        return FacilityInvoice(
            id=row.id,
            tenant_id=row.tenant_id,
            number=row.number,
            facility_id=row.facility_id,
            facility_name=row.facility_name,
            issued_on=row.issued_on,
            due_on=row.due_on,
            status=_facility_status(row.status),
            created_at=row.created_at,
            lines=tuple(
                FacilityLine(
                    number=line.number,
                    charge_id=line.charge_id,
                    contact_id=line.contact_id,
                    description=line.description,
                    amount_cents=line.amount_cents,
                    from_party="insurance" if line.from_party == "insurance" else "patient",
                    paid_cents=line.paid_cents,
                )
                for line in lines
            ),
            currency=row.currency,
            document_id=row.document_id,
            note=row.note,
            by_user=row.by_user,
            void_reason=row.void_reason,
        )

    async def add_facility_invoice(self, invoice: FacilityInvoice) -> None:
        self._session.add(
            FacilityInvoiceRow(
                id=invoice.id,
                tenant_id=invoice.tenant_id,
                number=invoice.number,
                facility_id=invoice.facility_id,
                facility_name=invoice.facility_name,
                issued_on=invoice.issued_on,
                due_on=invoice.due_on,
                status=invoice.status,
                created_at=invoice.created_at,
                currency=invoice.currency,
                document_id=invoice.document_id,
                note=invoice.note,
                by_user=invoice.by_user,
                void_reason=invoice.void_reason,
            )
        )
        await self._session.flush()
        self._session.add_all(
            FacilityLineRow(
                invoice_id=invoice.id,
                number=line.number,
                tenant_id=invoice.tenant_id,
                charge_id=line.charge_id,
                contact_id=line.contact_id,
                description=line.description,
                amount_cents=line.amount_cents,
                from_party=line.from_party,
                paid_cents=line.paid_cents,
            )
            for line in invoice.lines
        )
        await self._session.flush()

    async def lock_facility_invoice(
        self, tenant_id: UUID, invoice_id: UUID
    ) -> FacilityInvoice | None:
        row = await self._session.scalar(
            select(FacilityInvoiceRow)
            .where(FacilityInvoiceRow.tenant_id == tenant_id, FacilityInvoiceRow.id == invoice_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return await self._facility(row) if row is not None else None

    async def get_facility_invoice(
        self, tenant_id: UUID, invoice_id: UUID
    ) -> FacilityInvoice | None:
        row = await self._session.scalar(
            select(FacilityInvoiceRow)
            .where(FacilityInvoiceRow.tenant_id == tenant_id, FacilityInvoiceRow.id == invoice_id)
            .execution_options(populate_existing=True)
        )
        return await self._facility(row) if row is not None else None

    async def save_facility_invoice(self, invoice: FacilityInvoice) -> None:
        await self._session.execute(
            update(FacilityInvoiceRow)
            .where(
                FacilityInvoiceRow.tenant_id == invoice.tenant_id,
                FacilityInvoiceRow.id == invoice.id,
            )
            .values(
                status=invoice.status,
                document_id=invoice.document_id,
                void_reason=invoice.void_reason,
            )
        )
        for line in invoice.lines:
            await self._session.execute(
                update(FacilityLineRow)
                .where(
                    FacilityLineRow.invoice_id == invoice.id,
                    FacilityLineRow.number == line.number,
                )
                .values(paid_cents=line.paid_cents)
            )

    async def facility_invoices(
        self,
        tenant_id: UUID,
        *,
        facility_id: UUID | None,
        limit: int,
        offset: int,
        contact_id: UUID | None = None,
        status: str | None = None,
    ) -> tuple[builtins.list[FacilityInvoice], int]:
        query = select(FacilityInvoiceRow).where(FacilityInvoiceRow.tenant_id == tenant_id)
        if facility_id is not None:
            query = query.where(FacilityInvoiceRow.facility_id == facility_id)
        if status:
            query = query.where(FacilityInvoiceRow.status == status)
        if contact_id is not None:
            query = query.where(
                FacilityInvoiceRow.id.in_(
                    select(FacilityLineRow.invoice_id).where(
                        FacilityLineRow.tenant_id == tenant_id,
                        FacilityLineRow.contact_id == contact_id,
                    )
                )
            )
        total = await self._session.scalar(select(func.count()).select_from(query.subquery()))
        rows = list(
            await self._session.scalars(
                query.order_by(FacilityInvoiceRow.created_at.desc())
                .limit(limit)
                .offset(offset)
                .execution_options(populate_existing=True)
            )
        )
        return [await self._facility(row) for row in rows], int(total or 0)

    async def add_facility_payment(self, payment: FacilityPayment) -> None:
        self._session.add(
            FacilityPaymentRow(
                id=payment.id,
                tenant_id=payment.tenant_id,
                invoice_id=payment.invoice_id,
                amount_cents=payment.amount_cents,
                reference=payment.reference,
                received_on=payment.received_on,
                created_at=payment.created_at,
                by_user=payment.by_user,
            )
        )
        await self._session.flush()

    async def facility_payments(
        self, tenant_id: UUID, invoice_id: UUID
    ) -> builtins.list[FacilityPayment]:
        rows = await self._session.scalars(
            select(FacilityPaymentRow)
            .where(
                FacilityPaymentRow.tenant_id == tenant_id,
                FacilityPaymentRow.invoice_id == invoice_id,
            )
            .order_by(FacilityPaymentRow.created_at)
        )
        return [
            FacilityPayment(
                id=row.id,
                tenant_id=row.tenant_id,
                invoice_id=row.invoice_id,
                amount_cents=row.amount_cents,
                reference=row.reference,
                received_on=row.received_on,
                created_at=row.created_at,
                by_user=row.by_user,
            )
            for row in rows
        ]

    # ---- reminders -----------------------------------------------------------------------

    async def add_reminder(self, reminder: BalanceReminder) -> None:
        self._session.add(
            BalanceReminderRow(
                id=reminder.id,
                tenant_id=reminder.tenant_id,
                invoice_id=reminder.invoice_id,
                contact_id=reminder.contact_id,
                day=reminder.day,
                status=reminder.status,
                sent_at=reminder.sent_at,
                owed_cents=reminder.owed_cents,
                message_id=reminder.message_id,
            )
        )
        await self._session.flush()

    async def reminders(
        self,
        tenant_id: UUID,
        *,
        invoice_id: UUID | None = None,
        contact_id: UUID | None = None,
        limit: int = 200,
    ) -> builtins.list[BalanceReminder]:
        query = select(BalanceReminderRow).where(BalanceReminderRow.tenant_id == tenant_id)
        if invoice_id is not None:
            query = query.where(BalanceReminderRow.invoice_id == invoice_id)
        if contact_id is not None:
            query = query.where(BalanceReminderRow.contact_id == contact_id)
        rows = await self._session.scalars(
            query.order_by(BalanceReminderRow.sent_at.desc()).limit(limit)
        )
        return [
            BalanceReminder(
                id=row.id,
                tenant_id=row.tenant_id,
                invoice_id=row.invoice_id,
                contact_id=row.contact_id,
                day=row.day,
                status=_reminder_status(row.status),
                sent_at=row.sent_at,
                owed_cents=row.owed_cents,
                message_id=row.message_id,
            )
            for row in rows
        ]


__all__ = ["SqlClaimWorkStore", "SqlStatementStore"]
