"""Intake's referral and document options on the screens (wave 3, builder G).

- The organization's options, with a preview before a change and an audit record after.
  Only an owner or an administrator changes them.
- What was noticed on each fax (urgency, handwriting, language, missing pages, the
  referral source).
- Receipt confirmations: drafts a person sends or cancels. A send asks the organization's
  contact rules for the office first, then goes through the outgoing fax.
- "Documents not needed": a person marks a document the order lacks as not needed, with a
  reason; the checks run again; the audit log keeps who, when and why.
- The retention job: what it would delete, running it, and its runs.
- The eligibility report of an order as a PDF, with the patient's share worked out from the
  organization's fee schedule.
- Same or Similar and prior authorization, payer by payer.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from uuid import UUID

from connect.integrations.ports import Attachment, FaxSender, OutsideSystemError
from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.engine import Engine
from connect.modules.intake.application.ports import Directory, Rules, Store
from connect.modules.intake.application.referral_ports import (
    FileRemover,
    FlagStore,
    OptionsStore,
    ReceiptGate,
    ReceiptStore,
    ReportPrinter,
    RetentionRun,
    RetentionStore,
)
from connect.modules.intake.domain.accuracy import conflicts_of
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.doctor_request import RequestEdits
from connect.modules.intake.domain.document_flags import (
    LANGUAGE_LABEL,
    DocumentFlags,
    phone_digits,
)
from connect.modules.intake.domain.npi_lookup import NPI_LOOKUP_RULES
from connect.modules.intake.domain.options import (
    NOT_NEEDED_PREFIX,
    FeeFlag,
    IntakeOptions,
    OpenFax,
    PayerApplicability,
    PayerFacts,
    PreviewLine,
    RetentionCount,
    applicability,
    case_due,
    changed,
    clean_options,
    fax_due,
    not_needed_problem,
    options_json,
)
from connect.modules.intake.domain.options import preview as preview_change
from connect.modules.intake.domain.receipts import Receipt
from connect.modules.intake.domain.rules import RULES_OWNER, allowed_amounts, patient_estimate
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.ids import new_id

RETENTION_BATCH = 200
"""Faxes and orders looked at per kind in one run. The rest go on the next run."""


@dataclass(frozen=True, slots=True)
class OptionsView:
    options: IntakeOptions
    origin: str
    """`today`: nothing saved, so every option is off. `saved`: the organization's own."""


@dataclass(frozen=True, slots=True)
class RetentionPlan:
    faxes: tuple[UUID, ...]
    orders: tuple[UUID, ...]


def _money(cents: int | None) -> str:
    return "Not given" if cents is None else f"${cents / 100:,.2f}"


def _yes_no(value: bool | None) -> str:
    return "Not given" if value is None else "Yes" if value else "No"


class ReferralDesk:
    def __init__(
        self,
        store: Store,
        engine: Engine,
        options: OptionsStore | None,
        *,
        flags: FlagStore | None = None,
        receipts: ReceiptStore | None = None,
        retention: RetentionStore | None = None,
        files: FileRemover | None = None,
        gate: ReceiptGate | None = None,
        fax: FaxSender | None = None,
        printer: ReportPrinter | None = None,
        audit: AuditLog | None = None,
    ) -> None:
        self._store = store
        self._engine = engine
        self._options = options
        self._flags = flags
        self._receipts = receipts
        self._retention = retention
        self._files = files
        self._gate = gate
        self._fax = fax
        self._printer = printer
        self._audit = audit

    # ---- options ----------------------------------------------------------------------

    def _kept(self) -> OptionsStore:
        if self._options is None:
            raise ServiceUnavailableError("Intake's referral options are not set up here")
        return self._options

    async def view(self, tenant_id: UUID) -> OptionsView:
        found = await self._kept().get(tenant_id)
        return OptionsView(found or IntakeOptions(), "saved" if found is not None else "today")

    async def _open_faxes(self, tenant_id: UUID) -> list[OpenFax]:
        found: list[OpenFax] = []
        cases = [
            case
            for case in await self._store.work_cases(tenant_id, finished_limit=0)
            if case.state not in ("done", "closed")
        ]
        by_fax: dict[UUID, list[Case]] = {}
        for case in cases:
            by_fax.setdefault(case.fax_id, []).append(case)
        faxes = await self._store.get_faxes(tenant_id, list(by_fax))
        flags = await self._flags.many(tenant_id, list(by_fax)) if self._flags else {}
        for fax in faxes:
            mine = by_fax.get(fax.id, [])
            noticed = flags.get(fax.id)
            found.append(
                OpenFax(
                    numbers=tuple(case.number for case in mine),
                    urgent=noticed is not None and noticed.urgent,
                    priority_set=any(case.priority for case in mine),
                    copy_route=fax.source != "email",
                    sender_known=noticed is not None
                    and noticed.referral is not None
                    and noticed.referral.known,
                )
            )
        return found

    async def preview(self, tenant_id: UUID, proposed: IntakeOptions) -> tuple[PreviewLine, ...]:
        """What saving `proposed` would do. Nothing is changed."""
        current = (await self.view(tenant_id)).options
        cleaned = clean_options(proposed)
        plan = await self.retention_plan(tenant_id, cleaned) if cleaned.retention else None
        count = RetentionCount(len(plan.faxes), len(plan.orders)) if plan else RetentionCount()
        return preview_change(current, cleaned, await self._open_faxes(tenant_id), count)

    async def save(
        self, tenant_id: UUID, actor: Actor, proposed: IntakeOptions, *, now: datetime
    ) -> tuple[OptionsView, tuple[PreviewLine, ...]]:
        """Save the options (owner or administrator). Audited with what changed."""
        if not actor.administrator:
            raise PermissionDeniedError(
                "only an owner or an administrator changes Intake's referral options"
            )
        cleaned = clean_options(proposed)
        before = (await self.view(tenant_id)).options
        lines = await self.preview(tenant_id, cleaned)
        await self._kept().save(tenant_id, cleaned, at=now, by=actor.user_id)
        names = changed(before, cleaned)
        if self._audit is not None and names:
            data = options_json(cleaned)
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=actor.user_id,
                    action="intake.options_changed",
                    target_type="intake_options",
                    target_id=str(tenant_id),
                    detail={
                        "changed": ",".join(names)[:500],
                        **{key: value for key, value in data.items() if isinstance(value, bool)},
                        "fax_days": cleaned.fax_days,
                        "case_days": cleaned.case_days,
                        "same_similar_not_applicable": len(cleaned.same_similar_not_applicable),
                    },
                )
            )
        return await self.view(tenant_id), lines

    # ---- flags ------------------------------------------------------------------------

    async def flags(self, tenant_id: UUID, fax_ids: Sequence[UUID]) -> dict[UUID, DocumentFlags]:
        if self._flags is None:
            return {}
        return await self._flags.many(tenant_id, list(fax_ids)[:500])

    async def case_flags(self, tenant_id: UUID, case_id: UUID) -> DocumentFlags | None:
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        if self._flags is None:
            return None
        return await self._flags.get(tenant_id, case.fax_id)

    # ---- receipt confirmations --------------------------------------------------------

    def _receipt_store(self) -> ReceiptStore:
        if self._receipts is None:
            raise ServiceUnavailableError("receipt confirmations are not set up here")
        return self._receipts

    async def receipts(self, tenant_id: UUID, state: str = "") -> list[Receipt]:
        return await self._receipt_store().listed(tenant_id, state=state, limit=200)

    async def _draft(self, tenant_id: UUID, receipt_id: UUID) -> Receipt:
        found = await self._receipt_store().get(tenant_id, receipt_id)
        if found is None:
            raise NotFoundError("receipt confirmation not found")
        if found.state != "draft":
            raise ConflictError("this receipt confirmation was already settled")
        return found

    async def send_receipt(
        self, tenant_id: UUID, receipt_id: UUID, actor: Actor, *, now: datetime
    ) -> Receipt:
        """A person sends a drafted receipt confirmation. The organization's contact rules
        for the office are asked first; a refusal is kept as `blocked` with its reason.
        The fax goes out once: the receipt's id is the send's idempotency key."""
        receipt = await self._draft(tenant_id, receipt_id)
        if not (await self._engine.intake_options(tenant_id)).receipt_confirmation:
            raise ConflictError("receipt confirmations are switched off for your organization")
        if self._gate is None or self._fax is None:
            raise ServiceUnavailableError("the outgoing fax is not connected")
        allowed, why = await self._gate.may_fax(tenant_id, receipt.to_number)
        if not allowed:
            settled = replace(
                receipt,
                state="blocked",
                problem=why[:300],
                decided_at=now,
                decided_by=actor.user_id,
            )
        else:
            try:
                reference = self._fax.send(
                    to_number=receipt.to_number,
                    subject="Referral received",
                    body=receipt.words,
                    idempotency_key=f"intake-receipt:{receipt.id}",
                    attachment=self._attachment(receipt),
                )
            except OutsideSystemError as error:
                settled = replace(
                    receipt,
                    state="failed",
                    problem=str(error)[:300],
                    decided_at=now,
                    decided_by=actor.user_id,
                )
            else:
                settled = replace(
                    receipt,
                    state="sent",
                    sent_reference=reference[:200],
                    decided_at=now,
                    decided_by=actor.user_id,
                )
        await self._receipt_store().save(settled)
        await self._record(
            actor, "intake.receipt_" + settled.state, "intake_receipt", str(receipt.id)
        )
        return settled

    def _attachment(self, receipt: Receipt) -> Attachment | None:
        if self._printer is None:
            return None
        data = self._printer.report(
            "Referral received", (("", (("", receipt.words), ("Reference", receipt.reference))),)
        )
        return Attachment(
            name=f"referral-received-{receipt.reference}.pdf",
            content_type="application/pdf",
            data=data,
        )

    async def cancel_receipt(
        self, tenant_id: UUID, receipt_id: UUID, actor: Actor, *, now: datetime
    ) -> Receipt:
        receipt = await self._draft(tenant_id, receipt_id)
        settled = replace(receipt, state="cancelled", decided_at=now, decided_by=actor.user_id)
        await self._receipt_store().save(settled)
        await self._record(actor, "intake.receipt_cancelled", "intake_receipt", str(receipt.id))
        return settled

    async def _record(self, actor: Actor, action: str, target: str, target_id: str) -> None:
        if self._audit is not None:
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=actor.user_id,
                    action=action,
                    target_type=target,
                    target_id=target_id,
                )
            )

    # ---- documents not needed -----------------------------------------------------------

    async def documents_not_needed(
        self, tenant_id: UUID, case_id: UUID, requirements: Sequence[str], reason: str, actor: Actor
    ) -> Case:
        """A person says documents the order lacks are not needed, with the reason. Each is
        kept as a mark ("met: Not needed: ...") that Intake never overwrites; the checks run
        again; the audit log keeps who, when, which and why. Only when appropriate: a
        document still missing, never the written order itself, never on a finished order."""
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        wanted = list(dict.fromkeys(item.strip() for item in requirements if item.strip()))
        if not wanted:
            raise ValidationError("name the documents that are not needed")
        finished = case.state in ("done", "closed")
        why = " ".join(reason.split())[:400]
        for requirement in wanted:
            check = next((c for c in case.checks if c.id == requirement), None)
            if check is None:
                raise ValidationError("that requirement is not checked on this order")
            problem = not_needed_problem(check.kind, check.key, check.outcome, why, finished)
            if problem:
                raise ValidationError(f"{check.label}: {problem}")
        for requirement in wanted:
            case = await self._engine.mark_requirement(
                tenant_id, case_id, requirement, True, f"{NOT_NEEDED_PREFIX}{why}", by=actor.user_id
            )
        if self._audit is not None:
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=actor.user_id,
                    action="intake.documents_not_needed",
                    target_type="intake_case",
                    target_id=str(case_id),
                    detail={"requirements": ",".join(wanted)[:500], "reason": why[:400]},
                )
            )
        return case

    # ---- retention --------------------------------------------------------------------

    def _retention_store(self) -> RetentionStore:
        if self._retention is None:
            raise ServiceUnavailableError("the retention job is not set up here")
        return self._retention

    async def retention_plan(
        self, tenant_id: UUID, options: IntakeOptions, *, now: datetime | None = None
    ) -> RetentionPlan:
        """What a run with these periods would delete now. Nothing is changed."""
        store = self._retention_store()
        at = now or self._engine_now()
        fax_before = at - timedelta(days=options.fax_days)
        case_before = at - timedelta(days=options.case_days)
        fax_ids = await store.old_faxes(tenant_id, fax_before, RETENTION_BATCH)
        faxes = await self._store.get_faxes(tenant_id, fax_ids)
        done = await store.done(tenant_id, "fax", [fax.id for fax in faxes])
        cases_of = await self._store.cases_of_faxes(tenant_id, [fax.id for fax in faxes])
        due_faxes = tuple(
            fax.id
            for fax in faxes
            if fax.id not in done
            and fax_due(
                fax.received_at,
                all(c.state in ("done", "closed") for c in cases_of if c.fax_id == fax.id),
                at,
                options.fax_days,
            )
        )
        case_ids = await store.old_cases(tenant_id, case_before, RETENTION_BATCH)
        cases = await self._store.get_cases(tenant_id, case_ids)
        done_cases = await store.done(tenant_id, "order", [case.id for case in cases])
        due_cases = tuple(
            case.id
            for case in cases
            if case.id not in done_cases
            and case_due(case.state, case.updated_at, at, options.case_days)
        )
        return RetentionPlan(due_faxes, due_cases)

    def _engine_now(self) -> datetime:
        return self._engine._now()  # pyright: ignore[reportPrivateUsage]

    async def run_retention(
        self, tenant_id: UUID, *, by: UUID | None = None, now: datetime | None = None
    ) -> RetentionRun | None:
        """Delete what the retention periods allow: a fax's files (as received, every page
        version and its read words) once every order from it is finished, and a finished
        order's read values. Only while the organization's retention switch is on; None
        when it is off. Each item is deleted once, and the run is audited."""
        options = await self._engine.intake_options(tenant_id)
        if not options.retention:
            return None
        store = self._retention_store()
        at = now or self._engine_now()
        plan = await self.retention_plan(tenant_id, options, now=at)
        run_id = new_id()
        for fax in await self._store.get_faxes(tenant_id, plan.faxes):
            keys = {fax.file_key, f"{fax.file_key}.words.json"}
            for version in await self._store.fax_versions(tenant_id, fax.id):
                keys |= {version.file_key, f"{version.file_key}.words.json"}
            if self._files is not None:
                for key in sorted(keys):
                    try:
                        await self._files.delete(key=key)
                    except Exception:  # a file already gone is not an error
                        continue
            await store.mark(tenant_id, "fax", fax.id, run_id)
        for case in await self._store.get_cases(tenant_id, plan.orders):
            await self._store.save_case(
                replace(
                    case,
                    values=(),
                    eligibility_facts={},
                    index_draft=None,
                    doctor_request=RequestEdits(),
                    coverage=replace(case.coverage, raw="") if case.coverage else None,
                )
            )
            await store.mark(tenant_id, "order", case.id, run_id)
        run = RetentionRun(
            id=run_id,
            tenant_id=tenant_id,
            at=at,
            by=by,
            faxes=len(plan.faxes),
            orders=len(plan.orders),
            fax_days=options.fax_days,
            case_days=options.case_days,
        )
        await store.add_run(run)
        if self._audit is not None:
            await self._audit.record(
                AuditRecord(
                    actor_kind="user" if by is not None else "system",
                    actor_id=by,
                    action="intake.retention_run",
                    target_type="intake_retention_run",
                    target_id=str(run_id),
                    detail={
                        "faxes": run.faxes,
                        "orders": run.orders,
                        "fax_days": run.fax_days,
                        "case_days": run.case_days,
                    },
                )
            )
        return run

    async def retention_runs(self, tenant_id: UUID) -> list[RetentionRun]:
        return await self._retention_store().runs(tenant_id)

    # ---- the eligibility report ---------------------------------------------------------

    async def eligibility_lines(
        self, tenant_id: UUID, case_id: UUID
    ) -> tuple[tuple[str, tuple[tuple[str, str], ...]], ...]:
        """The eligibility report of an order, section by section: the payers tried, the
        coverage, the benefits, conflicting benefits, and what the patient owes worked out
        from the organization's fee schedule (the allowed amount for the payer when the
        schedule has it, otherwise the billed charge, and which)."""
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        coverage = case.coverage
        if coverage is None and not case.eligibility_tries:
            raise ConflictError("eligibility has not been checked on this order yet")
        sections: list[tuple[str, tuple[tuple[str, str], ...]]] = [
            ("Order", (("Order", case.number), ("Payer", case.payer_id or "Not known")))
        ]
        if case.eligibility_tries:
            sections.append(
                (
                    "Payers tried",
                    tuple(
                        (try_.payer_name or try_.payer_id, try_.result.replace("_", " "))
                        for try_ in case.eligibility_tries
                    ),
                )
            )
        if coverage is not None:
            sections.append(
                (
                    "Coverage",
                    (
                        ("Active", _yes_no(coverage.active)),
                        ("Covered", _yes_no(coverage.covered)),
                        ("In network", _yes_no(coverage.in_network)),
                        ("Plan", coverage.plan_name or "Not given"),
                        ("Reference", coverage.reference or "Not given"),
                        (
                            "Answered by",
                            "a person by phone" if coverage.source == "phone" else "the payer",
                        ),
                    ),
                )
            )
            sections.append(
                (
                    "Benefits",
                    (
                        ("Deductible left", _money(coverage.deductible_remaining_cents)),
                        (
                            "Co-insurance",
                            "Not given"
                            if coverage.coinsurance_percent is None
                            else f"{coverage.coinsurance_percent:g}%",
                        ),
                        ("Co-payment", _money(coverage.copay_cents)),
                        ("Out-of-pocket left", _money(coverage.out_of_pocket_remaining_cents)),
                    ),
                )
            )
        conflicts = conflicts_of(case.eligibility_facts)
        if conflicts:
            sections.append(
                ("Conflicting benefits (warning)", tuple(("Conflict", text) for text in conflicts))
            )
        if coverage is not None and case.order_id is not None:
            order = await self._store.get_order(tenant_id, case.order_id)
            if order is not None:
                lines = await self._store.fee_lines(tenant_id)
                allowed = allowed_amounts(order.items, coverage.payer_id, order.order_date, lines)
                estimate = patient_estimate(order.items, coverage, allowed)
                if estimate is None:
                    sections.append(
                        (
                            "Patient responsibility",
                            (
                                (
                                    "Estimate",
                                    "A person works it out: the fee schedule or the "
                                    "payer's answer does not give enough.",
                                ),
                            ),
                        )
                    )
                else:
                    sections.append(
                        (
                            "Patient responsibility (from your fee schedule)",
                            (
                                *((label, _money(cents)) for label, cents in estimate.lines),
                                ("Total", _money(estimate.total_cents)),
                                ("Insurance pays", _money(estimate.insurance_cents)),
                                ("Patient owes", _money(estimate.patient_cents)),
                                ("Basis", estimate.basis_label),
                                *(
                                    (("Capped", "At the out-of-pocket left."),)
                                    if estimate.capped
                                    else ()
                                ),
                            ),
                        )
                    )
        return tuple(sections)

    async def eligibility_report(self, tenant_id: UUID, case_id: UUID) -> tuple[str, bytes]:
        """The order's eligibility report as a PDF: the file name and its bytes."""
        if self._printer is None:
            raise ServiceUnavailableError("the report printer is not set up here")
        sections = await self.eligibility_lines(tenant_id, case_id)
        number = sections[0][1][0][1]
        return f"eligibility-{number}.pdf", self._printer.report(
            f"Eligibility report, order {number}", sections
        )

    # ---- Same or Similar and prior authorization, payer by payer -------------------------

    async def payer_applicability(self, tenant_id: UUID) -> tuple[PayerApplicability, ...]:
        payers = await self._engine.payers.all(tenant_id)
        lines = await self._store.fee_lines(tenant_id)
        return applicability(
            [PayerFacts(p.payer_id, p.name, p.medicare, p.active) for p in payers],
            [FeeFlag(line.payer_id, line.hcpcs, line.authorization_required) for line in lines],
            await self._engine.intake_options(tenant_id),
        )


def flag_words(flags: DocumentFlags) -> dict[str, str]:
    """The flags as short words for a list: urgent, pages, handwriting, language, source."""
    found: dict[str, str] = {}
    if flags.urgent:
        found["urgent"] = ", ".join(flags.urgent_words)
    if flags.pages.gap:
        found["pages"] = flags.pages.why
    if flags.handwriting:
        found["handwriting"] = f"{round(flags.handwriting_share * 100)}% of lines"
    if flags.foreign:
        found["language"] = LANGUAGE_LABEL.get(flags.language, flags.language)
    if flags.referral is not None and flags.referral.known:
        found["source"] = flags.referral.label
    return found


class RuleNpiLookup:
    """Implements `NpiRules` with the organization's approved rule sets of the kind
    `npi_registry_first` (kept by `rules`). A rules service that cannot answer says no."""

    def __init__(self, rules: Rules) -> None:
        self._rules = rules

    async def registry_first(self, tenant_id: UUID, npi: str) -> bool:
        try:
            found = await self._rules.resolve(
                tenant_id, RULES_OWNER, NPI_LOOKUP_RULES, {"npi": npi}
            )
        except Exception:  # not registered here, or not reachable: the doctor is asked
            return False
        return found is not None and found.body.get("registry_before_doctor") is True


class DirectoryReceiptGate:
    """Implements `ReceiptGate` from the directory: a receipt confirmation goes only to a
    fax number an active doctor or facility in the directory has on file, and not to one
    that asked for documents by email only (`doctor_contact_preference` E). The contact
    consent in `contacts` (`may_contact`) is about patients and their text, email and call
    channels; an office's fax number is the directory's."""

    def __init__(self, directory: Directory) -> None:
        self._directory = directory

    async def may_fax(self, tenant_id: UUID, number: str) -> tuple[bool, str]:
        digits = phone_digits(number)
        if not digits:
            return False, "not a fax number"
        people = await self._directory.people_like(tenant_id, npi="", phone="", fax=digits)
        places = await self._directory.places_like(tenant_id, npi="", name="", fax=digits)
        entries = [
            (entry.active, entry.contact_preference, phone_digits(entry.fax))
            for entry in (*people, *places)
        ]
        on_file = [entry for entry in entries if entry[2] == digits]
        if not on_file:
            return False, "the number is not on file for anyone in the directory"
        if not any(active for active, _pref, _fax in on_file):
            return False, "the sender is not active in the directory"
        if all(pref.strip().upper() == "E" for _active, pref, _fax in on_file):
            return False, "the sender asked for documents by email only"
        return True, ""
