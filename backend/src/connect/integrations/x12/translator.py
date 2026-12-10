"""`X12Translator`: the `EdiTranslator` port over the writers and readers here."""

from __future__ import annotations

from collections.abc import Sequence

from connect.integrations.ports import (
    ClaimAcknowledgement,
    ClaimStatusAnswer,
    ClaimStatusRequest,
    EdiEnvelope,
    EdiReadout,
    EnrollmentMember,
    FunctionalAck,
    OutgoingClaim,
    Remittance,
)
from connect.integrations.x12 import read, status
from connect.integrations.x12.claims import write_claims as _write_claims
from connect.integrations.x12.syntax import Transaction, parse


def _kind(transaction: Transaction) -> str:
    version = transaction.version.upper()
    match transaction.kind:
        case "837":
            if "X223" in version:
                return "837I"
            if "X222" in version:
                return "837P"
            return "837"
        case "277":
            return "277CA" if "X214" in version else "277"
        case "835" | "999" | "276" | "834":
            return transaction.kind
        case _:
            return "unknown"


class X12Translator:
    """Writes and reads X12 005010. Pure: no network, no clock, no log of any content."""

    def write_claims(self, claims: Sequence[OutgoingClaim], *, envelope: EdiEnvelope) -> str:
        return _write_claims(claims, envelope=envelope)

    def write_status_requests(
        self, requests: Sequence[ClaimStatusRequest], *, envelope: EdiEnvelope
    ) -> str:
        return status.write_status_requests(requests, envelope=envelope)

    def read(self, text: str) -> EdiReadout:
        try:
            return _read(text)
        except Exception:  # A reader must never raise, whatever the file holds.
            return EdiReadout(kind="unknown", problems=("The file could not be read.",))


def _read(text: str) -> EdiReadout:
    parsed = parse(text)
    problems = list(parsed.problems)
    if parsed.delimiters is None:
        return EdiReadout(kind="unknown", problems=tuple(problems))
    kinds: list[str] = []
    acknowledgements: list[ClaimAcknowledgement] = []
    functional: list[FunctionalAck] = []
    remittances: list[Remittance] = []
    statuses: list[ClaimStatusAnswer] = []
    enrollments: list[EnrollmentMember] = []
    claim_count = 0
    fallback = read.fallback_time(parsed.created)
    for transaction in parsed.transactions:
        kind = _kind(transaction)
        kinds.append(kind)
        try:
            if kind in ("837P", "837I", "837"):
                claim_count += sum(1 for segment in transaction.segments if segment.id == "CLM")
            elif kind == "999":
                functional.extend(read.read_999(transaction, problems))
            elif kind in ("277", "277CA"):
                found, acks = read.read_277(
                    transaction, problems, acknowledgement=kind == "277CA", fallback=fallback
                )
                statuses.extend(found)
                acknowledgements.extend(acks)
            elif kind == "835":
                remittance = read.read_835(transaction, problems)
                if remittance is not None:
                    remittances.append(remittance)
            elif kind == "834":
                enrollments.extend(read.read_834(transaction, problems))
            elif kind == "unknown":
                problems.append(
                    f"Transaction type {transaction.kind[:3] or '?'} is not one we read."
                )
        except Exception:  # One bad transaction does not lose the others.
            problems.append(
                f"Transaction {transaction.control[:9]} ({kind}) could not be read in full."
            )
    if not kinds:
        kind = "TA1" if parsed.has_ta1 else "unknown"
        if not parsed.has_ta1:
            problems.append("The file holds no transaction.")
    else:
        kind = kinds[0]
        if len(set(kinds)) > 1:
            problems.append("The file mixes transaction types; it is shown as its first one.")
    return EdiReadout(
        kind=kind,
        control_number=parsed.interchange_control,
        acknowledgements=tuple(acknowledgements),
        functional=tuple(functional),
        remittances=tuple(remittances),
        statuses=tuple(statuses),
        enrollments=tuple(enrollments),
        claims=claim_count,
        problems=tuple(problems),
    )
