"""Sending claims to the clearinghouse, its acknowledgements, and posting remittances.

The clearinghouse is reached only through the `Clearinghouse` port; with none connected
nothing is sent and nothing is fetched. A claim is sent only once a person with
`billing.claims.submit` released it; the job sends what was released, one batch per payer.
Status moves are made by `ClaimService`, the one place a claim's status is written.

A remittance is received once per reference and posted once per line, all in one
transaction with the ledger rows it writes. A payer payment typed from paper goes through
the same path, as a remittance of its own.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from functools import partial
from uuid import UUID, uuid4

from connect.integrations.ports import (
    ClaimAcknowledgement,
    Clearinghouse,
    OutgoingClaim,
    OutgoingClaimLine,
    OutsideSystemError,
    Remittance,
    RemittanceAdjustment,
    RemittanceClaim,
    RemittanceLine,
)
from connect.modules.billing.application.claims import ClaimService
from connect.modules.billing.application.ports import (
    ClaimLineNotes,
    ClaimStore,
    DetailsSource,
    HouseChooser,
    LineNotes,
    RemittanceStore,
    SendingFacts,
)
from connect.modules.billing.domain.claims import Claim, LedgerRow
from connect.modules.billing.domain.money import clean_cents, clean_currency
from connect.modules.billing.domain.pricing import clean_note
from connect.modules.billing.domain.remittance import (
    Acknowledgement,
    Adjustment,
    Batch,
    Deposit,
    ProviderAdjustment,
    RemittanceLineRecord,
    RemittanceRecord,
    RemittanceSource,
    RemittanceStatus,
    clean_adjustment_code,
    match_line,
    plan_line,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

MAX_PAGE = 200
REMITTANCE_RECORD = "billing_remittance"
UNMATCHED = "billing_remittance_unmatched"
"""The kind of "Needs you" item raised for a remittance line that matches no claim line."""
CURSOR = "remittances"


@dataclass(frozen=True, slots=True)
class RemittanceView:
    remittance: RemittanceRecord
    lines: tuple[RemittanceLineRecord, ...]
    provider_adjustments: tuple[ProviderAdjustment, ...] = ()

    @property
    def difference_cents(self) -> int:
        """The remittance's total less what its lines paid, after provider-level
        adjustments: zero when it balances."""
        paid = sum(x.paid_cents for x in self.lines)
        taken = sum(x.amount_cents for x in self.provider_adjustments)
        return self.remittance.total_cents - (paid - taken)


@dataclass(frozen=True, slots=True)
class ManualLine:
    claim_line_id: UUID
    paid_cents: int
    adjustments: tuple[Adjustment, ...] = ()


@dataclass(frozen=True, slots=True)
class DepositView:
    deposit: Deposit
    remittances: tuple[RemittanceRecord, ...]
    total_cents: int


class RemittanceService:
    def __init__(
        self,
        store: RemittanceStore,
        claim_store: ClaimStore,
        claims: ClaimService,
        *,
        clearinghouse: Clearinghouse | None = None,
        clearinghouse_name: str = "",
        sending: SendingFacts | None = None,
        chooser: HouseChooser | None = None,
        details: DetailsSource | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._claim_store = claim_store
        self._claims = claims
        self._house = clearinghouse
        self._house_name = clearinghouse_name
        self._sending = sending
        self._chooser = chooser
        self._details = details
        self._sent_files: Callable[[UUID, Batch, str], Awaitable[None]] | None = None
        self._now = now
        self._new_id = new_id

    @property
    def connected(self) -> bool:
        """Whether any clearinghouse may be in use: this environment's own, or one an
        organization chose (asked per organization by `house_for`)."""
        return self._house is not None or self._chooser is not None

    def keep_sent_files(self, keep: Callable[[UUID, Batch, str], Awaitable[None]]) -> None:
        """Where a file a clearinghouse sent for a batch is kept (claim files)."""
        self._sent_files = keep

    async def house_for(self, tenant_id: UUID) -> tuple[str, Clearinghouse | None]:
        """The organization's clearinghouse: its own choice, else this environment's."""
        if self._chooser is not None:
            return await self._chooser.house_for(tenant_id)
        return self._house_name, self._house

    # ---- sending -------------------------------------------------------------------------

    async def _outgoing(self, claim: Claim) -> OutgoingClaim:
        lines = await self._claim_store.lines(claim.tenant_id, claim.id)
        member = tax_id = ""
        payer_id = claim.payer_id
        if self._sending is not None:
            member = await self._sending.member_id(claim.tenant_id, claim.policy_id)
            tax_id = await self._sending.tax_id(claim.tenant_id, claim.billing_branch_id)
            if claim.payer_id:
                payer_id = await self._sending.claims_payer_id(claim.tenant_id, claim.payer_id)
        notes: dict[UUID, str] = {}
        if isinstance(self._details, LineNotes):
            charge_ids = [line.charge_id for line in lines]
            notes = await self._details.line_notes(claim.tenant_id, charge_ids)
        accepted: dict[UUID, str] = {}
        if isinstance(self._details, ClaimLineNotes):
            # A narrative a person accepted for a line (workstream 15); none: as before.
            accepted = await self._details.claim_line_notes(claim.tenant_id, claim.id)
        original = ""
        if claim.original_claim_id is not None:
            found = await self._claim_store.get_claim(claim.tenant_id, claim.original_claim_id)
            original = found.payer_claim_number if found else ""
        return OutgoingClaim(
            claim_number=claim.number,
            payer_id=payer_id,
            frequency=claim.frequency,
            billing_name=claim.billing_name,
            billing_npi=claim.billing_npi,
            billing_tax_id=tax_id,
            member_id=member,
            patient_reference=str(claim.contact_id),
            lines=tuple(
                OutgoingClaimLine(
                    number=line.number,
                    code=line.code,
                    units=line.units,
                    service_from=line.service_from,
                    service_to=line.service_to,
                    amount_cents=line.amount_cents,
                    modifiers=line.modifiers,
                    authorization_number=line.authorization_number,
                    diagnosis_pointers=line.diagnosis_pointers,
                    note=accepted.get(line.id) or notes.get(line.charge_id, ""),
                )
                for line in lines
            ),
            total_cents=claim.total_cents,
            currency=claim.currency,
            original_reference=original,
            diagnoses=claim.diagnoses,
            prescriber_npi=claim.prescriber_npi,
            level=claim.level,
            details=(
                await self._details.details(claim.tenant_id, claim)
                if self._details is not None
                else None
            ),
        )

    async def outgoing(self, claim: Claim) -> OutgoingClaim:
        """The claim as it goes to a payer, with its details: for a claim file."""
        return await self._outgoing(claim)

    async def send_released(self, tenant_id: UUID) -> int:
        """The job: every released claim, one batch per payer, through the clearinghouse.
        A batch the clearinghouse does not take is kept as failed and its claims stay
        released, to be sent on the next run. Returns how many claims were sent."""
        house_name, house = await self.house_for(tenant_id)
        if house is None:
            return 0
        found, _total = await self._claim_store.claims(
            tenant_id,
            status="ready",
            contact_id=None,
            order_id=None,
            payer_id=None,
            limit=5000,
            offset=0,
        )
        released = [
            c
            for c in found
            if c.queued_at is not None
            and not await self._claims.held(tenant_id, c.id)
            # The `route_enforced` switch: a claim routed paper, portal or invoice stays.
            and not await self._claims.route_stop(tenant_id, c.id)
        ]
        by_payer: dict[str, list[Claim]] = {}
        for claim in released:
            by_payer.setdefault(claim.payer_id, []).append(claim)
        sent = 0
        for _payer, group in sorted(by_payer.items()):
            number = await self._store.next_number(tenant_id, "BAT")
            outgoing = [await self._outgoing(c) for c in group]
            batch = Batch(
                id=self._new_id(),
                tenant_id=tenant_id,
                number=number,
                clearinghouse=house_name,
                status="sent",
                created_at=self._now(),
                claim_ids=tuple(c.id for c in group),
                total_cents=sum(c.total_cents for c in group),
            )
            try:
                receipt = await asyncio.to_thread(
                    partial(house.submit, account=str(tenant_id), reference=number, claims=outgoing)
                )
            except OutsideSystemError as error:
                await self._store.add_batch(
                    replace(batch, status="failed", message=str(error)[:300])
                )
                continue
            if not receipt.accepted:
                await self._store.add_batch(
                    replace(
                        batch,
                        status="failed",
                        reference=receipt.reference,
                        message=receipt.message[:300],
                    )
                )
                continue
            await self._store.add_batch(replace(batch, reference=receipt.reference))
            if receipt.sent_file and self._sent_files is not None:
                await self._sent_files(tenant_id, batch, receipt.sent_file)
            for claim in group:
                await self._claims.mark_sent(tenant_id, claim.id)
                sent += 1
        return sent

    async def take_acknowledgements(self, tenant_id: UUID) -> int:
        """The job: the clearinghouse's acknowledgements, each moving its claim to accepted
        or rejected. Returns how many were taken."""
        _name, house = await self.house_for(tenant_id)
        if house is None:
            return 0
        answers = await asyncio.to_thread(lambda: house.acknowledgements(account=str(tenant_id)))
        taken = 0
        for answer in answers:
            if await self.apply_acknowledgement(tenant_id, answer):
                taken += 1
        return taken

    async def apply_acknowledgement(self, tenant_id: UUID, answer: ClaimAcknowledgement) -> bool:
        """One acknowledgement kept and, for a claim still submitted, its status moved.
        False when the claim is not known."""
        claim = await self._claim_store.claim_by_number(tenant_id, answer.claim_number)
        if claim is None:
            return False
        known = await self._store.acks(tenant_id, claim.id)
        if any(
            a.state == answer.state
            and a.at == answer.at
            and a.payer_claim_number == answer.payer_claim_number
            for a in known
        ):
            # The same answer read again (a response file run twice): kept once.
            return True
        await self._store.add_ack(
            Acknowledgement(
                id=self._new_id(),
                tenant_id=tenant_id,
                claim_id=claim.id,
                state=answer.state,
                at=answer.at,
                payer_claim_number=answer.payer_claim_number,
                codes=tuple(answer.codes),
                message=answer.message[:500],
            )
        )
        if claim.status == "submitted":
            await self._claims.acknowledge(
                tenant_id,
                claim.id,
                answer.state,
                payer_claim_number=answer.payer_claim_number,
                message=answer.message or ", ".join(answer.codes),
            )
        return True

    async def fetch(self, tenant_id: UUID) -> int:
        """The job: remittances after the last one taken, each received and posted.
        Returns how many were posted."""
        _name, house = await self.house_for(tenant_id)
        if house is None:
            return 0
        after = await self._store.cursor(tenant_id, CURSOR)
        found = await asyncio.to_thread(
            lambda: house.remittances(account=str(tenant_id), after=after)
        )
        posted = 0
        for remittance in found:
            record = await self.receive(tenant_id, remittance, source="clearinghouse", by=None)
            if record.status == "received":
                await self.post(tenant_id, None, record.id)
                posted += 1
            await self._store.save_cursor(tenant_id, CURSOR, remittance.reference)
        return posted

    # ---- receiving -----------------------------------------------------------------------

    async def receive(
        self,
        tenant_id: UUID,
        remittance: Remittance,
        *,
        source: RemittanceSource,
        by: UUID | None,
        note: str = "",
        matched: dict[int, UUID] | None = None,
    ) -> RemittanceRecord:
        """Keep a remittance as it came, each line matched to a claim line. The same
        reference is kept once: the second time, the first is given back."""
        reference = " ".join(remittance.reference.split())
        if not reference:
            raise ValidationError("a remittance needs its reference (the check or EOB number)")
        known = await self._store.remittance_by_reference(tenant_id, source, reference)
        if known is not None:
            return known
        record = RemittanceRecord(
            id=self._new_id(),
            tenant_id=tenant_id,
            reference=reference[:80],
            source=source,
            payer_id=remittance.payer_id.strip()[:40],
            paid_on=remittance.paid_on,
            total_cents=remittance.total_cents,
            status="received",
            received_at=self._now(),
            currency=clean_currency(remittance.currency),
            trace_number=remittance.trace_number[:80],
            by_user=by,
            note=clean_note(note),
        )
        lines: list[RemittanceLineRecord] = []
        number = 0
        for paid in remittance.claims:
            claim = await self._claim_store.claim_by_number(tenant_id, paid.claim_number)
            candidates = (
                await self._claim_store.lines(tenant_id, claim.id) if claim is not None else []
            )
            taken: set[UUID] = set()
            for item in paid.lines:
                number += 1
                line = RemittanceLineRecord(
                    id=self._new_id(),
                    remittance_id=record.id,
                    number=number,
                    claim_number=paid.claim_number[:40],
                    kind=paid.kind,
                    code=item.code.strip().upper()[:20],
                    service_from=item.service_from,
                    service_to=item.service_to,
                    billed_cents=item.billed_cents,
                    paid_cents=item.paid_cents,
                    status="unmatched",
                    modifiers=tuple(m.strip().upper() for m in item.modifiers),
                    units=item.units,
                    adjustments=tuple(
                        Adjustment(
                            a.group.strip().upper(), a.reason.strip().upper(), a.amount_cents
                        )
                        for a in item.adjustments
                    ),
                    payer_claim_number=paid.payer_claim_number[:60],
                )
                chosen = None
                if matched is not None and number in matched:
                    chosen = next((c for c in candidates if c.id == matched[number]), None)
                elif claim is not None:
                    chosen = match_line(line, candidates, taken)
                if claim is not None and chosen is not None:
                    taken.add(chosen.id)
                    line = replace(
                        line, status="matched", claim_id=claim.id, claim_line_id=chosen.id
                    )
                else:
                    line = replace(
                        line,
                        message="no claim line matches"
                        if claim is not None
                        else f"claim {paid.claim_number} is not known",
                    )
                lines.append(line)
        await self._store.add_remittance(record, lines)
        for adjustment in remittance.provider_adjustments:
            if adjustment.amount_cents:
                await self._store.add_provider_adjustment(
                    ProviderAdjustment(
                        id=self._new_id(),
                        tenant_id=tenant_id,
                        remittance_id=record.id,
                        code=clean_adjustment_code(adjustment.code),
                        amount_cents=adjustment.amount_cents,
                        created_at=self._now(),
                        reference=adjustment.reference.strip()[:50],
                        by_user=by,
                    )
                )
        return record

    async def add_provider_adjustment(
        self,
        tenant_id: UUID,
        by: UUID,
        remittance_id: UUID,
        *,
        code: str,
        amount_cents: int,
        reference: str = "",
        note: str = "",
    ) -> RemittanceView:
        """A provider-level adjustment typed from the paper remittance: kept with the
        remittance, never changed. Refused once the remittance's deposit is closed."""
        record = await self._store.lock_remittance(tenant_id, remittance_id)
        if record is None or record.tenant_id != tenant_id:
            raise NotFoundError("remittance not found")
        if record.deposit_id is not None:
            deposit = await self._store.get_deposit(tenant_id, record.deposit_id)
            if deposit is not None and deposit.status == "closed":
                raise ConflictError("the remittance's deposit is closed: it does not change")
        if amount_cents == 0 or abs(amount_cents) > 100_000_000:
            raise ValidationError("an adjustment is more than nothing and less than $1,000,000")
        await self._store.add_provider_adjustment(
            ProviderAdjustment(
                id=self._new_id(),
                tenant_id=tenant_id,
                remittance_id=record.id,
                code=clean_adjustment_code(code),
                amount_cents=amount_cents,
                created_at=self._now(),
                reference=" ".join(reference.split())[:50],
                note=clean_note(note),
                by_user=by,
            )
        )
        return await self.view(tenant_id, record.id)

    async def view(self, tenant_id: UUID, remittance_id: UUID) -> RemittanceView:
        found = await self._store.get_remittance(tenant_id, remittance_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("remittance not found")
        return RemittanceView(
            found,
            tuple(await self._store.remittance_lines(tenant_id, found.id)),
            tuple(await self._store.provider_adjustments(tenant_id, found.id)),
        )

    async def remittances(
        self,
        tenant_id: UUID,
        *,
        status: RemittanceStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[RemittanceRecord], int]:
        return await self._store.remittances(
            tenant_id, status=status, limit=max(1, min(limit, MAX_PAGE)), offset=max(0, offset)
        )

    async def batches(
        self, tenant_id: UUID, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[Batch], int]:
        return await self._store.batches(
            tenant_id, limit=max(1, min(limit, MAX_PAGE)), offset=max(0, offset)
        )

    async def _batch_claims(
        self, tenant_id: UUID, claim_ids: Sequence[UUID]
    ) -> tuple[tuple[UUID, ...], int]:
        kept: list[UUID] = []
        total = 0
        for claim_id in dict.fromkeys(claim_ids):
            claim = await self._claim_store.get_claim(tenant_id, claim_id)
            if claim is None:
                raise ValidationError("a batch holds the organization's claims")
            if claim.status != "ready":
                raise ConflictError(f"claim {claim.number} is not ready to send")
            kept.append(claim.id)
            total += claim.total_cents
        return tuple(kept), total

    async def save_batch(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        claim_ids: Sequence[UUID],
        description: str = "",
        assigned_to: UUID | None = None,
        batch_id: UUID | None = None,
    ) -> Batch:
        """A batch of ready claims a person saves to send later. A saved batch changes
        until it is sent."""
        kept, total = await self._batch_claims(tenant_id, claim_ids)
        now = self._now()
        text = clean_note(description)
        if batch_id is None:
            batch = Batch(
                id=self._new_id(),
                tenant_id=tenant_id,
                number=await self._store.next_number(tenant_id, "BAT"),
                clearinghouse="",
                status="draft",
                created_at=now,
                claim_ids=kept,
                total_cents=total,
                description=text,
                assigned_to=assigned_to,
                created_by=by,
                updated_at=now,
                updated_by=by,
            )
            await self._store.add_batch(batch)
            return batch
        found = await self._store.get_batch(tenant_id, batch_id)
        if found is None:
            raise NotFoundError("batch not found")
        if found.status != "draft":
            raise ConflictError("only a saved batch not yet sent changes")
        changed = replace(
            found,
            claim_ids=kept,
            total_cents=total,
            description=text,
            assigned_to=assigned_to,
            updated_at=now,
            updated_by=by,
        )
        await self._store.save_batch(changed)
        return changed

    async def assign_batch(
        self, tenant_id: UUID, by: UUID, batch_id: UUID, to: UUID | None
    ) -> Batch:
        found = await self._store.get_batch(tenant_id, batch_id)
        if found is None:
            raise NotFoundError("batch not found")
        changed = replace(found, assigned_to=to, updated_at=self._now(), updated_by=by)
        await self._store.save_batch(changed)
        return changed

    async def send_batch(
        self, tenant_id: UUID, by: UUID, batch_id: UUID
    ) -> tuple[Batch, list[str]]:
        """A saved batch sent: each of its claims released for the clearinghouse. A claim
        that cannot be sent is named and stays as it was."""
        found = await self._store.get_batch(tenant_id, batch_id)
        if found is None:
            raise NotFoundError("batch not found")
        if found.status != "draft":
            raise ConflictError("the batch was sent already")
        if not found.claim_ids:
            raise ConflictError("an empty batch is not sent")
        problems: list[str] = []
        for claim_id in found.claim_ids:
            try:
                await self._claims.submit(tenant_id, by, claim_id, how="electronic")
            except (ConflictError, ValidationError) as error:
                claim = await self._claim_store.get_claim(tenant_id, claim_id)
                problems.append(f"{claim.number if claim else claim_id}: {error}")
        now = self._now()
        sent = replace(
            found,
            status="released",
            submitted_by=by,
            submitted_at=now,
            updated_at=now,
            updated_by=by,
            message="; ".join(problems)[:300],
        )
        await self._store.save_batch(sent)
        return sent, problems

    async def change_deposit(
        self,
        tenant_id: UUID,
        deposit_id: UUID,
        *,
        note: str,
        assigned_to: UUID | None,
        needed_on: date | None,
        cancel_order: bool,
    ) -> DepositView:
        """The deposit's person, the day it is needed by, its description and whether it
        holds money of cancelled orders. A closed deposit keeps its description."""
        deposit = await self._store.lock_deposit(tenant_id, deposit_id)
        if deposit is None or deposit.tenant_id != tenant_id:
            raise NotFoundError("deposit not found")
        await self._store.save_deposit(
            replace(
                deposit,
                note=clean_note(note) if deposit.status == "open" else deposit.note,
                assigned_to=assigned_to,
                needed_on=needed_on,
                cancel_order=cancel_order,
            )
        )
        return await self.deposit(tenant_id, deposit.id)

    async def acknowledgements(self, tenant_id: UUID, claim_id: UUID) -> list[Acknowledgement]:
        return await self._store.acks(tenant_id, claim_id)

    async def match(
        self, tenant_id: UUID, by: UUID, remittance_id: UUID, line_id: UUID, claim_line_id: UUID
    ) -> RemittanceView:
        """A person matches a line the remittance could not match, before it is posted."""
        record = await self._store.lock_remittance(tenant_id, remittance_id)
        if record is None:
            raise NotFoundError("remittance not found")
        line = next(
            (
                x
                for x in await self._store.remittance_lines(tenant_id, record.id)
                if x.id == line_id
            ),
            None,
        )
        if line is None:
            raise NotFoundError("remittance line not found")
        if line.status != "unmatched":
            raise ConflictError("only an unmatched line is matched by hand")
        target = await self._claim_store.claim_line(tenant_id, claim_line_id)
        if target is None:
            raise NotFoundError("claim line not found")
        claim_line, claim = target
        await self._store.save_remittance_line(
            replace(
                line,
                status="matched",
                claim_id=claim.id,
                claim_line_id=claim_line.id,
                message=f"matched by hand to {claim.number}",
            )
        )
        if record.status == "posted":
            await self._store.save_remittance(replace(record, status="partly_posted"))
        return await self.view(tenant_id, record.id)

    # ---- posting -------------------------------------------------------------------------

    def _row(
        self,
        record: RemittanceRecord,
        line: RemittanceLineRecord,
        posting: UUID,
        kind: str,
        party: str,
        charge_id: UUID,
        contact_id: UUID,
        amount: int,
        *,
        claim_id: UUID | None,
        by: UUID | None,
        group: str = "",
        reason: str = "",
    ) -> LedgerRow:
        return LedgerRow(
            id=self._new_id(),
            tenant_id=record.tenant_id,
            posting_id=posting,
            at=self._now(),
            kind=kind,  # pyright: ignore[reportArgumentType]
            party=party,  # pyright: ignore[reportArgumentType]
            contact_id=contact_id,
            charge_id=charge_id,
            amount_cents=amount,
            currency=record.currency,
            claim_id=claim_id,
            claim_line_id=line.claim_line_id if claim_id is not None else None,
            remittance_id=record.id,
            remittance_line_id=line.id,
            group_code=group,
            reason_code=reason,
            by_user=by,
            by_module="" if by else "billing",
        )

    async def _post_line(
        self, record: RemittanceRecord, line: RemittanceLineRecord, by: UUID | None
    ) -> tuple[RemittanceLineRecord, bool]:
        """The ledger rows of one matched line. Returns the line as posted and whether the
        payer denied it."""
        assert line.claim_id is not None and line.claim_line_id is not None
        target = await self._claim_store.claim_line(record.tenant_id, line.claim_line_id)
        if target is None:
            return replace(line, status="unmatched", message="the claim line is gone"), False
        claim_line, claim = target
        charge = await self._claim_store.get_charge(record.tenant_id, claim_line.charge_id)
        if charge is None:
            return replace(line, status="unmatched", message="the charge is gone"), False
        posting = self._new_id()
        rows: list[LedgerRow] = []
        now = self._now()
        if line.kind == "reversal":
            earlier = [
                r
                for r in await self._claim_store.rows(record.tenant_id, charge_ids=[charge.id])
                if r.remittance_id is not None and r.remittance_id != record.id
            ]
            undone = {r.reverses_id for r in earlier if r.reverses_id is not None}
            postings = {
                r.posting_id
                for r in earlier
                if r.claim_line_id == claim_line.id and r.kind != "reversal"
            }
            for row in earlier:
                if row.posting_id in postings and row.kind != "reversal" and row.id not in undone:
                    rows.append(
                        replace(
                            row,
                            id=self._new_id(),
                            posting_id=posting,
                            at=now,
                            kind="reversal",
                            amount_cents=-row.amount_cents,
                            reverses_id=row.id,
                            remittance_id=record.id,
                            remittance_line_id=line.id,
                            by_user=by,
                            by_module="" if by else "billing",
                            note="reversed by the payer",
                        )
                    )
            if not rows and line.paid_cents < 0:
                rows.append(
                    self._row(
                        record,
                        line,
                        posting,
                        "takeback",
                        "insurance",
                        charge.id,
                        charge.contact_id,
                        -line.paid_cents,
                        claim_id=claim.id,
                        by=by,
                    )
                )
            if rows:
                await self._claim_store.add_rows(rows)
            return replace(line, status="posted", posted_at=now), False
        plan = plan_line(line)
        if plan.denied:
            return (
                replace(line, status="denied", posted_at=now, message=", ".join(plan.reasons)),
                True,
            )
        if plan.paid_cents > 0:
            rows.append(
                self._row(
                    record,
                    line,
                    posting,
                    "payer_payment",
                    "insurance",
                    charge.id,
                    charge.contact_id,
                    -plan.paid_cents,
                    claim_id=claim.id,
                    by=by,
                )
            )
        elif plan.paid_cents < 0:
            rows.append(
                self._row(
                    record,
                    line,
                    posting,
                    "takeback",
                    "insurance",
                    charge.id,
                    charge.contact_id,
                    -plan.paid_cents,
                    claim_id=claim.id,
                    by=by,
                )
            )
        for adjustment in line.adjustments:
            if adjustment.amount_cents <= 0:
                continue
            if adjustment.group == "PR":
                rows.append(
                    self._row(
                        record,
                        line,
                        posting,
                        "patient_share",
                        "insurance",
                        charge.id,
                        charge.contact_id,
                        -adjustment.amount_cents,
                        claim_id=claim.id,
                        by=by,
                        group="PR",
                        reason=adjustment.reason,
                    )
                )
                rows.append(
                    self._row(
                        record,
                        line,
                        posting,
                        "patient_share",
                        "patient",
                        charge.id,
                        charge.contact_id,
                        adjustment.amount_cents,
                        claim_id=None,
                        by=by,
                        group="PR",
                        reason=adjustment.reason,
                    )
                )
            else:
                rows.append(
                    self._row(
                        record,
                        line,
                        posting,
                        "contractual",
                        "insurance",
                        charge.id,
                        charge.contact_id,
                        -adjustment.amount_cents,
                        claim_id=claim.id,
                        by=by,
                        group=adjustment.group,
                        reason=adjustment.reason,
                    )
                )
        if rows:
            await self._claim_store.add_rows(rows)
        message = ""
        if any(a.amount_cents < 0 for a in line.adjustments):
            message = "a negative adjustment is left for a person"
        return replace(line, status="posted", posted_at=now, message=message), False

    async def post(self, tenant_id: UUID, by: UUID | None, remittance_id: UUID) -> RemittanceView:
        """Post every matched line not yet posted, then move each claim it paid by what it
        now owes. A line that matches nothing raises a "Needs you" item and waits."""
        record = await self._store.lock_remittance(tenant_id, remittance_id)
        if record is None or record.tenant_id != tenant_id:
            raise NotFoundError("remittance not found")
        lines = await self._store.remittance_lines(tenant_id, record.id)
        touched: dict[UUID, list[bool]] = {}
        for line in lines:
            if line.status != "matched":
                continue
            posted, denied = await self._post_line(record, line, by)
            await self._store.save_remittance_line(posted)
            if posted.claim_id is not None and posted.status in ("posted", "denied"):
                touched.setdefault(posted.claim_id, []).append(denied)
        for claim_id, denials in touched.items():
            await self._claims.after_remittance(
                tenant_id,
                claim_id,
                all_denied=all(denials),
                some_denied=any(denials),
                reasons=", ".join(x.message for x in lines if x.claim_id == claim_id and x.message),
            )
        fresh = await self._store.remittance_lines(tenant_id, record.id)
        waiting = [x for x in fresh if x.status in ("matched", "unmatched")]
        for line in fresh:
            if line.status == "unmatched" and line.posted_at is None and line.message:
                await self._claims.raise_item(
                    tenant_id,
                    UNMATCHED,
                    REMITTANCE_RECORD,
                    record.id,
                    f"Remittance {record.reference}: line {line.number} ({line.code}) matches no"
                    " claim line. Match it, then post again.",
                    {"line": str(line.number), "claim_number": line.claim_number},
                )
                await self._store.save_remittance_line(replace(line, posted_at=self._now()))
        status: RemittanceStatus = "partly_posted" if waiting else "posted"
        await self._store.save_remittance(
            replace(record, status=status, posted_at=self._now(), by_user=by or record.by_user)
        )
        return await self.view(tenant_id, record.id)

    async def post_manual(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        reference: str,
        payer_id: str,
        paid_on: date,
        lines: Sequence[ManualLine],
        note: str = "",
    ) -> RemittanceView:
        """A payer's payment typed from paper, posted through the same path as a
        remittance: each line names the claim line it pays."""
        if not lines:
            raise ValidationError("name at least one claim line")
        claims: list[RemittanceClaim] = []
        matched: dict[int, UUID] = {}
        for number, item in enumerate(lines, start=1):
            target = await self._claim_store.claim_line(tenant_id, item.claim_line_id)
            if target is None:
                raise NotFoundError("claim line not found")
            claim_line, claim = target
            for adjustment in item.adjustments:
                clean_cents(adjustment.amount_cents, "an adjustment")
            matched[number] = claim_line.id
            claims.append(
                RemittanceClaim(
                    claim.number,
                    "payment",
                    (
                        RemittanceLine(
                            code=claim_line.code,
                            service_from=claim_line.service_from,
                            service_to=claim_line.service_to,
                            billed_cents=claim_line.amount_cents,
                            paid_cents=clean_cents(item.paid_cents, "the payment"),
                            modifiers=claim_line.modifiers,
                            units=claim_line.units,
                            adjustments=tuple(
                                RemittanceAdjustment(a.group, a.reason, a.amount_cents)
                                for a in item.adjustments
                            ),
                        ),
                    ),
                    payer_claim_number=claim.payer_claim_number,
                )
            )
        remittance = Remittance(
            reference=reference,
            payer_id=payer_id,
            paid_on=paid_on,
            total_cents=sum(item.paid_cents for item in lines),
            claims=tuple(claims),
        )
        record = await self.receive(
            tenant_id, remittance, source="manual", by=by, note=note, matched=matched
        )
        if record.status != "received":
            raise ConflictError("a payment with this reference was posted already")
        return await self.post(tenant_id, by, record.id)

    # ---- deposits ------------------------------------------------------------------------

    async def deposit(self, tenant_id: UUID, deposit_id: UUID) -> DepositView:
        found = await self._store.get_deposit(tenant_id, deposit_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("deposit not found")
        held = await self._store.remittances_of_deposit(tenant_id, found.id)
        return DepositView(found, tuple(held), sum(r.total_cents for r in held))

    async def deposits(
        self, tenant_id: UUID, *, limit: int = 50, offset: int = 0
    ) -> tuple[list[Deposit], int]:
        return await self._store.deposits(
            tenant_id, limit=max(1, min(limit, MAX_PAGE)), offset=max(0, offset)
        )

    async def add_deposit(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        deposited_on: date,
        branch_id: UUID | None,
        note: str = "",
        assigned_to: UUID | None = None,
        needed_on: date | None = None,
        cancel_order: bool = False,
    ) -> Deposit:
        deposit = Deposit(
            id=self._new_id(),
            tenant_id=tenant_id,
            number=await self._store.next_number(tenant_id, "DEP"),
            deposited_on=deposited_on,
            status="open",
            created_at=self._now(),
            branch_id=branch_id,
            note=clean_note(note),
            created_by=by,
            assigned_to=assigned_to,
            needed_on=needed_on,
            cancel_order=cancel_order,
        )
        await self._store.add_deposit(deposit)
        return deposit

    async def put_in_deposit(
        self, tenant_id: UUID, deposit_id: UUID, remittance_id: UUID
    ) -> DepositView:
        deposit = await self._store.lock_deposit(tenant_id, deposit_id)
        if deposit is None or deposit.tenant_id != tenant_id:
            raise NotFoundError("deposit not found")
        if deposit.status != "open":
            raise ConflictError("a closed deposit does not change")
        record = await self._store.lock_remittance(tenant_id, remittance_id)
        if record is None:
            raise NotFoundError("remittance not found")
        if record.status == "received":
            raise ConflictError("post the remittance before depositing it")
        if record.deposit_id is not None:
            raise ConflictError("the remittance is already in a deposit")
        await self._store.save_remittance(replace(record, deposit_id=deposit.id))
        return await self.deposit(tenant_id, deposit.id)

    async def close_deposit(self, tenant_id: UUID, by: UUID, deposit_id: UUID) -> DepositView:
        deposit = await self._store.lock_deposit(tenant_id, deposit_id)
        if deposit is None or deposit.tenant_id != tenant_id:
            raise NotFoundError("deposit not found")
        if deposit.status != "open":
            raise ConflictError("the deposit is already closed")
        if not await self._store.remittances_of_deposit(tenant_id, deposit.id):
            raise ConflictError("an empty deposit is not closed")
        await self._store.save_deposit(
            replace(deposit, status="closed", closed_at=self._now(), closed_by=by)
        )
        return await self.deposit(tenant_id, deposit.id)
