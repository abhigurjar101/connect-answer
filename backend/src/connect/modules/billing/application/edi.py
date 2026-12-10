"""Claim files, the client's clearinghouse, payers' status answers and deposits reopened.

X12 is written and read only through the `EdiTranslator` port. A claim file is made only
when a person asks, and counts as sent only when that person says they uploaded it; a
response file is read when it arrives (from the clearinghouse or uploaded by a person) and
can be run again: what it says is applied once. Status requests (276) go on a timer only
when the organization turned them on and its clearinghouse can ask.
"""

from __future__ import annotations

import asyncio
import builtins
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from functools import partial
from typing import Protocol
from uuid import UUID, uuid4

from connect.integrations.ports import (
    ClaimDetails,
    ClaimPaperwork,
    ClaimPerson,
    ClaimStatusChecker,
    ClaimStatusRequest,
    ClaimValidator,
    Clearinghouse,
    EdiEnvelope,
    EdiReadout,
    EdiTranslator,
    OutgoingClaim,
    OutsideSystemError,
    PostalAddress,
    ResponseFiles,
)
from connect.modules.billing.application.claims import ClaimService
from connect.modules.billing.application.enrollment import (
    EnrollmentPolicies,
    EnrollmentStep,
    apply_steps,
    plan,
)
from connect.modules.billing.application.ports import (
    ClaimStore,
    ClinicalSource,
    FormFacts,
    Narratives,
    RemittanceStore,
)
from connect.modules.billing.application.remittance import RemittanceService
from connect.modules.billing.domain.claims import Claim
from connect.modules.billing.domain.edi import (
    CHOICE_LABEL,
    BillingOptions,
    ClaimStatusRecord,
    ClearinghouseChoice,
    ClearinghouseSetup,
    DepositReopening,
    EdiFileRecord,
    SetupCheck,
    SetupFacts,
    clean_setup,
    clean_upload,
    file_name,
    setup_gaps,
)
from connect.modules.billing.domain.forms import ClaimFormFacts, Party, PayerForm
from connect.modules.billing.domain.pricing import clean_modifiers, clean_note
from connect.modules.billing.domain.remittance import Batch, Deposit
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)
from connect.platform.common.time import utcnow

MAX_PAGE = 200
RESPONSES = "responses"
"""The cursor of response files fetched from the clearinghouse."""
REOPEN_ROLES = frozenset({"owner", "admin"})
STATUS_BATCH = 100


_RELATION = {"self": "18", "spouse": "01", "child": "19", "other": "G8"}


# ---- claim details from the form facts -------------------------------------------------


def _split_name(name: str) -> tuple[str, str, str]:
    """`LAST, FIRST MIDDLE` as a form keeps it."""
    last, _, rest = name.partition(",")
    parts = rest.split()
    first = parts[0] if parts else ""
    middle = " ".join(parts[1:])
    return last.strip(), first, middle


def _address(party: Party) -> PostalAddress | None:
    if not (party.line1 and party.city and party.state and party.zip):
        return None
    return PostalAddress(
        line1=party.line1,
        line2=party.line2,
        city=party.city,
        state=party.state,
        postal_code="".join(ch for ch in party.zip if ch.isdigit()),
    )


def _person(party: Party, *, birth: date | None = None) -> ClaimPerson:
    last, first, middle = _split_name(party.name)
    return ClaimPerson(
        last_name=last,
        first_name=first,
        middle_name=middle,
        birth_date=party.birth_date or birth,
        gender=party.sex if party.sex in ("M", "F") else "U",
        address=_address(party),
    )


def claim_details(
    facts: ClaimFormFacts,
    *,
    setup: ClearinghouseSetup | None,
    payer_form: PayerForm | None,
    edi_payer_id: str = "",
    filing_code: str = "",
    narrative: str = "",
) -> ClaimDetails:
    """What a claim file needs, from what a paper form would print."""
    patient = _person(facts.patient)
    subscriber = patient if facts.relationship == "self" else _person(facts.insured)
    if subscriber.address is None and patient.address is not None:
        subscriber = ClaimPerson(
            last_name=subscriber.last_name,
            first_name=subscriber.first_name,
            middle_name=subscriber.middle_name,
            birth_date=subscriber.birth_date,
            gender=subscriber.gender,
            address=patient.address,
        )
    billing_address = _address(facts.billing) or PostalAddress("", "", "", "")
    institutional = payer_form is not None and payer_form.form == "ub04"
    return ClaimDetails(
        patient=patient,
        subscriber=subscriber,
        billing_address=billing_address,
        relationship=_RELATION.get(facts.relationship, "G8"),
        billing_phone="".join(ch for ch in facts.billing.phone if ch.isdigit())[:10],
        payer_name=facts.payer.name,
        claim_filing_code=filing_code or ("MB" if facts.program == "medicare" else "CI"),
        group_number=facts.group_number,
        place_of_service=facts.place_of_service,
        form="institutional" if institutional else "professional",
        type_of_bill=(payer_form.type_of_bill or "0331") if institutional and payer_form else "",
        note=narrative[:80],
        submitter_id=setup.submitter_id if setup else "",
        submitter_name=(setup.submitter_name if setup else "") or facts.billing.name,
        submitter_contact=setup.contact_name if setup else "",
        submitter_phone=(setup.contact_phone if setup else "")
        or "".join(ch for ch in facts.billing.phone if ch.isdigit())[:10],
        payer_claim_id=edi_payer_id,
    )


def missing_details(details: ClaimDetails) -> list[str]:
    """What a claim file cannot be written without, in plain English."""
    found: list[str] = []
    if not details.patient.last_name:
        found.append("the patient's name")
    if details.patient.birth_date is None:
        found.append("the patient's birth date")
    if details.subscriber.address is None:
        found.append("the subscriber's address")
    if not details.billing_address.line1:
        found.append("the billing branch's address")
    return found


class EdiStore(Protocol):
    async def setup(self, tenant_id: UUID) -> ClearinghouseSetup | None: ...

    async def save_setup(self, setup: ClearinghouseSetup) -> None: ...

    async def options(self, tenant_id: UUID) -> BillingOptions | None: ...

    async def save_options(self, options: BillingOptions) -> None: ...

    async def add_file(self, record: EdiFileRecord, content: str) -> None: ...

    async def save_file(self, record: EdiFileRecord) -> None: ...

    async def file(self, tenant_id: UUID, file_id: UUID) -> EdiFileRecord | None: ...

    async def lock_file(self, tenant_id: UUID, file_id: UUID) -> EdiFileRecord | None: ...

    async def content(self, tenant_id: UUID, file_id: UUID) -> str | None: ...

    async def received_named(self, tenant_id: UUID, clearinghouse: str, name: str) -> bool: ...

    async def files(
        self,
        tenant_id: UUID,
        *,
        direction: str | None,
        status: str | None,
        limit: int,
        offset: int,
    ) -> tuple[builtins.list[EdiFileRecord], int]: ...

    async def claims_waiting_in_files(self, tenant_id: UUID) -> set[UUID]: ...

    async def add_claim_status(self, record: ClaimStatusRecord) -> None: ...

    async def claim_statuses(
        self, tenant_id: UUID, claim_id: UUID
    ) -> builtins.list[ClaimStatusRecord]: ...

    async def last_status_at(
        self, tenant_id: UUID, claim_ids: builtins.list[UUID]
    ) -> dict[UUID, datetime]: ...

    async def add_reopening(self, reopening: DepositReopening) -> None: ...

    async def reopenings(
        self, tenant_id: UUID, deposit_id: UUID
    ) -> builtins.list[DepositReopening]: ...


class PayerForms(Protocol):
    async def payer_form(self, tenant_id: UUID, payer_id: str) -> PayerForm | None: ...


class Roles(Protocol):
    async def role(self, tenant_id: UUID, user_id: UUID) -> str | None: ...


class SetupReader(Protocol):
    """The billing setup facts that live outside billing's clearinghouse setup: the billing
    branch (`tenants`) and the fee schedules."""

    async def facts(self, tenant_id: UUID) -> SetupFacts: ...


class EdiHouses:
    """`HouseChooser`: the organization's own choice, else this environment's clearinghouse."""

    def __init__(
        self,
        store: EdiStore,
        houses: Mapping[str, Clearinghouse],
        *,
        default_name: str,
        default_house: Clearinghouse | None,
    ) -> None:
        self._store = store
        self._houses = houses
        self._default_name = default_name
        self._default = default_house

    @property
    def available(self) -> Mapping[str, Clearinghouse]:
        return self._houses

    @property
    def default_name(self) -> str:
        return self._default_name if self._default is not None else ""

    async def house_for(self, tenant_id: UUID) -> tuple[str, Clearinghouse | None]:
        setup = await self._store.setup(tenant_id)
        choice: ClearinghouseChoice = setup.clearinghouse if setup is not None else ""
        if choice == "":
            return self._default_name, self._default
        if choice in ("none", "files"):
            return choice, None
        return choice, self._houses.get(choice)


class AcceptedNarratives(Protocol):
    """`coding.ClaimCodingService.line_narratives`: by claim line id."""

    async def line_narratives(self, tenant_id: UUID, claim_id: UUID) -> dict[UUID, str]: ...


class EdiDetails:
    """`DetailsSource`: a claim's details from what its paper form would print, the
    organization's submitter identity and the payer's setup."""

    def __init__(
        self,
        store: EdiStore,
        facts: FormFacts,
        forms: PayerForms,
        narratives: Narratives | None = None,
        clinical: ClinicalSource | None = None,
        accepted: AcceptedNarratives | None = None,
    ) -> None:
        self._store = store
        self._facts = facts
        self._forms = forms
        self._narratives = narratives
        self._clinical = clinical
        # Narratives a person accepted for a claim's lines (workstream 15).
        self._accepted = accepted

    async def line_notes(self, tenant_id: UUID, charge_ids: Sequence[UUID]) -> dict[UUID, str]:
        """`LineNotes`: each line's claim note from the fee line that priced it."""
        if self._narratives is None or not charge_ids:
            return {}
        return await self._narratives.narratives(tenant_id, charge_ids)

    async def claim_line_notes(self, tenant_id: UUID, claim_id: UUID) -> dict[UUID, str]:
        """`ClaimLineNotes`: the narrative accepted for each line, by line id."""
        if self._accepted is None:
            return {}
        return await self._accepted.line_narratives(tenant_id, claim_id)

    async def details(self, tenant_id: UUID, claim: Claim) -> ClaimDetails | None:
        facts = await self._facts.facts(tenant_id, claim)
        form = await self._forms.payer_form(tenant_id, claim.payer_id) if claim.payer_id else None
        found = claim_details(
            facts,
            setup=await self._store.setup(tenant_id),
            payer_form=form,
            edi_payer_id=form.edi_payer_id if form else "",
            filing_code=form.filing_code if form else "",
        )
        if self._clinical is None:
            return found
        answers = await self._clinical.clinical(tenant_id, claim.id)
        if answers is None:
            return found
        return replace(
            found,
            onset_date=answers.onset_date,
            last_seen_date=answers.last_seen_date,
            paperwork=tuple(
                ClaimPaperwork(p.report_type, p.sent_by, p.control) for p in answers.paperwork
            ),
        )


@dataclass(frozen=True, slots=True)
class HouseOption:
    choice: str
    label: str
    connected: bool


@dataclass(frozen=True, slots=True)
class SetupView:
    setup: ClearinghouseSetup
    options: tuple[HouseOption, ...]
    in_use: str
    """The clearinghouse claims go through now ("" none)."""
    connected: bool
    files_possible: bool


@dataclass(frozen=True, slots=True)
class ClaimFileResult:
    files: tuple[EdiFileRecord, ...]
    skipped: tuple[str, ...]
    """Claims left out and why, in plain English."""


class EdiService:
    def __init__(
        self,
        store: EdiStore,
        remittances: RemittanceService,
        remittance_store: RemittanceStore,
        claim_store: ClaimStore,
        claims: ClaimService,
        houses: EdiHouses,
        *,
        translator: EdiTranslator | None = None,
        roles: Roles | None = None,
        setup_reader: SetupReader | None = None,
        enrollments: EnrollmentPolicies | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._enrollments = enrollments
        self._store = store
        self._remittances = remittances
        self._rstore = remittance_store
        self._claim_store = claim_store
        self._claims = claims
        self._houses = houses
        self._translator = translator
        self._roles = roles
        self._setup_reader = setup_reader
        self._now = now
        self._new_id = new_id

    # ---- setup -----------------------------------------------------------------------

    async def setup(self, tenant_id: UUID) -> SetupView:
        setup = await self._store.setup(tenant_id) or ClearinghouseSetup(
            tenant_id=tenant_id, updated_at=self._now()
        )
        options = [
            HouseOption(
                "",
                CHOICE_LABEL[""]
                + (
                    f" ({CHOICE_LABEL.get(self._houses.default_name, '')})"
                    if self._houses.default_name
                    else " (none)"
                ),
                bool(self._houses.default_name),
            ),
            HouseOption("none", CHOICE_LABEL["none"], True),
            HouseOption("files", CHOICE_LABEL["files"], self._translator is not None),
        ]
        for name in ("optum", "availity", "esolutions", "sftp", "fake"):
            if name == "fake" and name not in self._houses.available:
                continue
            options.append(HouseOption(name, CHOICE_LABEL[name], name in self._houses.available))
        in_use, house = await self._houses.house_for(tenant_id)
        return SetupView(
            setup=setup,
            options=tuple(options),
            in_use=in_use if (house is not None or in_use == "files") else "",
            connected=house is not None,
            files_possible=self._translator is not None,
        )

    async def save_setup(self, tenant_id: UUID, by: UUID, setup: ClearinghouseSetup) -> SetupView:
        cleaned = clean_setup(
            replace(setup, tenant_id=tenant_id, updated_at=self._now(), updated_by=by)
        )
        if cleaned.clearinghouse == "files" and self._translator is None:
            raise ValidationError("claim files cannot be written here")
        if cleaned.clearinghouse == "fake" and "fake" not in self._houses.available:
            raise ValidationError("the local test clearinghouse is only on a developer's machine")
        await self._store.save_setup(cleaned)
        return await self.setup(tenant_id)

    async def options(self, tenant_id: UUID) -> BillingOptions:
        return await self._store.options(tenant_id) or BillingOptions(
            tenant_id=tenant_id, updated_at=self._now()
        )

    async def save_options(
        self, tenant_id: UUID, by: UUID, options: BillingOptions
    ) -> BillingOptions:
        modifier = options.default_modifier.strip()
        cleaned = clean_modifiers([modifier], "the default modifier") if modifier else ()
        saved = replace(
            options,
            tenant_id=tenant_id,
            updated_at=self._now(),
            updated_by=by,
            default_modifier=cleaned[0] if cleaned else "",
        )
        await self._store.save_options(saved)
        return saved

    async def release_clean(self, tenant_id: UUID) -> int:
        """The job, when the organization turned it on: every ready claim that passes its
        checks and is not held is released for sending, in the name of the person who
        turned the option on. Off by default: a person releases each claim."""
        options = await self._store.options(tenant_id)
        if options is None or not options.release_clean_claims or options.updated_by is None:
            return 0
        if not await self._claims.sends_electronically(tenant_id):
            return 0
        found, _total = await self._claim_store.claims(
            tenant_id,
            status="ready",
            contact_id=None,
            order_id=None,
            payer_id=None,
            limit=1000,
            offset=0,
        )
        released = 0
        for claim in found:
            if claim.queued_at is not None or await self._claims.held(tenant_id, claim.id):
                continue
            try:
                await self._claims.submit(tenant_id, options.updated_by, claim.id, how="electronic")
            except ConflictError, ValidationError:
                continue
            released += 1
        return released

    async def setup_check(self, tenant_id: UUID) -> list[SetupCheck]:
        """The missing-setup check: what billing still needs from the organization."""
        facts = (
            await self._setup_reader.facts(tenant_id)
            if self._setup_reader is not None
            else SetupFacts(True, True, True, True)
        )
        setup = await self._store.setup(tenant_id)
        name, house = await self._houses.house_for(tenant_id)
        choice = setup.clearinghouse if setup is not None else ""
        return setup_gaps(
            replace(
                facts,
                clearinghouse=choice,
                environment_connected=house is not None or name == "files",
                submitter_id=bool(setup and setup.submitter_id),
                files_receiver=bool(setup and setup.receiver_id),
            )
        )

    # ---- files -----------------------------------------------------------------------

    async def files(
        self,
        tenant_id: UUID,
        *,
        direction: str | None = None,
        status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[EdiFileRecord], int]:
        if direction not in (None, "", "sent", "received"):
            raise ValidationError("a file is sent or received")
        return await self._store.files(
            tenant_id,
            direction=direction or None,
            status=status or None,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def file(self, tenant_id: UUID, file_id: UUID) -> EdiFileRecord:
        found = await self._store.file(tenant_id, file_id)
        if found is None:
            raise NotFoundError("file not found")
        return found

    async def download(self, tenant_id: UUID, file_id: UUID) -> tuple[EdiFileRecord, str]:
        record = await self.file(tenant_id, file_id)
        content = await self._store.content(tenant_id, file_id)
        if content is None:
            raise NotFoundError("file not found")
        return record, content

    async def _control(self, tenant_id: UUID) -> int:
        number = await self._rstore.next_number(tenant_id, "EDI")
        digits = "".join(ch for ch in number if ch.isdigit())
        return max(1, int(digits or "1") % 1_000_000_000)

    async def make_claim_files(
        self, tenant_id: UUID, by: UUID, claim_ids: Sequence[UUID] = ()
    ) -> ClaimFileResult:
        """An 837 file of the claims released for sending (all, or those named), one file per
        form (professional, institutional), ready for a person to download and upload on
        the clearinghouse's website. The claims count as sent only when that person says
        they uploaded the file."""
        if self._translator is None:
            raise ValidationError("claim files cannot be written here")
        setup = await self._store.setup(tenant_id)
        if setup is None or setup.clearinghouse != "files":
            raise ConflictError("choose claim files as the clearinghouse first")
        if not setup.submitter_id or not setup.receiver_id:
            raise ValidationError("set the submitter id and the clearinghouse's receiver id first")
        found, _total = await self._claim_store.claims(
            tenant_id,
            status="ready",
            contact_id=None,
            order_id=None,
            payer_id=None,
            limit=5000,
            offset=0,
        )
        wanted = set(claim_ids)
        waiting = await self._store.claims_waiting_in_files(tenant_id)
        skipped: list[str] = []
        by_form: dict[str, list[tuple[Claim, OutgoingClaim]]] = {}
        for claim in found:
            if wanted and claim.id not in wanted:
                continue
            if claim.queued_at is None:
                if wanted:
                    skipped.append(f"{claim.number}: not released for sending")
                continue
            if claim.id in waiting:
                skipped.append(f"{claim.number}: already in a file waiting to be uploaded")
                continue
            if await self._claims.held(tenant_id, claim.id):
                skipped.append(f"{claim.number}: on hold")
                continue
            stop = await self._claims.route_stop(tenant_id, claim.id)
            if stop:
                skipped.append(f"{claim.number}: {stop}")
                continue
            outgoing = await self._remittances.outgoing(claim)
            details = outgoing.details
            if details is None:
                skipped.append(f"{claim.number}: its details could not be read")
                continue
            missing = missing_details(details)
            if missing:
                skipped.append(f"{claim.number}: missing {', '.join(missing)}")
                continue
            by_form.setdefault(details.form, []).append((claim, outgoing))
        made: list[EdiFileRecord] = []
        for form, group in sorted(by_form.items()):
            control = await self._control(tenant_id)
            now = self._now()
            try:
                content = self._translator.write_claims(
                    [o for _c, o in group],
                    envelope=EdiEnvelope(
                        sender_id=setup.submitter_id,
                        receiver_id=setup.receiver_id,
                        control_number=control,
                        created_at=now,
                        usage=setup.usage,
                        receiver_name=setup.receiver_name,
                    ),
                )
            except ValueError as error:
                skipped.extend(f"{c.number}: {error}" for c, _o in group)
                continue
            kind = "837I" if form == "institutional" else "837P"
            record = EdiFileRecord(
                id=self._new_id(),
                tenant_id=tenant_id,
                direction="sent",
                kind=kind,
                name=file_name(kind, control, now),
                status="ready",
                created_at=now,
                size=len(content.encode("utf-8")),
                clearinghouse="files",
                claim_ids=tuple(c.id for c, _o in group),
                control_number=f"{control:09d}",
                summary=f"{len(group)} claims, {sum(c.total_cents for c, _o in group)} cents",
                by_user=by,
            )
            await self._store.add_file(record, content)
            made.append(record)
        if not made and not skipped:
            raise ConflictError("no claim is released for sending")
        return ClaimFileResult(files=tuple(made), skipped=tuple(skipped))

    async def mark_uploaded(self, tenant_id: UUID, by: UUID, file_id: UUID) -> EdiFileRecord:
        """A person says they uploaded the claim file: its claims are sent, as one batch."""
        record = await self._store.lock_file(tenant_id, file_id)
        if record is None:
            raise NotFoundError("file not found")
        if record.direction != "sent" or record.status != "ready":
            raise ConflictError("only a claim file waiting to be uploaded can be marked uploaded")
        sent: list[UUID] = []
        total = 0
        for claim_id in record.claim_ids:
            claim = await self._claim_store.get_claim(tenant_id, claim_id)
            if claim is None or claim.status != "ready" or claim.queued_at is None:
                continue
            await self._claims.mark_sent(tenant_id, claim_id)
            sent.append(claim_id)
            total += claim.total_cents
        batch = Batch(
            id=self._new_id(),
            tenant_id=tenant_id,
            number=await self._rstore.next_number(tenant_id, "BAT"),
            clearinghouse="files",
            status="sent",
            created_at=self._now(),
            claim_ids=tuple(sent),
            reference=record.name,
            total_cents=total,
        )
        await self._rstore.add_batch(batch)
        saved = replace(
            record,
            status="uploaded",
            batch_id=batch.id,
            uploaded_at=self._now(),
            uploaded_by=by,
            summary=f"{record.summary}; {len(sent)} sent",
        )
        await self._store.save_file(saved)
        return saved

    async def withdraw(self, tenant_id: UUID, by: UUID, file_id: UUID) -> EdiFileRecord:
        """A claim file not uploaded after all: its claims may go in a new file."""
        record = await self._store.lock_file(tenant_id, file_id)
        if record is None:
            raise NotFoundError("file not found")
        if record.direction != "sent" or record.status != "ready":
            raise ConflictError("only a claim file waiting to be uploaded can be withdrawn")
        saved = replace(record, status="failed", summary=f"{record.summary}; withdrawn")
        await self._store.save_file(saved)
        return saved

    async def keep_sent(self, tenant_id: UUID, batch: Batch, content: str) -> None:
        """A file a clearinghouse adapter sent for a batch, kept as it went."""
        readout = self._translator.read(content) if self._translator is not None else None
        kind = readout.kind if readout is not None else "837"
        await self._store.add_file(
            EdiFileRecord(
                id=self._new_id(),
                tenant_id=tenant_id,
                direction="sent",
                kind=kind,
                name=f"{batch.number}.x12",
                status="kept",
                created_at=self._now(),
                size=len(content.encode("utf-8")),
                clearinghouse=batch.clearinghouse,
                batch_id=batch.id,
                claim_ids=batch.claim_ids,
                control_number=readout.control_number if readout is not None else "",
                summary=f"{len(batch.claim_ids)} claims sent",
            ),
            content,
        )

    async def upload(self, tenant_id: UUID, by: UUID, name: str, data: bytes) -> EdiFileRecord:
        """A response file (999, 277, 835) a person downloaded from the clearinghouse."""
        if self._translator is None:
            raise ValidationError("files cannot be read here")
        cleaned, text = clean_upload(name, data)
        readout = self._translator.read(text)
        record = EdiFileRecord(
            id=self._new_id(),
            tenant_id=tenant_id,
            direction="received",
            kind=readout.kind,
            name=cleaned,
            status="failed",
            created_at=self._now(),
            size=len(data),
            control_number=readout.control_number,
            by_user=by,
        )
        await self._store.add_file(record, text)
        return await self._apply(record, readout, by)

    async def run_again(self, tenant_id: UUID, by: UUID, file_id: UUID) -> EdiFileRecord:
        """Read a received file again: what it says is applied once."""
        if self._translator is None:
            raise ValidationError("files cannot be read here")
        record = await self._store.lock_file(tenant_id, file_id)
        if record is None:
            raise NotFoundError("file not found")
        if record.direction != "received":
            raise ConflictError("only a received file is run again")
        content = await self._store.content(tenant_id, file_id)
        if content is None:
            raise NotFoundError("file not found")
        return await self._apply(record, self._translator.read(content), by)

    async def _apply(
        self, record: EdiFileRecord, readout: EdiReadout, by: UUID | None
    ) -> EdiFileRecord:
        tenant_id = record.tenant_id
        notes: list[str] = []
        acks = statuses = posted = received = unknown = 0
        for ack in readout.acknowledgements:
            if await self._remittances.apply_acknowledgement(tenant_id, ack):
                acks += 1
            else:
                unknown += 1
        for answer in readout.statuses:
            claim = await self._claim_store.claim_by_number(tenant_id, answer.claim_number)
            if claim is None:
                unknown += 1
                continue
            if await self._keep_status(
                tenant_id,
                claim.id,
                category=answer.category,
                code=answer.status_code,
                at=answer.at,
                source="file",
                payer_claim_number=answer.payer_claim_number,
                paid_cents=answer.paid_cents,
                message=answer.message,
            ):
                statuses += 1
        for remittance in readout.remittances:
            saved = await self._remittances.receive(
                tenant_id, remittance, source="clearinghouse", by=by
            )
            if saved.edi_file_id is None:
                saved = replace(saved, edi_file_id=record.id)
                await self._rstore.save_remittance(saved)
            received += 1
            if saved.status == "received":
                await self._remittances.post(tenant_id, by, saved.id)
                posted += 1
        for functional in readout.functional:
            notes.append(
                f"file {functional.group_control or '?'} {functional.state.replace('_', ' ')}"
                + (f" ({len(functional.errors)} errors)" if functional.errors else "")
            )
        if readout.enrollments:
            notes.append(f"{len(readout.enrollments)} enrollment members: import it under coverage")
        if readout.claims:
            notes.append(f"a claim file of {readout.claims} claims, nothing to apply")
        if acks:
            notes.append(f"{acks} acknowledgements")
        if statuses:
            notes.append(f"{statuses} status answers")
        if received:
            notes.append(f"{received} remittances, {posted} posted now")
        if unknown:
            notes.append(f"{unknown} for claims not known here")
        notes.extend(readout.problems[:5])
        read_any = bool(
            acks
            or statuses
            or received
            or readout.functional
            or readout.enrollments
            or readout.claims
        )
        saved = replace(
            record,
            kind=readout.kind,
            status="processed" if read_any or not readout.problems else "failed",
            summary="; ".join(notes)[:1000] or "nothing to apply",
            processed_at=self._now(),
        )
        await self._store.save_file(saved)
        return saved

    async def _keep_status(
        self,
        tenant_id: UUID,
        claim_id: UUID,
        *,
        category: str,
        code: str,
        at: datetime,
        source: str,
        payer_claim_number: str,
        paid_cents: int | None,
        message: str,
    ) -> bool:
        known = await self._store.claim_statuses(tenant_id, claim_id)
        if any(k.category == category and k.status_code == code and k.at == at for k in known):
            return False
        await self._store.add_claim_status(
            ClaimStatusRecord(
                id=self._new_id(),
                tenant_id=tenant_id,
                claim_id=claim_id,
                category=category[:4],
                status_code=code[:10],
                at=at,
                source=source,
                payer_claim_number=payer_claim_number[:60],
                paid_cents=paid_cents,
                message=message[:300],
            )
        )
        return True

    async def claim_statuses(self, tenant_id: UUID, claim_id: UUID) -> list[ClaimStatusRecord]:
        return await self._store.claim_statuses(tenant_id, claim_id)

    # ---- 834 enrollment ----------------------------------------------------------------

    async def enrollment(self, tenant_id: UUID, file_id: UUID) -> list[EnrollmentStep]:
        """What an 834 file asks of the organization's policies, member by member."""
        if self._enrollments is None or self._translator is None:
            raise ConflictError("enrollment files are not set up")
        _record, content = await self.download(tenant_id, file_id)
        readout = self._translator.read(content)
        if readout.kind != "834" or not readout.enrollments:
            raise ValidationError("this is not an 834 enrollment file")
        return await plan(self._enrollments, tenant_id, readout.enrollments, self._now().date())

    async def apply_enrollment(
        self, tenant_id: UUID, by: UUID, file_id: UUID, chosen: Sequence[int]
    ) -> list[EnrollmentStep]:
        """Does the steps a person chose; returns those done."""
        steps = await self.enrollment(tenant_id, file_id)
        assert self._enrollments is not None
        return await apply_steps(self._enrollments, tenant_id, by, steps, chosen)

    # ---- jobs ------------------------------------------------------------------------

    async def fetch_responses(self, tenant_id: UUID) -> int:
        """The job: response files the clearinghouse holds, each kept and read once."""
        name, house = await self._houses.house_for(tenant_id)
        if not isinstance(house, ResponseFiles) or self._translator is None:
            return 0
        after = await self._rstore.cursor(tenant_id, RESPONSES)
        got = await asyncio.to_thread(partial(house.responses, account=str(tenant_id), after=after))
        taken = 0
        for found in got:
            if not await self._store.received_named(tenant_id, name, found.name):
                readout = self._translator.read(found.content)
                record = EdiFileRecord(
                    id=self._new_id(),
                    tenant_id=tenant_id,
                    direction="received",
                    kind=readout.kind,
                    name=found.name[:120] or "response.x12",
                    status="failed",
                    created_at=self._now(),
                    size=len(found.content.encode("utf-8")),
                    clearinghouse=name,
                    control_number=readout.control_number,
                )
                await self._store.add_file(record, found.content)
                await self._apply(record, readout, None)
                taken += 1
            await self._rstore.save_cursor(tenant_id, RESPONSES, found.name)
        return taken

    async def request_statuses(self, tenant_id: UUID) -> int:
        """The job: ask payers (276) about claims sent long enough ago with no answer since,
        when the organization turned it on and its clearinghouse can ask."""
        setup = await self._store.setup(tenant_id)
        if setup is None or not setup.status_requests:
            return 0
        _name, house = await self._houses.house_for(tenant_id)
        if not isinstance(house, ClaimStatusChecker):
            return 0
        cutoff = self._now() - timedelta(days=setup.status_after_days)
        waiting: list[Claim] = []
        for status in ("submitted", "accepted"):
            found, _total = await self._claim_store.claims(
                tenant_id,
                status=status,
                contact_id=None,
                order_id=None,
                payer_id=None,
                limit=1000,
                offset=0,
            )
            waiting.extend(c for c in found if c.submitted_at and c.submitted_at <= cutoff)
        last = await self._store.last_status_at(tenant_id, [c.id for c in waiting])
        due = [c for c in waiting if last.get(c.id) is None or last[c.id] <= cutoff]
        requests: list[ClaimStatusRequest] = []
        for claim in due[:STATUS_BATCH]:
            outgoing = await self._remittances.outgoing(claim)
            details = outgoing.details
            if details is None or not outgoing.lines:
                continue
            requests.append(
                ClaimStatusRequest(
                    claim_number=claim.number,
                    payer_id=details.payer_claim_id or claim.payer_id,
                    payer_name=details.payer_name,
                    billing_name=claim.billing_name,
                    billing_npi=claim.billing_npi,
                    billing_tax_id=outgoing.billing_tax_id,
                    member_id=outgoing.member_id,
                    subscriber=details.subscriber,
                    patient=details.patient if details.relationship != "18" else None,
                    total_cents=claim.total_cents,
                    service_from=min(x.service_from for x in outgoing.lines),
                    service_to=max(x.service_to for x in outgoing.lines),
                    payer_claim_number=claim.payer_claim_number,
                )
            )
        if not requests:
            return 0
        try:
            answers = await asyncio.to_thread(
                partial(house.request_status, account=str(tenant_id), requests=requests)
            )
        except OutsideSystemError:
            return 0
        kept = 0
        for answer in answers:
            claim = await self._claim_store.claim_by_number(tenant_id, answer.claim_number)
            if claim is None:
                continue
            if await self._keep_status(
                tenant_id,
                claim.id,
                category=answer.category,
                code=answer.status_code,
                at=answer.at,
                source="request",
                payer_claim_number=answer.payer_claim_number,
                paid_cents=answer.paid_cents,
                message=answer.message,
            ):
                kept += 1
        return kept

    async def validate(self, tenant_id: UUID, claim_id: UUID) -> list[str]:
        """The clearinghouse's own scrub of one claim, sending nothing to a payer."""
        claim = await self._claim_store.get_claim(tenant_id, claim_id)
        if claim is None:
            raise NotFoundError("claim not found")
        _name, house = await self._houses.house_for(tenant_id)
        if not isinstance(house, ClaimValidator):
            raise ConflictError("the clearinghouse in use has no check of its own")
        outgoing = await self._remittances.outgoing(claim)
        try:
            found = await asyncio.to_thread(
                partial(house.validate, account=str(tenant_id), claim=outgoing)
            )
        except OutsideSystemError as error:
            raise ConflictError(f"the clearinghouse could not check it: {error}") from error
        return [str(x)[:300] for x in found]

    # ---- deposits --------------------------------------------------------------------

    async def reopen_deposit(
        self, tenant_id: UUID, by: UUID, deposit_id: UUID, reason: str
    ) -> Deposit:
        """A closed deposit opened again, by an owner or admin, with a reason, when the
        organization allows it. Each reopening is kept."""
        options = await self.options(tenant_id)
        if not options.deposit_reopen:
            raise ConflictError("this organization does not reopen closed deposits")
        role = await self._roles.role(tenant_id, by) if self._roles is not None else None
        if role not in REOPEN_ROLES:
            raise PermissionDeniedError("only an owner or admin reopens a deposit")
        why = clean_note(reason)
        if not why:
            raise ValidationError("say why the deposit is reopened")
        deposit = await self._rstore.lock_deposit(tenant_id, deposit_id)
        if deposit is None or deposit.tenant_id != tenant_id:
            raise NotFoundError("deposit not found")
        if deposit.status != "closed":
            raise ConflictError("the deposit is open")
        reopened = replace(deposit, status="open", closed_at=None, closed_by=None)
        await self._rstore.save_deposit(reopened)
        await self._store.add_reopening(
            DepositReopening(
                id=self._new_id(),
                tenant_id=tenant_id,
                deposit_id=deposit.id,
                reason=why,
                by_user=by,
                at=self._now(),
            )
        )
        return reopened

    async def reopenings(self, tenant_id: UUID, deposit_id: UUID) -> list[DepositReopening]:
        return await self._store.reopenings(tenant_id, deposit_id)
