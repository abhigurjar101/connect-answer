"""A local stand-in for a clearinghouse. No vendor, no network call, no credential, no file
format: every answer is made up here, so the whole claim flow can be seen on a developer's
machine. One state per process.

A batch is always taken. Each claim is then acknowledged once: accepted, or rejected when
it has no member id. Each accepted claim is then paid once in a remittance: the allowed
amount is 80 % of what was billed (the rest a contractual adjustment), the payer pays 80 %
of the allowed amount and the rest is the patient's co-insurance. A void claim whose
original was paid brings a reversal of that payment.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from threading import Lock

from connect.integrations.ports import (
    ClaimAcknowledgement,
    ClaimBatchReceipt,
    OutgoingClaim,
    Remittance,
    RemittanceAdjustment,
    RemittanceClaim,
    RemittanceLine,
)

NAME = "fake"


def _ref(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:12].upper()


@dataclass
class _Account:
    receipts: dict[str, ClaimBatchReceipt] = field(default_factory=dict[str, ClaimBatchReceipt])
    waiting: list[OutgoingClaim] = field(default_factory=list[OutgoingClaim])
    accepted: list[OutgoingClaim] = field(default_factory=list[OutgoingClaim])
    paid: dict[str, Remittance] = field(default_factory=dict[str, Remittance])
    """Each remittance by the claim number it paid."""
    remitted: list[Remittance] = field(default_factory=list[Remittance])


class FakeClearinghouse:
    def __init__(self) -> None:
        self._lock = Lock()
        self._accounts: dict[str, _Account] = {}

    def _account(self, account: str) -> _Account:
        return self._accounts.setdefault(account, _Account())

    def submit(
        self, *, account: str, reference: str, claims: Sequence[OutgoingClaim]
    ) -> ClaimBatchReceipt:
        with self._lock:
            book = self._account(account)
            if reference in book.receipts:
                return book.receipts[reference]
            receipt = ClaimBatchReceipt(reference=f"FAKE-{_ref(account, reference)}", accepted=True)
            book.receipts[reference] = receipt
            book.waiting.extend(claims)
            return receipt

    def acknowledgements(self, *, account: str) -> Sequence[ClaimAcknowledgement]:
        with self._lock:
            book = self._account(account)
            now = datetime.now(UTC)
            answers: list[ClaimAcknowledgement] = []
            for claim in book.waiting:
                if not claim.member_id:
                    answers.append(
                        ClaimAcknowledgement(
                            claim.claim_number,
                            "rejected",
                            now,
                            codes=("A7:164",),
                            message="The subscriber's member id is missing.",
                        )
                    )
                    continue
                answers.append(
                    ClaimAcknowledgement(
                        claim.claim_number,
                        "accepted",
                        now,
                        payer_claim_number=f"PCN-{_ref(account, claim.claim_number)}",
                    )
                )
                book.accepted.append(claim)
            book.waiting.clear()
            return answers

    def _pay(self, account: str, claim: OutgoingClaim) -> RemittanceClaim:
        lines: list[RemittanceLine] = []
        for line in claim.lines:
            allowed = line.amount_cents * 80 // 100
            paid = allowed * 80 // 100
            lines.append(
                RemittanceLine(
                    code=line.code,
                    service_from=line.service_from,
                    service_to=line.service_to,
                    billed_cents=line.amount_cents,
                    paid_cents=paid,
                    modifiers=line.modifiers,
                    units=line.units,
                    adjustments=tuple(
                        a
                        for a in (
                            RemittanceAdjustment("CO", "45", line.amount_cents - allowed),
                            RemittanceAdjustment("PR", "2", allowed - paid),
                        )
                        if a.amount_cents
                    ),
                )
            )
        return RemittanceClaim(
            claim.claim_number,
            "payment",
            tuple(lines),
            payer_claim_number=f"PCN-{_ref(account, claim.claim_number)}",
        )

    def remittances(self, *, account: str, after: str) -> Sequence[Remittance]:
        with self._lock:
            book = self._account(account)
            for claim in book.accepted:
                if claim.claim_number in book.paid:
                    continue
                if claim.frequency == "void":
                    original = next(
                        (
                            r
                            for r in book.paid.values()
                            for c in r.claims
                            if c.payer_claim_number == claim.original_reference
                        ),
                        None,
                    )
                    paid = (
                        next(
                            c
                            for c in original.claims
                            if c.payer_claim_number == claim.original_reference
                        )
                        if original is not None
                        else None
                    )
                    body = (
                        RemittanceClaim(
                            paid.claim_number,
                            "reversal",
                            tuple(
                                RemittanceLine(
                                    code=x.code,
                                    service_from=x.service_from,
                                    service_to=x.service_to,
                                    billed_cents=-x.billed_cents,
                                    paid_cents=-x.paid_cents,
                                    modifiers=x.modifiers,
                                    units=x.units,
                                )
                                for x in paid.lines
                            ),
                            payer_claim_number=paid.payer_claim_number,
                        )
                        if paid is not None
                        else None
                    )
                else:
                    body = self._pay(account, claim)
                if body is None:
                    book.paid[claim.claim_number] = Remittance(
                        reference="",
                        payer_id=claim.payer_id,
                        paid_on=datetime.now(UTC).date(),
                        total_cents=0,
                        claims=(),
                    )
                    continue
                total = sum(x.paid_cents for x in body.lines)
                remittance = Remittance(
                    reference=f"ERA-{_ref(account, claim.claim_number, claim.frequency)}",
                    payer_id=claim.payer_id,
                    paid_on=datetime.now(UTC).date(),
                    total_cents=total,
                    claims=(body,),
                    trace_number=f"TRN-{_ref(claim.claim_number)}",
                    currency=claim.currency,
                )
                book.paid[claim.claim_number] = remittance
                book.remitted.append(remittance)
            references = [r.reference for r in book.remitted]
            start = references.index(after) + 1 if after in references else 0
            return list(book.remitted[start:])
