"""Claim files and the client's clearinghouse.

Each organization chooses how its claims leave (decision assumed in the final parity round):

- `none`: claims are printed or sent through a payer's portal by a person;
- `files`: a person makes an X12 837 file of the released claims, downloads it, uploads it
  on the clearinghouse's own website and says so here; response files (999, 277, 835) are
  uploaded by hand and read here;
- a connected clearinghouse (`optum`, `availity`, or the local `fake`): the job sends the
  released claims and fetches the answers.

Every file sent or received is kept (sealed, since claim files name patients) so a person
can download exactly what went out or came back, and run a response file again.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal
from uuid import UUID

from connect.platform.common.errors import ValidationError

ClearinghouseChoice = Literal[
    "", "none", "files", "fake", "optum", "availity", "esolutions", "sftp"
]
CHOICES: tuple[ClearinghouseChoice, ...] = (
    "",
    "none",
    "files",
    "fake",
    "optum",
    "availity",
    "esolutions",
    "sftp",
)
CHOICE_LABEL: dict[str, str] = {
    "": "This environment's default",
    "none": "No clearinghouse (paper and payer portals)",
    "files": "Claim files downloaded and uploaded by a person",
    "fake": "Local test clearinghouse",
    "optum": "Optum",
    "availity": "Availity",
    "esolutions": "ABILITY ESolutions (SFTP mailbox)",
    "sftp": "Another clearinghouse's SFTP mailbox",
}
CONNECTED_CHOICES: tuple[ClearinghouseChoice, ...] = ("optum", "availity", "esolutions", "sftp")
"""The choices that need a connection set up in this environment (the owner's account)."""
EdiDirection = Literal["sent", "received"]
EdiFileStatus = Literal["ready", "uploaded", "processed", "failed", "kept"]
"""ready: a claim file waiting for a person to upload it; uploaded: the person said they
uploaded it; processed: a response file read; failed: a response file that could not be
read; kept: a file sent by a clearinghouse adapter, kept as it went."""
Usage = Literal["test", "production"]

MAX_FILE_BYTES = 5_000_000
REJECTED_CATEGORIES = frozenset({"A3", "A4", "A6", "A7", "A8"})
ACCEPTED_CATEGORIES = frozenset({"A1", "A2", "A5"})
CATEGORY_LABEL: dict[str, str] = {
    "A0": "Forwarded to another entity",
    "A1": "Received by the clearinghouse",
    "A2": "Accepted into the payer's system",
    "A3": "Returned as unprocessable",
    "A4": "Not found",
    "A5": "Split by the payer",
    "A6": "Rejected for missing information",
    "A7": "Rejected for invalid information",
    "A8": "Rejected for relational field errors",
    "E0": "Response not possible: system status",
    "E1": "Response not possible: system status",
    "F0": "Finalized",
    "F1": "Finalized: paid",
    "F2": "Finalized: denied",
    "F3": "Finalized: revised",
    "F4": "Finalized: adjudication complete, no payment forthcoming",
    "P0": "Pending: adjudication or details",
    "P1": "Pending: in process",
    "P2": "Pending: payer review",
    "P3": "Pending: requested information",
    "P4": "Pending: patient requested information",
    "R0": "Requests for additional information",
}


def choice_of(value: object) -> ClearinghouseChoice:
    for choice in CHOICES:
        if choice == value:
            return choice
    raise ValidationError(f"{value} is not a clearinghouse this platform knows")


@dataclass(frozen=True, slots=True)
class ClearinghouseSetup:
    """One organization's clearinghouse and its identity there. Credentials are never here:
    they live in the secret store of the environment."""

    tenant_id: UUID
    updated_at: datetime
    clearinghouse: ClearinghouseChoice = ""
    submitter_id: str = ""
    submitter_name: str = ""
    contact_name: str = ""
    contact_phone: str = ""
    receiver_id: str = ""
    """For claim files: the clearinghouse's id (ISA08)."""
    receiver_name: str = ""
    usage: Usage = "production"
    status_requests: bool = False
    """Ask payers about claims with no answer (276), when the clearinghouse can."""
    status_after_days: int = 21
    validate_before_sending: bool = False
    """The clearinghouse's own scrub of each claim when a person releases it."""
    updated_by: UUID | None = None


def clean_setup(setup: ClearinghouseSetup) -> ClearinghouseSetup:
    def text(value: str, size: int) -> str:
        return " ".join(value.split())[:size]

    if not 1 <= setup.status_after_days <= 365:
        raise ValidationError("ask about a claim after 1 to 365 days")
    phone = "".join(ch for ch in setup.contact_phone if ch.isdigit())
    if setup.contact_phone.strip() and len(phone) != 10:
        raise ValidationError("the contact phone is ten digits")
    return ClearinghouseSetup(
        tenant_id=setup.tenant_id,
        updated_at=setup.updated_at,
        clearinghouse=choice_of(setup.clearinghouse),
        submitter_id=text(setup.submitter_id, 15),
        submitter_name=text(setup.submitter_name, 60),
        contact_name=text(setup.contact_name, 60),
        contact_phone=phone,
        receiver_id=text(setup.receiver_id, 15),
        receiver_name=text(setup.receiver_name, 60),
        usage="test" if setup.usage == "test" else "production",
        status_requests=setup.status_requests,
        status_after_days=setup.status_after_days,
        validate_before_sending=setup.validate_before_sending,
        updated_by=setup.updated_by,
    )


@dataclass(frozen=True, slots=True)
class EdiFileRecord:
    id: UUID
    tenant_id: UUID
    direction: EdiDirection
    kind: str
    name: str
    status: EdiFileStatus
    created_at: datetime
    size: int
    clearinghouse: str = ""
    batch_id: UUID | None = None
    claim_ids: tuple[UUID, ...] = ()
    control_number: str = ""
    summary: str = ""
    """What reading it found or did, in plain English: counts, never data values."""
    by_user: UUID | None = None
    processed_at: datetime | None = None
    uploaded_at: datetime | None = None
    uploaded_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class ClaimStatusRecord:
    """A payer's answer about a claim (a 277), kept as it came."""

    id: UUID
    tenant_id: UUID
    claim_id: UUID
    category: str
    status_code: str
    at: datetime
    source: str
    """request (a 276 we sent), file (a 277 read from a file)."""
    payer_claim_number: str = ""
    paid_cents: int | None = None
    message: str = ""

    @property
    def label(self) -> str:
        return CATEGORY_LABEL.get(self.category, self.category)


@dataclass(frozen=True, slots=True)
class BillingOptions:
    """Organization choices beyond the rental cap and the scrub."""

    tenant_id: UUID
    updated_at: datetime
    deposit_reopen: bool = False
    """Owners and admins may reopen a closed deposit with a reason. Off by default: the
    owner's decision is pending, and a closed deposit normally never changes."""
    default_modifier: str = ""
    """The modifier an item with none is priced with (for example NU), or empty."""
    release_clean_claims: bool = False
    """A claim that passes every scrub check is released to the clearinghouse by the job,
    as though a person had released it. Off: a person releases each claim."""
    updated_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class DepositReopening:
    """A closed deposit opened again by an owner or admin, with why. Only added."""

    id: UUID
    tenant_id: UUID
    deposit_id: UUID
    reason: str
    by_user: UUID
    at: datetime


def file_name(kind: str, number: int, at: datetime) -> str:
    return f"{kind}_{at.strftime('%Y%m%d')}_{number:09d}.x12"


def clean_upload(name: str, data: bytes) -> tuple[str, str]:
    """A file a person uploads: its cleaned name and its text."""
    if not data:
        raise ValidationError("the file is empty")
    if len(data) > MAX_FILE_BYTES:
        raise ValidationError("the file is larger than 5 MB")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        try:
            text = data.decode("latin-1")
        except UnicodeDecodeError as error:  # pragma: no cover - latin-1 decodes anything
            raise ValidationError("the file is not a text file") from error
    if not text.lstrip().startswith("ISA"):
        raise ValidationError("this is not an X12 file (it does not start with ISA)")
    cleaned = "".join(ch for ch in name if ch.isalnum() or ch in "._- ")[:120].strip()
    return cleaned or "upload.x12", text


@dataclass(frozen=True, slots=True)
class SetupCheck:
    """One thing billing needs that the organization has not set up."""

    key: str
    label: str
    where: str
    """Which screen fixes it."""


@dataclass(frozen=True, slots=True)
class SetupFacts:
    """What the setup check reads, gathered by the service."""

    branch_npi: bool
    branch_tax_id: bool
    branch_address: bool
    default_schedule: bool
    payer_schedules_missing: tuple[str, ...] = ()
    clearinghouse: ClearinghouseChoice = ""
    environment_connected: bool = False
    submitter_id: bool = False
    files_receiver: bool = False
    extra: tuple[SetupCheck, ...] = field(default_factory=tuple[SetupCheck, ...])


def setup_gaps(facts: SetupFacts) -> list[SetupCheck]:
    """The missing-setup check: every billing setting a client still has to set."""
    found: list[SetupCheck] = []
    if not facts.branch_npi:
        found.append(SetupCheck("npi", "The billing branch has no NPI", "Branches"))
    if not facts.branch_tax_id:
        found.append(SetupCheck("tax_id", "The billing branch has no tax id", "Branches"))
    if not facts.branch_address:
        found.append(SetupCheck("address", "The billing branch has no full address", "Branches"))
    if not facts.default_schedule:
        found.append(
            SetupCheck("schedule", "There is no default fee schedule (self pay)", "Pricing")
        )
    for payer in facts.payer_schedules_missing:
        found.append(SetupCheck(f"payer:{payer}", f"Payer {payer} has no fee schedule", "Pricing"))
    choice = facts.clearinghouse
    if choice == "" and not facts.environment_connected:
        found.append(
            SetupCheck(
                "clearinghouse",
                "No clearinghouse is chosen: claims go on paper or payer portals only",
                "Clearinghouse",
            )
        )
    if choice in CONNECTED_CHOICES and not facts.environment_connected:
        found.append(
            SetupCheck(
                "clearinghouse_account",
                "The chosen clearinghouse is not connected in this environment yet",
                "Clearinghouse",
            )
        )
    if choice in ("files", "availity", "esolutions", "sftp") and not facts.submitter_id:
        found.append(
            SetupCheck(
                "submitter", "The submitter id at the clearinghouse is missing", "Clearinghouse"
            )
        )
    if choice == "files" and not facts.files_receiver:
        found.append(
            SetupCheck("receiver", "The clearinghouse's receiver id is missing", "Clearinghouse")
        )
    found.extend(facts.extra)
    return found
