"""SQL storage for intake, in the tenant's own database.

Patient details, the values read from a fax and the choices shown to a person are sealed
before they are stored. A patient is found by keyed fingerprints of the name, date of
birth and member ID, never by reading every row.
"""

from __future__ import annotations

import base64
import builtins
import json
from collections.abc import Mapping, Sequence
from dataclasses import asdict, fields, replace
from datetime import datetime
from typing import Any, cast, get_args
from uuid import UUID, uuid4

from sqlalchemy import delete, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from connect.modules.coverage.domain.eligibility import EligibilityResult
from connect.modules.documents.domain.documents import FAX_KIND, Version
from connect.modules.documents.domain.documents import Document as FileDocument
from connect.modules.intake.application.ports import (
    Appointments,
    CardPayments,
    CaseStages,
    Documents,
    EligibilityResults,
    FeeSchedule,
    HcpcsCodes,
    IntakeAgent,
    LinkGuard,
    Messaging,
    Opportunity,
    OpportunityRule,
    Orders,
    PatientPayments,
    Rules,
    WorkQueue,
)
from connect.modules.intake.domain.board import patient_words
from connect.modules.intake.domain.case import (
    ATTEMPT_LABEL,
    Activity,
    ActivityKind,
    AheadCheck,
    AttemptResult,
    Case,
    Choice,
    EligibilityAttempt,
    Fax,
    FaxSource,
    FaxState,
    FieldTally,
    NeedsYou,
    Note,
    OutsideAction,
    PageClass,
    ReadValue,
    RuleCheck,
    RuleMark,
    field_tally,
    overall,
)
from connect.modules.intake.domain.catalogue import clean_filing
from connect.modules.intake.domain.confidence import LEVELS, Confidence, StepConfidence
from connect.modules.intake.domain.configured_checks import ConfiguredRun
from connect.modules.intake.domain.configured_checks import run_from as configured_from
from connect.modules.intake.domain.configured_checks import run_json as configured_json
from connect.modules.intake.domain.doctor_request import RequestEdits, edits_json, edits_of
from connect.modules.intake.domain.drafts import IndexDraft, draft_json, draft_of
from connect.modules.intake.domain.endpoint import EndpointRun, endpoint_json, endpoint_of
from connect.modules.intake.domain.endpoint import run_from as endpoint_run_from
from connect.modules.intake.domain.endpoint import run_json as endpoint_run_json
from connect.modules.intake.domain.inbox import (
    DEFAULT_QUEUES,
    InboxQueue,
    clean_queues,
    queue_kind,
)
from connect.modules.intake.domain.lcd import Lcd
from connect.modules.intake.domain.messages import (
    CASE_RECORD,
    SentMessage,
    intake_message,
    shared_message,
)
from connect.modules.intake.domain.order_checks import (
    ChecksRun,
    SameSimilarResult,
    run_json,
    run_of,
    same_similar_json,
    same_similar_of,
)
from connect.modules.intake.domain.orders import (
    DOCUMENT_KINDS,
    Document,
    DocumentKind,
    FaxKind,
    Order,
    OrderItem,
    OrderState,
)
from connect.modules.intake.domain.pages import FaxVersion
from connect.modules.intake.domain.paperwork import Signature
from connect.modules.intake.domain.process import PROCESS_KIND, PROCESS_OWNER
from connect.modules.intake.domain.records import OrderExtras, from_dict
from connect.modules.intake.domain.rules import (
    KIND_OF_SOURCE,
    RULES_OWNER,
    AppliedTree,
    Branch,
    Coverage,
    FeeLine,
    RequirementKind,
    RuleSet,
    applied_json,
    applied_of,
    rule_scope,
    rule_set_body,
    rule_set_of,
)
from connect.modules.intake.domain.setup import (
    Appointment,
    Payment,
)
from connect.modules.intake.domain.templates import (
    OWNER as TEMPLATE_OWNER,
)
from connect.modules.intake.domain.templates import (
    MessageKind,
    Template,
    message_kind,
    paper_kind,
    template_channel,
)
from connect.modules.intake.domain.work_queues import (
    DEFAULT_WORK_QUEUES,
    StaffQueue,
    clean_work_queues,
    queue_key,
)
from connect.modules.intake.domain.workflow import (
    AUTONOMY_LEVELS,
    DEFAULT_STATUSES,
    SAVED_BEFORE_LEVEL,
    STAGES,
    Autonomy,
    CaseState,
    Endpoint,
    NeedsReason,
    Settings,
    Stage,
    Status,
    SubEmployee,
)
from connect.modules.intake.infrastructure.models import (
    IntakeActionRow,
    IntakeActivityRow,
    IntakeAgentRow,
    IntakeCaseRow,
    IntakeCounterRow,
    IntakeFaxRow,
    IntakeLcdReferenceRow,
    IntakeLinkGuardRow,
    IntakeOpportunityRow,
    IntakeOpportunityRuleRow,
    IntakeOrderFactsRow,
    IntakeSignatureRow,
)
from connect.modules.messaging.domain.messages import Message as SharedMessage
from connect.modules.messaging.domain.templates import Template as SharedTemplate
from connect.modules.orders.domain.orders import Item as SharedItem
from connect.modules.orders.domain.orders import MedicalLine, MedicalPart, OrderStatus
from connect.modules.orders.domain.orders import Order as SharedOrder
from connect.modules.reference.domain.hcpcs import HcpcsCode
from connect.modules.rules.domain.rules import Actor as RuleActor
from connect.modules.rules.domain.rules import RuleSet as SharedRuleSet
from connect.modules.workqueue.domain.work import Item as WorkItem
from connect.modules.workqueue.domain.work import Note as WorkNote
from connect.platform.common.errors import (
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow
from connect.platform.persistence.field_keys import field_cipher
from connect.platform.security.field_crypto import FieldCipher, place


def settings_json(settings: Settings) -> dict[str, Any]:
    return {
        "autonomy": dict(settings.autonomy),
        "off": sorted(settings.off),
        "statuses": [[status.key, status.label] for status in settings.statuses],
        "doctor_reminders": settings.doctor_reminders,
        "doctor_reminder_days": settings.doctor_reminder_days,
        "patient_reminders": settings.patient_reminders,
        "patient_reminder_days": settings.patient_reminder_days,
        "status_check_hours": settings.status_check_hours,
        "confirm_charge_over": settings.confirm_charge_over,
        "follow_up_days": settings.follow_up_days,
        "practice_name": settings.practice_name,
        "callback_phone": settings.callback_phone,
        "fax_mailbox": settings.fax_mailbox,
        "fax_folder": settings.fax_folder,
        "fax_source": settings.fax_source,
        "fax_start_at": settings.fax_start_at.isoformat() if settings.fax_start_at else None,
        "fax_senders": list(settings.fax_senders),
        "fax_gateway": settings.fax_gateway,
        "order_history_years": settings.order_history_years,
        "eligibility_attempts": settings.eligibility_attempts,
        "sla_hours": settings.sla_hours,
        "return_fax": settings.return_fax,
        "text_order_received": settings.text_order_received,
        "text_waiting_on_doctor": settings.text_waiting_on_doctor,
        "contact_start": settings.contact_start,
        "contact_end": settings.contact_end,
        "time_zone": settings.time_zone,
        "patient_steps_off": sorted(settings.patient_steps_off),
        "setup_days": list(settings.setup_days),
        "setup_open": settings.setup_open,
        "setup_close": settings.setup_close,
        "slot_minutes": settings.slot_minutes,
        "slots_per_time": settings.slots_per_time,
        "lead_days": settings.lead_days,
        "clinic_address": settings.clinic_address,
        "compliance_soon_days": list(settings.compliance_soon_days),
        "compliance_due_days": settings.compliance_due_days,
        "notes_every_months": settings.notes_every_months,
        "notes_hcpcs": list(settings.notes_hcpcs),
        "compliance_auto": settings.compliance_auto,
        "auth_check_hours": settings.auth_check_hours,
        "auth_check_limit": settings.auth_check_limit,
        "self_pay_allowed": settings.self_pay_allowed,
        "patient_link_days": settings.patient_link_days,
        "reminder_gap_hours": settings.reminder_gap_hours,
        "review_url": settings.review_url,
        "process_ceiling": settings.process_ceiling,
        # GF11: written only once switched on, so other organizations' settings are as before.
        **({"configured_checks": True} if settings.configured_checks else {}),
        # GF15: written only once set or switched on, so other organizations' settings are
        # as before.
        **({"endpoint_on": True} if settings.endpoint_on else {}),
        **({"endpoint": endpoint_json(settings.endpoint)} if settings.endpoint else {}),
        "inbox_queues": [
            [queue.kind, queue.name, str(queue.owner) if queue.owner else None]
            for queue in settings.inbox_queues
        ],
        "copy_days": settings.copy_days,
        "filing": [[kind, name] for kind, name in settings.filing],
        "work_queues": [
            [queue.key, queue.name, [str(member) for member in queue.members]]
            for queue in settings.work_queues
        ],
        "status_queues": [[status, queue] for status, queue in settings.status_queues],
        "overlap_days": settings.overlap_days,
    }


def _endpoint(raw: object) -> Endpoint | None:
    """GF15: an endpoint kept in the settings; one that no longer reads counts as none."""
    if raw in (None, {}):
        return None
    try:
        return endpoint_of(raw)
    except ValidationError:
        return None


def settings_from_json(data: dict[str, Any]) -> Settings:
    default = Settings()
    statuses = tuple(Status(str(key), str(label)) for key, label in data.get("statuses", []))
    return Settings(
        # Saved settings keep exactly what they meant when saved: a team member they have no
        # level for is at the level clients started at then, not at the new Shadow start.
        autonomy={
            **dict.fromkeys(default.autonomy, SAVED_BEFORE_LEVEL),
            **cast(dict[SubEmployee, Any], data.get("autonomy", {})),
        },
        off=frozenset(cast(list[Stage], data.get("off", []))),
        statuses=statuses or DEFAULT_STATUSES,
        doctor_reminders=int(data.get("doctor_reminders", default.doctor_reminders)),
        doctor_reminder_days=int(data.get("doctor_reminder_days", default.doctor_reminder_days)),
        patient_reminders=int(data.get("patient_reminders", default.patient_reminders)),
        patient_reminder_days=int(data.get("patient_reminder_days", default.patient_reminder_days)),
        status_check_hours=int(data.get("status_check_hours", default.status_check_hours)),
        confirm_charge_over=int(data.get("confirm_charge_over", default.confirm_charge_over)),
        follow_up_days=int(data.get("follow_up_days", default.follow_up_days)),
        practice_name=str(data.get("practice_name", "")),
        callback_phone=str(data.get("callback_phone", "")),
        fax_mailbox=str(data.get("fax_mailbox", "")),
        fax_folder=str(data.get("fax_folder", "")),
        fax_source="app" if data.get("fax_source") == "app" else "connected",
        fax_start_at=_when_set(data.get("fax_start_at")),
        fax_senders=tuple(str(item) for item in data.get("fax_senders", [])),
        fax_gateway=str(data.get("fax_gateway", "")),
        order_history_years=int(data.get("order_history_years", default.order_history_years)),
        eligibility_attempts=int(data.get("eligibility_attempts", default.eligibility_attempts)),
        sla_hours=int(data.get("sla_hours", default.sla_hours)),
        return_fax=str(data.get("return_fax", "")),
        text_order_received=bool(data.get("text_order_received", default.text_order_received)),
        text_waiting_on_doctor=bool(
            data.get("text_waiting_on_doctor", default.text_waiting_on_doctor)
        ),
        contact_start=str(data.get("contact_start", default.contact_start)),
        contact_end=str(data.get("contact_end", default.contact_end)),
        time_zone=str(data.get("time_zone", default.time_zone)),
        patient_steps_off=frozenset(str(item) for item in data.get("patient_steps_off", [])),
        setup_days=tuple(int(day) for day in data.get("setup_days", default.setup_days)),
        setup_open=str(data.get("setup_open", default.setup_open)),
        setup_close=str(data.get("setup_close", default.setup_close)),
        slot_minutes=int(data.get("slot_minutes", default.slot_minutes)),
        slots_per_time=int(data.get("slots_per_time", default.slots_per_time)),
        lead_days=int(data.get("lead_days", default.lead_days)),
        clinic_address=str(data.get("clinic_address", "")),
        compliance_soon_days=_four(data.get("compliance_soon_days"), default.compliance_soon_days),
        compliance_due_days=_due_days(data),
        notes_every_months=int(data.get("notes_every_months", default.notes_every_months)),
        notes_hcpcs=tuple(str(code) for code in data.get("notes_hcpcs", [])),
        compliance_auto=bool(data.get("compliance_auto", default.compliance_auto)),
        auth_check_hours=_check_hours(data, default.auth_check_hours),
        auth_check_limit=int(data.get("auth_check_limit", default.auth_check_limit)),
        self_pay_allowed=bool(data.get("self_pay_allowed", default.self_pay_allowed)),
        patient_link_days=int(data.get("patient_link_days", default.patient_link_days)),
        reminder_gap_hours=int(data.get("reminder_gap_hours", default.reminder_gap_hours)),
        review_url=str(data.get("review_url", default.review_url)),
        process_ceiling=_ceiling(data.get("process_ceiling")),
        configured_checks=data.get("configured_checks") is True,
        endpoint_on=data.get("endpoint_on") is True,
        endpoint=_endpoint(data.get("endpoint")),
        inbox_queues=_queues(data.get("inbox_queues")),
        copy_days=int(data.get("copy_days", default.copy_days)),
        filing=_filing(data.get("filing")),
        work_queues=_work_queues(data.get("work_queues")),
        status_queues=_pairs(data.get("status_queues")),
        overlap_days=int(data.get("overlap_days", default.overlap_days)),
    )


def _filing(value: Any) -> tuple[tuple[str, str], ...]:
    """The document filing map as saved; anything unreadable is left out."""
    pairs: dict[str, str] = {}
    for entry in cast(list[Any], value) if isinstance(value, list) else []:
        if isinstance(entry, list) and len(cast(list[Any], entry)) == 2:
            kind, name = cast(list[Any], entry)
            pairs[str(kind)] = str(name)
    try:
        return clean_filing(pairs)
    except ValidationError:
        return ()


def _queues(value: Any) -> tuple[InboxQueue, ...]:
    """The inbox's queues as saved; a queue not saved has its built-in name and no owner."""
    kept: list[InboxQueue] = []
    for entry in cast(list[Any], value) if isinstance(value, list) else []:
        if not isinstance(entry, list) or len(cast(list[Any], entry)) != 3:
            continue
        kind, name, owner = cast(list[Any], entry)
        known = queue_kind(str(kind))
        if known is None or not str(name).strip():
            continue
        try:
            who = UUID(str(owner)) if owner else None
        except ValueError:
            who = None
        kept.append(InboxQueue(known, str(name), who))
    return clean_queues(kept) if kept else DEFAULT_QUEUES


def _work_queues(value: Any) -> tuple[StaffQueue, ...]:
    """The people's queues as saved; a queue not saved has its built-in name and no one."""
    kept: list[StaffQueue] = []
    for entry in cast(list[Any], value) if isinstance(value, list) else []:
        if not isinstance(entry, list) or len(cast(list[Any], entry)) != 3:
            continue
        key, name, members = cast(list[Any], entry)
        known = queue_key(str(key))
        if known is None or not str(name).strip():
            continue
        people: list[UUID] = []
        for member in cast(list[Any], members) if isinstance(members, list) else []:
            try:
                people.append(UUID(str(member)))
            except ValueError:
                continue
        kept.append(StaffQueue(known, str(name), tuple(people)))
    return clean_work_queues(kept) if kept else DEFAULT_WORK_QUEUES


def _pairs(value: Any) -> tuple[tuple[str, str], ...]:
    """Pairs of text as saved; anything unreadable is left out."""
    kept: list[tuple[str, str]] = []
    for entry in cast(list[Any], value) if isinstance(value, list) else []:
        if isinstance(entry, list) and len(cast(list[Any], entry)) == 2:
            one, two = cast(list[Any], entry)
            kept.append((str(one), str(two)))
    return tuple(kept)


def _facts_json(facts: Mapping[str, object]) -> dict[str, Any]:
    """Eligibility facts as JSON: text, numbers, yes or no, lists of text, or null."""
    kept: dict[str, Any] = {}
    for key, value in facts.items():
        if value is None or isinstance(value, bool | int | str):
            kept[key] = value
        elif isinstance(value, list | tuple):
            kept[key] = [str(item) for item in cast(Sequence[Any], value)]
        else:
            kept[key] = str(value)
    return kept


def _ceiling(value: Any) -> Autonomy:
    for level in AUTONOMY_LEVELS:
        if level == value:
            return level
    return Settings().process_ceiling


def _when_set(value: Any) -> datetime | None:
    """A stored time, or None when none was kept or it does not read as one."""
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _check_hours(data: dict[str, Any], default: int) -> int:
    """Hours between authorization checks. Settings saved before the setting had its own
    name kept it as `status_check_hours`, which could be as low as 1; it is raised to 4."""
    if "auth_check_hours" in data:
        return int(data["auth_check_hours"])
    if "status_check_hours" in data:
        return min(max(int(data["status_check_hours"]), 4), 168)
    return default


def _due_days(data: dict[str, Any]) -> int:
    """The saved Renewal due / Expiring days. Settings saved before the setting existed
    get the default, lowered to the smallest days ahead of the lists it applies to, so
    they stay valid (decision P31)."""
    if "compliance_due_days" in data:
        return int(data["compliance_due_days"])
    soon = _four(data.get("compliance_soon_days"), Settings().compliance_soon_days)
    return max(1, min(Settings().compliance_due_days, *soon[:3]))


def _four(value: Any, default: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    if not isinstance(value, list):
        return default
    days = [int(item) for item in cast(list[Any], value)]
    if len(days) != 4:
        return default
    return (days[0], days[1], days[2], days[3])


_RESULTS_SEEN = "intake.eligibility_results"
"""Where a session keeps the eligibility results its cases were read with, by id, so a case
saved unchanged does not add the same result again."""


def _result_of(case: Case, coverage: Coverage, at: datetime) -> EligibilityResult:
    """The coverage a case found, as an eligibility result kept by `coverage`."""
    return EligibilityResult(
        id=uuid4(),
        tenant_id=case.tenant_id,
        payer_id=coverage.payer_id,
        checked_at=coverage.recorded_at or at,
        source=coverage.source,
        status="active" if coverage.active else "inactive",
        contact_id=case.patient_id,
        asked_for_type="intake_case",
        asked_for_id=case.id,
        covered=coverage.covered,
        in_network=coverage.in_network,
        copay_cents=coverage.copay_cents,
        coinsurance_percent=coverage.coinsurance_percent,
        deductible_remaining_cents=coverage.deductible_remaining_cents,
        out_of_pocket_remaining_cents=coverage.out_of_pocket_remaining_cents,
        plan_name=coverage.plan_name,
        reference=coverage.reference,
        raw=coverage.raw,
        recorded_by=coverage.recorded_by,
        recorded_at=coverage.recorded_at,
        spoke_to=coverage.spoke_to,
        call_reference=coverage.call_reference,
        call_date=coverage.call_date,
        check_id=coverage.check_id,
    )


def _coverage_of(result: EligibilityResult) -> Coverage:
    """An eligibility result as the coverage Intake's case reads."""
    return Coverage(
        payer_id=result.payer_id,
        active=result.active,
        covered=result.covered,
        in_network=result.in_network,
        copay_cents=result.copay_cents,
        coinsurance_percent=result.coinsurance_percent,
        deductible_remaining_cents=result.deductible_remaining_cents,
        plan_name=result.plan_name,
        reference=result.reference,
        out_of_pocket_remaining_cents=result.out_of_pocket_remaining_cents,
        source="phone" if result.source == "phone" else "payer",
        raw=result.raw,
        recorded_by=result.recorded_by,
        recorded_at=result.recorded_at,
        spoke_to=result.spoke_to,
        call_reference=result.call_reference,
        call_date=result.call_date,
        result_id=result.id,
        check_id=result.check_id,
    )


def _kept(coverage: Coverage | None, row: IntakeCaseRow) -> Coverage | None:
    """The coverage a case row points at, naming the eligibility result it is."""
    if coverage is None:
        return None
    return replace(coverage, result_id=row.eligibility_result_id)


def _coverage(data: dict[str, Any] | None) -> Coverage | None:
    """A coverage kept on the case before it moved to `coverage` (wave 1, step 6). One
    saved before a field existed gets that field's default."""
    if not data:
        return None
    known = {field.name for field in fields(Coverage)}
    values = {key: value for key, value in data.items() if key in known}
    if values.get("recorded_by"):
        values["recorded_by"] = UUID(str(values["recorded_by"]))
    if values.get("recorded_at"):
        values["recorded_at"] = datetime.fromisoformat(str(values["recorded_at"]))
    values["source"] = "phone" if values.get("source") == "phone" else "payer"
    return Coverage(**values)


def _attempts_json(tries: Sequence[EligibilityAttempt]) -> list[list[Any]]:
    return [[t.payer_id, t.payer_name, t.score, t.result, t.reasons] for t in tries]


def _result(value: Any) -> AttemptResult:
    for result in ATTEMPT_LABEL:
        if result == value:
            return result
    return "error"


def _stage(value: Any) -> Stage | None:
    for stage in STAGES:
        if stage == value:
            return stage
    return None


def _attempts(data: list[Any]) -> tuple[EligibilityAttempt, ...]:
    # A try kept before its reasons were has four parts.
    return tuple(
        EligibilityAttempt(
            str(row[0]),
            str(row[1]),
            float(row[2]),
            _result(row[3]),
            str(row[4]) if len(row) > 4 else "",
        )
        for row in cast(list[list[Any]], data)
    )


def _ahead_json(checks: Sequence[AheadCheck]) -> list[list[Any]]:
    return [[c.stage, c.at.isoformat(), c.ok, c.detail, c.payer_id, c.member_id] for c in checks]


def _ahead(data: list[Any]) -> tuple[AheadCheck, ...]:
    """Checks run ahead. A row kept before the payer and member were recorded has four
    items; they read as None, so the check counts as it did then."""
    found: list[AheadCheck] = []
    for row in cast(list[list[Any]], data):
        stage, at, ok, detail = row[:4]
        payer, member = (row[4], row[5]) if len(row) >= 6 else (None, None)
        known = _stage(stage)
        if known is not None:
            found.append(
                AheadCheck(
                    known,
                    datetime.fromisoformat(str(at)),
                    bool(ok),
                    str(detail),
                    payer_id=None if payer is None else str(payer),
                    member_id=None if member is None else str(member),
                )
            )
    return tuple(found)


def _when(value: Any) -> datetime:
    return datetime.fromisoformat(str(value))


_KINDS: tuple[RequirementKind, ...] = (
    "document",
    "field",
    "finding",
    "signed_within_days",
    "question",
)
_BY_KIND: dict[str, RequirementKind] = {str(kind): kind for kind in _KINDS}


_DOCUMENT_KIND_OF: dict[str, DocumentKind] = {str(kind): kind for kind in DOCUMENT_KINDS}


def _document_kind(value: Any) -> DocumentKind | None:
    return _DOCUMENT_KIND_OF.get(value) if isinstance(value, str) else None


def _document(item: list[Any]) -> Document:
    """A stored document: its kind, its pages, and the fax they are on when that is not the
    case's own. Documents kept before the fax was recorded have only the first two."""
    fax = item[2] if len(item) >= 3 else None
    return Document(item[0], tuple(int(page) for page in item[1]), UUID(str(fax)) if fax else None)


def _document_json(document: Document) -> list[Any]:
    found: list[Any] = [document.kind, list(document.pages)]
    if document.fax_id is not None:
        found.append(str(document.fax_id))
    return found


def _checks(data: list[Any]) -> tuple[RuleCheck, ...]:
    found: list[RuleCheck] = []
    for row in data:
        # Five parts before a check had three results; seven since (result and why);
        # eight since blocks (whether it counts against the order).
        kind, key, label, hcpcs, passed = row[:5]
        result = str(row[5]) if len(row) > 5 else ""
        why = str(row[6]) if len(row) > 6 else ""
        counts = bool(row[7]) if len(row) > 7 else True
        known = _BY_KIND.get(str(kind))
        if known is not None:
            found.append(
                RuleCheck(
                    known,
                    str(key),
                    str(label),
                    tuple(str(c) for c in hcpcs),
                    bool(passed),
                    result=result,
                    why=why,
                    counts=counts,
                )
            )
    return tuple(found)


_LEVEL_OF: dict[str, Confidence] = {str(level): level for level in LEVELS}


def _level(value: Any) -> Confidence | None:
    # A dictionary, not a scan: called for every value of every case a list reads.
    return _LEVEL_OF.get(value) if isinstance(value, str) else None


def _read_value(item: list[Any]) -> ReadValue:
    """One stored value. A value kept before confidence was recorded has no level: one the
    AI read counts as medium, so it is checked again, and one a person gave is confirmed."""
    source = "person" if item[3] == "person" else "ai"
    extra = item[7:12] if len(item) >= 12 else None
    level = _level(extra[0]) if extra else None
    return ReadValue(
        name=item[0],
        value=item[1],
        raw=item[2],
        source=source,
        page=int(item[4]),
        quote=item[5],
        box=cast(tuple[float, float, float, float], tuple(item[6])) if item[6] else None,
        confidence=level or ("confirmed" if source == "person" else "medium"),
        why=str(extra[1]) if extra else "Read before confidence levels were kept.",
        ocr=float(extra[2]) if extra and extra[2] is not None else None,
        was=_level(extra[3]) if extra else None,
        changed=bool(extra[4]) if extra else False,
        fax_id=UUID(str(item[12])) if len(item) >= 13 and item[12] else None,
    )


def _choice(item: list[Any]) -> Choice:
    if len(item) < 5:
        return Choice(str(item[0]), str(item[1]))
    return Choice(
        str(item[0]),
        str(item[1]),
        confidence=_level(item[2]),
        why=str(item[3]),
        seen=tuple(str(value) for value in item[4]),
    )


_CASE = "intake_case"
"""How the work queue names an Intake case as the record of an item or a note."""


def work_item(item: NeedsYou) -> WorkItem:
    """A "Needs you" item as the work queue keeps it, raised by Intake on its case. The
    choices shown to a person are the item's details, sealed there."""
    return WorkItem(
        id=item.id,
        tenant_id=item.tenant_id,
        kind=item.reason,
        record_type=_CASE,
        record_id=item.case_id,
        summary=item.detail,
        raised_by=item.sub,
        raised_by_module=INTAKE,
        opened_at=item.created_at,
        step=item.stage,
        details=[[c.key, c.label, c.confidence, c.why, list(c.seen)] for c in item.choices],
        # Answered with the key of one of its choices, from the shared inbox as well.
        actions=("answer",) if item.choices and item.reason != "confirm_field" else (),
        state=item.state,
        assigned_to=item.assigned_to,
        closed_at=item.resolved_at,
        closed_by=item.resolved_by,
        resolution=item.resolution,
        source=INTAKE,
        assigned_role=item.assigned_role,
        due_at=item.due_at,
    )


def needs_you(item: WorkItem) -> NeedsYou:
    return NeedsYou(
        id=item.id,
        tenant_id=item.tenant_id,
        case_id=item.record_id,
        reason=cast(NeedsReason, item.kind),
        sub=cast(SubEmployee, item.raised_by),
        stage=cast(Stage, item.step),
        detail=item.summary,
        choices=tuple(_choice(choice) for choice in cast(list[Any], item.details or [])),
        created_at=item.opened_at,
        state=item.state,
        assigned_to=item.assigned_to,
        resolved_at=item.closed_at,
        resolved_by=item.closed_by,
        resolution=item.resolution,
        assigned_role=item.assigned_role,
        due_at=item.due_at,
    )


def work_note(note: Note) -> WorkNote:
    return WorkNote(
        id=note.id,
        tenant_id=note.tenant_id,
        record_type=_CASE,
        record_id=note.case_id,
        kind=note.kind,
        reason=note.reason,
        severity=note.severity,
        text=note.text,
        created_by=note.created_by,
        created_at=note.created_at,
        state=note.state,
        assigned_to=note.assigned_to,
        needed_by=note.needed_by,
        closed_at=note.closed_at,
        closed_by=note.closed_by,
    )


def intake_note(note: WorkNote) -> Note:
    return Note(
        id=note.id,
        tenant_id=note.tenant_id,
        case_id=note.record_id,
        kind=note.kind,
        reason=note.reason,
        severity=note.severity,
        text=note.text,
        created_by=note.created_by,
        created_at=note.created_at,
        state=note.state,
        assigned_to=note.assigned_to,
        needed_by=note.needed_by,
        closed_at=note.closed_at,
        closed_by=note.closed_by,
    )


_FAX_OWNER = "intake_fax"
_FAX_TITLE = "Incoming fax"


def _fax(
    row: IntakeFaxRow, document: FileDocument | None, cover: tuple[str, str] = ("", "")
) -> Fax:
    """The fax work item and, from its document, its file. A fax always has a document
    (t_0024 gave every fax one); a missing one reads as a fax with no file. `cover` is the
    email's subject and body, opened from their seal."""
    return Fax(
        subject=cover[0],
        cover_note=cover[1],
        first_pages=row.first_pages,
        copy_of=row.copy_of,
        copy_cleared=row.copy_cleared,
        id=row.id,
        tenant_id=row.tenant_id,
        source=cast(FaxSource, row.source),
        sender=row.sender,
        file_key=document.storage_key if document else "",
        content_type=document.content_type if document else "",
        received_at=row.received_at,
        state=cast(FaxState, row.state),
        page_count=document.page_count if document else 0,
        problem=row.problem,
        priority=row.priority,
        tag=row.tag,
        comment=row.comment,
        assigned_to=row.assigned_to,
        reject_reason=row.reject_reason,
        version=document.version if document else 1,
        split_from=row.split_from,
        merged_into=row.merged_into,
        size_bytes=document.size_bytes if document else None,
        sha256=document.sha256 if document else "",
    )


def _document_of(fax: Fax) -> FileDocument:
    """A fax's file as the document `documents` keeps, with the fax's own id."""
    return FileDocument(
        id=fax.id,
        tenant_id=fax.tenant_id,
        kind=FAX_KIND,
        title=_FAX_TITLE,
        owner_type=_FAX_OWNER,
        owner_id=fax.id,
        content_type=fax.content_type,
        storage_key=fax.file_key,
        received_at=fax.received_at,
        updated_at=fax.received_at,
        size_bytes=fax.size_bytes,
        page_count=fax.page_count,
        sha256=fax.sha256,
        version=fax.version,
        source="intake",
    )


def _fax_version(version: Version) -> FaxVersion:
    return FaxVersion(
        tenant_id=version.tenant_id,
        fax_id=version.document_id,
        number=version.number,
        action="received" if version.action == "upload" else version.action,
        file_key=version.storage_key,
        content_type=version.content_type,
        page_count=version.page_count,
        made_at=version.made_at,
        made_by=version.made_by,
        previous=version.previous,
        restores=version.restores,
        other_fax_id=version.other_document_id,
        detail=version.detail,
        restricted=version.restricted,
    )


INTAKE = "intake"
"""How the shared modules name the Intake employee as the one that made or moved a record."""
_ORDER_SERIES = "ORD"
"""The order numbers. The series belongs to `orders` since wave 1, step 8."""
_MOVED_BY_INTAKE = "Moved by the Intake employee."


def _intake_state(status: OrderStatus) -> OrderState:
    """An order's status as Intake reads it: an order a person put on hold is still open."""
    return "done" if status == "done" else "cancelled" if status == "cancelled" else "open"


def _plain_json(value: Any) -> dict[str, Any]:
    """A value as it reads back from JSON, so an unchanged order compares equal."""
    return cast(dict[str, Any], json.loads(json.dumps(value)))


def shared_order(order: Order, before: SharedOrder | None) -> SharedOrder:
    """Intake's order as the shared order `orders` keeps. An item keeps the id it has there
    (each code is on an order once); its diagnoses and notes, and Intake's order details,
    go into the sealed medical part. What a person set on the shared order that Intake does
    not know of (the branch, self pay, the medical necessity) stays as it was."""
    ids = {item.code: item.id for item in before.items} if before else {}
    items = tuple(
        SharedItem(
            id=ids.get(item.hcpcs) or uuid4(),
            code=item.hcpcs,
            quantity=item.units,
            charge_cents=item.charge_cents,
            authorization_required=item.authorization_required,
            price_type=item.price_type,
            modifiers=item.modifiers,
        )
        for item in order.items
    )
    lines = tuple(
        MedicalLine(item_id=shared.id, diagnoses=item.diagnoses, notes=item.notes)
        for shared, item in zip(items, order.items, strict=True)
        if item.diagnoses or item.notes
    )
    medical = MedicalPart(
        lines=lines,
        necessity=before.medical.necessity if before else "",
        details=_plain_json(asdict(order.extras)),
        papers=before.medical.papers if before else {},
    )
    return SharedOrder(
        id=order.id,
        tenant_id=order.tenant_id,
        contact_id=order.patient_id,
        number=order.number,
        status=before.status if before else order.state,
        created_at=order.created_at,
        updated_at=before.updated_at if before else order.created_at,
        items=items,
        order_type=order.extras.order_type,
        branch_id=before.branch_id if before else None,
        order_date=order.order_date,
        needed_date=order.extras.date_needed,
        self_pay=before.self_pay if before else False,
        prescriber_name=order.physician_name,
        prescriber_npi=order.physician_npi,
        external_id=order.external_id,
        status_changed_at=before.status_changed_at if before else None,
        created_by=before.created_by if before else None,
        updated_by=before.updated_by if before else None,
        source=before.source if before else INTAKE,
        legacy_id=before.legacy_id if before else None,
        medical=medical,
    )


def intake_order(shared: SharedOrder, facts: IntakeOrderFactsRow | None) -> Order:
    """The shared order and Intake's own facts of it, as Intake's order. The order type and
    the date needed are the shared order's when it has them."""
    extras = from_dict(OrderExtras, dict(shared.medical.details))
    if shared.order_type:
        extras = replace(extras, order_type=shared.order_type)
    if shared.needed_date:
        extras = replace(extras, date_needed=shared.needed_date)
    return Order(
        id=shared.id,
        tenant_id=shared.tenant_id,
        patient_id=shared.contact_id,
        number=shared.number,
        items=tuple(
            OrderItem(
                hcpcs=item.code,
                units=item.quantity,
                diagnoses=shared.medical.line(item.id).diagnoses,
                charge_cents=item.charge_cents,
                authorization_required=item.authorization_required,
                price_type=item.price_type,
                modifiers=item.modifiers,
                notes=shared.medical.line(item.id).notes,
            )
            for item in shared.items
        ),
        state=_intake_state(shared.status),
        new_setup=facts.new_setup if facts else False,
        created_at=shared.created_at,
        physician_name=shared.prescriber_name,
        physician_npi=shared.prescriber_npi,
        order_date=shared.order_date,
        signed_date=facts.signed_date if facts else "",
        payer_id=facts.payer_id if facts else "",
        authorization_number=facts.authorization_number if facts else "",
        authorization_expires=facts.authorization_expires if facts else "",
        expiry_alerted=facts.expiry_alerted if facts else False,
        same_similar=facts.same_similar if facts else "",
        external_id=shared.external_id,
        extras=extras,
        closed_at=shared.status_changed_at if shared.status in ("done", "cancelled") else None,
    )


def _facts_values(order: Order) -> dict[str, Any]:
    return {
        "tenant_id": order.tenant_id,
        "new_setup": order.new_setup,
        "signed_date": order.signed_date,
        "payer_id": order.payer_id,
        "authorization_number": order.authorization_number,
        "authorization_expires": order.authorization_expires,
        "expiry_alerted": order.expiry_alerted,
        "same_similar": order.same_similar,
    }


def _template(template: SharedTemplate) -> Template | None:
    """A wording `messaging` keeps, as Intake reads it. None for a key or channel Intake no
    longer sends."""
    try:
        kind = message_kind(template.key)
        channel = template_channel(kind, template.channel)
    except ValidationError:
        return None
    return Template(
        tenant_id=template.tenant_id,
        kind=kind,
        channel=channel,
        body=template.body,
        version=template.version,
        updated_at=template.updated_at,
        updated_by=template.updated_by,
    )


def _messages(found: Sequence[SharedMessage]) -> builtins.list[SentMessage]:
    return [message for message in map(intake_message, found) if message is not None]


NAME_PRINT = b"intake_case.name"
"""The purpose of the fingerprint of one word of the patient's name as read on an order."""
DOB_PRINT = b"intake_case.dob"
"""The purpose of the fingerprint of the patient's date of birth as read on an order."""


def name_prints(cipher: FieldCipher, case: Case) -> list[str]:
    """Keyed fingerprints of the patient's name words and date of birth as read on the
    order, as hex. Kept beside the sealed values (t_0061) so a search compares them in
    the database; the same word gives the same print only in one organization."""
    own, dob = patient_words(case)
    prints = {cipher.lookup(word, NAME_PRINT).hex() for word in own}
    if dob:
        prints.add(cipher.lookup(dob, DOB_PRINT).hex())
    return sorted(prints)


def search_prints(cipher: FieldCipher, names: Sequence[str], dob: str) -> list[list[str]]:
    """For a search: each name word's fingerprints, then the date of birth's, under every
    data key the organization has. An order fits when it has one print of each."""
    wanted = [list(cipher.lookups(name, NAME_PRINT)) for name in names]
    if dob:
        wanted.append(list(cipher.lookups(dob, DOB_PRINT)))
    return [[found.hex() for found in prints] for prints in wanted]


def tally_json(tally: FieldTally) -> dict[str, Any]:
    return {"fields": list(tally.fields), "changed": list(tally.changed), "person": tally.person}


def tally_of(data: Any) -> FieldTally | None:
    """The field counts kept on a case, or None when none are kept (saved before t_0061)."""
    if not isinstance(data, dict):
        return None
    kept = cast(dict[str, Any], data)
    try:
        fields_at = [int(v) for v in cast(list[Any], kept.get("fields", [0, 0, 0]))]
        changed = [int(v) for v in cast(list[Any], kept.get("changed", [0, 0, 0]))]
        return FieldTally(
            (fields_at[0], fields_at[1], fields_at[2]),
            (changed[0], changed[1], changed[2]),
            int(kept.get("person", 0)),
        )
    except TypeError, ValueError, IndexError:
        return None


def list_columns(cipher: FieldCipher, case: Case) -> dict[str, Any]:
    """What the lists read of a case without opening it (t_0061)."""
    return {
        "confidence": overall(case).level,
        "name_prints": name_prints(cipher, case),
        "field_counts": tally_json(field_tally(case)),
    }


_FINISHED = ("done", "closed")
"""Case states no one works any more."""
_WORKED = tuple(state for state in get_args(CaseState) if state not in _FINISHED)
"""Every other case state. Named, not negated, so the read uses the state index: with
`NOT IN` it scanned every case ever kept (volume test, 1 December 2026)."""


class SqlStore:
    """Intake's own tables. The coverage a case found is an eligibility result kept by
    `coverage`, reached through `results`; the case keeps the result's id. A fax's file and
    its page versions are a document kept by `documents`, reached through `documents`; the
    fax keeps the document's id. An order, its items and its sealed medical part are kept
    by `orders`, reached through `orders`; what only Intake uses of an order is in
    `intake_order_facts`. "Needs you" items, notes and mailbox seen marks are kept by
    `workqueue`, reached through `work`. Message wording and the record of messages are
    kept by `messaging`, reached through `messaging`. The qualification rule sets are kept
    by `rules`, reached through `rules`. The fee schedule is kept by `billing`'s pricing,
    reached through `fees`, and each case's payment link by `billing` too, reached through
    `payments`."""

    def __init__(
        self,
        session: AsyncSession,
        results: EligibilityResults,
        documents: Documents,
        orders: Orders,
        work: WorkQueue,
        messaging: Messaging,
        rules: Rules,
        stages: CaseStages | None = None,
        appointments: Appointments | None = None,
        fees: FeeSchedule | None = None,
        payments: PatientPayments | None = None,
        hcpcs: HcpcsCodes | None = None,
    ) -> None:
        self._session = session
        # CMS's HCPCS codes, kept as reference data by `reference`. None: no names or
        # pricing indicators from the file.
        self._hcpcs = hcpcs
        self._results = results
        self._documents = documents
        self._orders = orders
        self._work = work
        self._messaging = messaging
        self._rules = rules
        # Each case stage change, mirrored in the shared `workflows` runtime. None mirrors
        # nothing.
        self._stages = stages
        # The setup times, kept by the shared `scheduling` module. None: none is kept.
        self._appointments = appointments
        # The fee schedule, kept by the shared `billing` module's pricing. None: not
        # connected.
        self._fees = fees
        # The payment link of each case, kept by the shared `billing` module. None: not
        # connected.
        self._payment_requests = payments

    def _seen(self) -> dict[UUID, Coverage]:
        found = self._session.info.setdefault(_RESULTS_SEEN, {})
        return cast(dict[UUID, Coverage], found)

    async def _result_id(self, case: Case, current: UUID | None) -> UUID | None:
        """The id of the eligibility result for the case's coverage: the one it has when
        the coverage is unchanged, else a new result."""
        if case.coverage is None:
            return None
        if current is not None:
            seen = self._seen().get(current)
            if seen is None:
                for result in await self._results.get_many(case.tenant_id, [current]):
                    seen = self._seen()[result.id] = _coverage_of(result)
            if seen == case.coverage:
                return current
        result = _result_of(case, case.coverage, utcnow())
        await self._results.record(result)
        self._seen()[result.id] = replace(case.coverage, result_id=result.id)
        return result.id

    async def _cipher(self) -> FieldCipher:
        return await field_cipher(self._session)

    # ---- the employee -------------------------------------------------------------

    async def agent(self, tenant_id: UUID) -> IntakeAgent | None:
        row = await self._session.get(IntakeAgentRow, tenant_id)
        if row is None:
            return None
        return IntakeAgent(
            tenant_id=row.tenant_id,
            hired_at=row.hired_at,
            hired_by=row.hired_by,
            settings=settings_from_json(row.settings),
            branch=Branch(
                str(row.branch.get("name", "")),
                str(row.branch.get("npi", "")),
                str(row.branch.get("tax_id", "")),
            ),
            inbox_checked_at=row.inbox_checked_at,
        )

    async def save_agent(self, agent: IntakeAgent) -> None:
        values = {
            "hired_at": agent.hired_at,
            "hired_by": agent.hired_by,
            "settings": settings_json(agent.settings),
            "branch": {
                "name": agent.branch.name,
                "npi": agent.branch.npi,
                "tax_id": agent.branch.tax_id,
            },
            "inbox_checked_at": agent.inbox_checked_at,
            "updated_at": utcnow(),
        }
        await self._session.execute(
            insert(IntakeAgentRow)
            .values(tenant_id=agent.tenant_id, **values)
            .on_conflict_do_update(index_elements=["tenant_id"], set_=values)
        )

    # ---- faxes --------------------------------------------------------------------

    async def _with_files(self, rows: Sequence[IntakeFaxRow]) -> builtins.list[Fax]:
        wanted: dict[UUID, list[UUID]] = {}
        for row in rows:
            wanted.setdefault(row.tenant_id, []).append(row.document_id)
        found: dict[UUID, FileDocument] = {}
        for tenant_id, ids in wanted.items():
            for document in await self._documents.get_many(tenant_id, ids):
                found[document.id] = document
        covers: dict[UUID, tuple[str, str]] = {}
        if any(row.cover_sealed is not None for row in rows):
            cipher = await self._cipher()
            for row in rows:
                if row.cover_sealed is not None:
                    opened: Any = json.loads(
                        cipher.open(bytes(row.cover_sealed), place("intake_faxes", "cover", row.id))
                    )
                    covers[row.id] = (str(opened.get("subject", "")), str(opened.get("note", "")))
        return [_fax(row, found.get(row.document_id), covers.get(row.id, ("", ""))) for row in rows]

    async def _seal_cover(self, fax: Fax) -> bytes | None:
        """The email's subject and body, sealed: a cover note may name a patient."""
        if not fax.subject and not fax.cover_note:
            return None
        cipher = await self._cipher()
        return cipher.seal(
            json.dumps({"subject": fax.subject, "note": fax.cover_note}),
            place("intake_faxes", "cover", fax.id),
        )

    async def add_fax(self, fax: Fax) -> None:
        """The fax's file is kept as its document; the work item stays here."""
        await self._documents.record(_document_of(fax))
        self._session.add(
            IntakeFaxRow(
                id=fax.id,
                tenant_id=fax.tenant_id,
                document_id=fax.id,
                source=fax.source,
                sender=fax.sender,
                received_at=fax.received_at,
                state=fax.state,
                problem=fax.problem,
                priority=fax.priority,
                tag=fax.tag,
                comment=fax.comment,
                assigned_to=fax.assigned_to,
                reject_reason=fax.reject_reason,
                split_from=fax.split_from,
                merged_into=fax.merged_into,
                cover_sealed=await self._seal_cover(fax),
                first_pages=fax.first_pages,
                copy_of=fax.copy_of,
                copy_cleared=fax.copy_cleared,
            )
        )
        await self._session.flush()

    async def get_fax(self, tenant_id: UUID, fax_id: UUID) -> Fax | None:
        row = await self._session.get(IntakeFaxRow, fax_id)
        if row is None or row.tenant_id != tenant_id:
            return None
        return (await self._with_files([row]))[0]

    async def lock_fax(self, tenant_id: UUID, fax_id: UUID) -> Fax | None:
        # The row stays locked until the transaction ends; the fax is read fresh.
        row = await self._session.scalar(
            select(IntakeFaxRow)
            .where(IntakeFaxRow.id == fax_id, IntakeFaxRow.tenant_id == tenant_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await self._with_files([row]))[0] if row is not None else None

    async def save_fax(self, fax: Fax) -> None:
        row = await self._session.get(IntakeFaxRow, fax.id)
        if row is None or row.tenant_id != fax.tenant_id:
            return
        await self._session.execute(
            update(IntakeFaxRow)
            .where(IntakeFaxRow.id == fax.id, IntakeFaxRow.tenant_id == fax.tenant_id)
            .values(
                state=fax.state,
                problem=fax.problem,
                priority=fax.priority,
                tag=fax.tag,
                comment=fax.comment,
                assigned_to=fax.assigned_to,
                reject_reason=fax.reject_reason,
                merged_into=fax.merged_into,
                first_pages=fax.first_pages,
                copy_of=fax.copy_of,
                copy_cleared=fax.copy_cleared,
            )
        )
        # A page edit points the fax's document at a new file. The old files are kept.
        await self._documents.point_at(
            fax.tenant_id,
            row.document_id,
            storage_key=fax.file_key,
            content_type=fax.content_type,
            page_count=fax.page_count,
            version=fax.version,
        )

    async def _document_id(self, tenant_id: UUID, fax_id: UUID) -> UUID:
        found = await self._session.scalar(
            select(IntakeFaxRow.document_id).where(
                IntakeFaxRow.id == fax_id, IntakeFaxRow.tenant_id == tenant_id
            )
        )
        return found or fax_id

    async def fax_versions(self, tenant_id: UUID, fax_id: UUID) -> builtins.list[FaxVersion]:
        document_id = await self._document_id(tenant_id, fax_id)
        versions = await self._documents.versions(tenant_id, document_id)
        return [replace(_fax_version(version), fax_id=fax_id) for version in versions]

    async def index_fax_words(
        self, tenant_id: UUID, fax_id: UUID, version: int, pages: Sequence[str]
    ) -> None:
        document_id = await self._document_id(tenant_id, fax_id)
        await self._documents.index_words(tenant_id, document_id, version, pages)

    async def open_fax_version(
        self, tenant_id: UUID, fax_id: UUID, number: int, *, by: UUID
    ) -> FaxVersion:
        document_id = await self._document_id(tenant_id, fax_id)
        version = await self._documents.open_version(
            tenant_id, document_id, number, by=by, via="intake_fax_page"
        )
        return replace(_fax_version(version), fax_id=fax_id)

    async def add_fax_version(self, version: FaxVersion) -> None:
        document_id = await self._document_id(version.tenant_id, version.fax_id)
        other = (
            await self._document_id(version.tenant_id, version.other_fax_id)
            if version.other_fax_id is not None
            else None
        )
        await self._documents.add_version(
            Version(
                tenant_id=version.tenant_id,
                document_id=document_id,
                number=version.number,
                action=version.action,
                storage_key=version.file_key,
                content_type=version.content_type,
                page_count=version.page_count,
                made_at=version.made_at,
                made_by=version.made_by,
                previous=version.previous,
                restores=version.restores,
                other_document_id=other,
                detail=version.detail,
            )
        )

    async def list_faxes(
        self, tenant_id: UUID, *, limit: int, since: datetime | None = None
    ) -> builtins.list[Fax]:
        statement = select(IntakeFaxRow).where(IntakeFaxRow.tenant_id == tenant_id)
        if since is not None:
            statement = statement.where(IntakeFaxRow.received_at >= since)
        rows = await self._session.scalars(
            statement.order_by(IntakeFaxRow.received_at.desc()).limit(limit)
        )
        return await self._with_files(list(rows))

    async def get_faxes(self, tenant_id: UUID, fax_ids: Sequence[UUID]) -> builtins.list[Fax]:
        if not fax_ids:
            return []
        rows = await self._session.scalars(
            select(IntakeFaxRow).where(
                IntakeFaxRow.tenant_id == tenant_id, IntakeFaxRow.id.in_(set(fax_ids))
            )
        )
        return await self._with_files(list(rows))

    async def near_copies(
        self, tenant_id: UUID, *, sender: str, first_pages: str, since: datetime, exclude: UUID
    ) -> builtins.list[Fax]:
        if not first_pages:
            return []
        rows = await self._session.scalars(
            select(IntakeFaxRow)
            .where(
                IntakeFaxRow.tenant_id == tenant_id,
                IntakeFaxRow.sender == sender,
                IntakeFaxRow.first_pages == first_pages,
                IntakeFaxRow.received_at >= since,
                IntakeFaxRow.id != exclude,
            )
            .order_by(IntakeFaxRow.received_at)
            .limit(20)
        )
        return await self._with_files(list(rows))

    async def next_number(self, tenant_id: UUID, prefix: str) -> str:
        if prefix == _ORDER_SERIES:
            return await self._orders.next_number(tenant_id)
        value = await self._session.scalar(
            insert(IntakeCounterRow)
            .values(tenant_id=tenant_id, prefix=prefix, value=1)
            .on_conflict_do_update(
                index_elements=["tenant_id", "prefix"],
                set_={"value": IntakeCounterRow.value + 1},
            )
            .returning(IntakeCounterRow.value)
        )
        return f"{prefix}-{int(value or 1):06d}"

    # ---- cases --------------------------------------------------------------------

    async def _case(self, row: IntakeCaseRow) -> Case:
        return (await self._read_cases([row]))[0]

    async def _read_cases(self, rows: Sequence[IntakeCaseRow]) -> builtins.list[Case]:
        """The cases of these rows, with the eligibility results they point at read in one
        go per organization."""
        cases = [await self._case_part(row) for row in rows]
        wanted: dict[UUID, list[UUID]] = {}
        for row in rows:
            if row.eligibility_result_id is not None:
                wanted.setdefault(row.tenant_id, []).append(row.eligibility_result_id)
        seen = self._seen()
        for tenant_id, ids in wanted.items():
            for result in await self._results.get_many(tenant_id, ids):
                seen[result.id] = _coverage_of(result)
        return [
            replace(case, coverage=_kept(seen.get(row.eligibility_result_id), row))
            if row.eligibility_result_id is not None
            else case
            for case, row in zip(cases, rows, strict=True)
        ]

    async def _case_part(self, row: IntakeCaseRow) -> Case:
        """The case as its own row has it. A case saved since wave 1, step 6 has its
        coverage in `coverage`, read by `_read_cases`."""
        values: tuple[ReadValue, ...] = ()
        steps: tuple[StepConfidence, ...] = ()
        # Before the coverage was sealed it was a plain column; then it was in the sealed
        # values; since step 6 it is an eligibility result. An old case keeps it where it
        # was until its next save moves it.
        coverage = _coverage(row.coverage)
        tries: tuple[EligibilityAttempt, ...] = ()
        ahead: tuple[AheadCheck, ...] = ()
        checks: tuple[RuleCheck, ...] = ()
        trees: tuple[AppliedTree, ...] = ()
        rule_marks: tuple[RuleMark, ...] = ()
        classified: tuple[PageClass, ...] = ()
        facts: dict[str, object] = {}
        request = RequestEdits()
        checks_run: ChecksRun | None = None
        same_similar: SameSimilarResult | None = None
        index_draft: IndexDraft | None = None
        configured: ConfiguredRun | None = None
        endpoint: EndpointRun | None = None
        if row.values_sealed is not None:
            cipher = await self._cipher()
            raw = cipher.open(bytes(row.values_sealed), place("intake_cases", "values", row.id))
            stored: Any = json.loads(raw)
            # Before confidence was kept, the sealed JSON was the list of values alone.
            items: list[Any] = stored if isinstance(stored, list) else stored["values"]
            values = tuple(_read_value(item) for item in items)
            if isinstance(stored, dict):
                steps = tuple(
                    StepConfidence(stage, _level(level) or "low", str(reason))
                    for stage, level, reason in cast(dict[str, Any], stored).get("steps", [])
                    if stage in STAGES
                )
                sealed = cast(dict[str, Any], stored)
                if sealed.get("coverage"):
                    coverage = _coverage(sealed["coverage"])
                tries = _attempts(sealed.get("eligibility_tries", []))
                ahead = _ahead(sealed.get("ahead", []))
                checks = _checks(sealed.get("checks", []))
                trees = tuple(
                    tree for raw in sealed.get("trees", []) if (tree := applied_of(raw)) is not None
                )
                rule_marks = tuple(
                    RuleMark(str(rid), bool(passed), str(note), UUID(str(by)), _when(at))
                    for rid, passed, note, by, at in sealed.get("rule_marks", [])
                )
                classified = tuple(
                    PageClass(int(page), known, UUID(str(by)), _when(at))
                    for page, kind, by, at in sealed.get("classified", [])
                    if (known := _document_kind(kind)) is not None
                )
                kept = sealed.get("eligibility_facts")
                if isinstance(kept, dict):
                    facts = {str(k): v for k, v in cast(dict[str, Any], kept).items()}
                request = edits_of(sealed.get("request"))
                checks_run = run_of(sealed.get("checks_run"))
                same_similar = same_similar_of(sealed.get("same_similar"))
                index_draft = draft_of(sealed.get("index_draft"))
                configured = configured_from(sealed.get("configured_checks"))
                endpoint = endpoint_run_from(sealed.get("endpoint"))
        return Case(
            id=row.id,
            tenant_id=row.tenant_id,
            fax_id=row.fax_id,
            number=row.number,
            part=row.part,
            kind=cast(FaxKind, row.kind),
            documents=tuple(_document(item) for item in row.documents),
            stage=cast(Stage, row.stage),
            state=cast(CaseState, row.state),
            created_at=row.created_at,
            updated_at=row.updated_at,
            reason=cast(NeedsReason | None, row.reason),
            detail=row.detail,
            values=values,
            patient_id=row.patient_id,
            order_id=row.order_id,
            filed_on=row.filed_on,
            payer_id=row.payer_id,
            coverage=coverage,
            share_cents=row.share_cents,
            wait_until=row.wait_until,
            waiting_for=row.waiting_for,
            attempts=row.attempts,
            retries=row.retries,
            reference=row.reference,
            marks=frozenset(row.marks),
            missing=tuple(row.missing),
            shadow=row.shadow,
            assigned_to=row.assigned_to,
            steps=steps,
            eligibility_tries=tries,
            ahead=ahead,
            checks=checks,
            rule_trees=trees,
            rule_marks=rule_marks,
            classified=classified,
            form_reference=row.form_reference,
            process_id=row.process_id,
            process_version=row.process_version,
            process_name=row.process_name,
            entered=row.entered,
            step_since=row.step_since,
            custom_step=row.custom_step,
            priority=row.priority,
            assigned_role=row.assigned_role,
            board=row.board,
            eligibility_facts=facts,
            doctor_request=request,
            checks_run=checks_run,
            same_similar_check=same_similar,
            index_draft=index_draft,
            configured_checks=configured,
            endpoint=endpoint,
        )

    async def _case_values(self, case: Case, current: UUID | None = None) -> dict[str, Any]:
        result_id = await self._result_id(case, current)
        cipher = await self._cipher()
        sealed = cipher.seal(
            json.dumps(
                {
                    "values": [
                        [
                            v.name,
                            v.value,
                            v.raw,
                            v.source,
                            v.page,
                            v.quote,
                            list(v.box) if v.box else None,
                            v.confidence,
                            v.why,
                            v.ocr,
                            v.was,
                            v.changed,
                            str(v.fax_id) if v.fax_id else None,
                        ]
                        for v in case.values
                    ],
                    "steps": [[s.stage, s.level, s.reason] for s in case.steps],
                    "eligibility_tries": _attempts_json(case.eligibility_tries),
                    "ahead": _ahead_json(case.ahead),
                    "checks": [
                        [
                            c.kind,
                            c.key,
                            c.label,
                            list(c.hcpcs),
                            c.passed,
                            c.result,
                            c.why,
                            c.counts,
                        ]
                        for c in case.checks
                    ],
                    "trees": [applied_json(tree) for tree in case.rule_trees],
                    "rule_marks": [
                        [m.requirement, m.passed, m.note, str(m.by), m.at.isoformat()]
                        for m in case.rule_marks
                    ],
                    "classified": [
                        [p.page, p.kind, str(p.by), p.at.isoformat()] for p in case.classified
                    ],
                    "eligibility_facts": _facts_json(case.eligibility_facts),
                    "request": edits_json(case.doctor_request),
                    "checks_run": run_json(case.checks_run),
                    "same_similar": same_similar_json(case.same_similar_check)
                    if case.same_similar_check
                    else None,
                    "index_draft": draft_json(case.index_draft),
                    # GF11: only kept once the stage ran, so other cases seal as before.
                    **(
                        {"configured_checks": configured_json(case.configured_checks)}
                        if case.configured_checks is not None
                        else {}
                    ),
                    # GF15: only kept once the case stopped at an endpoint.
                    **(
                        {"endpoint": endpoint_run_json(case.endpoint)}
                        if case.endpoint is not None
                        else {}
                    ),
                }
            ),
            place("intake_cases", "values", case.id),
        )
        return {
            "tenant_id": case.tenant_id,
            "fax_id": case.fax_id,
            "number": case.number,
            "part": case.part,
            "kind": case.kind,
            "documents": [_document_json(doc) for doc in case.documents],
            "stage": case.stage,
            "state": case.state,
            "reason": case.reason,
            "detail": case.detail,
            "values_sealed": sealed,
            "patient_id": case.patient_id,
            "order_id": case.order_id,
            "filed_on": case.filed_on,
            "payer_id": case.payer_id,
            "coverage": None,
            "eligibility_result_id": result_id,
            "share_cents": case.share_cents,
            "wait_until": case.wait_until,
            "waiting_for": case.waiting_for,
            "attempts": case.attempts,
            "retries": case.retries,
            "reference": case.reference,
            "marks": sorted(case.marks),
            "missing": list(case.missing),
            "shadow": case.shadow,
            "assigned_to": case.assigned_to,
            "form_reference": case.form_reference,
            "process_id": case.process_id,
            "process_version": case.process_version,
            "process_name": case.process_name[:200],
            "entered": case.entered,
            "step_since": case.step_since,
            "custom_step": case.custom_step,
            "priority": case.priority,
            "assigned_role": case.assigned_role,
            "board": case.board,
            "created_at": case.created_at,
            "updated_at": case.updated_at,
            **list_columns(cipher, case),
        }

    async def add_case(self, case: Case) -> None:
        self._session.add(IntakeCaseRow(id=case.id, **await self._case_values(case)))
        await self._session.flush()
        if self._stages is not None:
            await self._stages.started(case)

    async def get_case(self, tenant_id: UUID, case_id: UUID) -> Case | None:
        row = await self._session.scalar(
            select(IntakeCaseRow)
            .where(IntakeCaseRow.id == case_id, IntakeCaseRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        return await self._case(row) if row is not None else None

    async def lock_case(self, tenant_id: UUID, case_id: UUID) -> Case | None:
        # The row stays locked until the transaction ends; the case is read fresh.
        row = await self._session.scalar(
            select(IntakeCaseRow)
            .where(IntakeCaseRow.id == case_id, IntakeCaseRow.tenant_id == tenant_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return await self._case(row) if row is not None else None

    async def save_case(self, case: Case) -> None:
        found = (
            await self._session.execute(
                select(IntakeCaseRow.eligibility_result_id, IntakeCaseRow.stage).where(
                    IntakeCaseRow.id == case.id, IntakeCaseRow.tenant_id == case.tenant_id
                )
            )
        ).first()
        current = found[0] if found is not None else None
        await self._session.execute(
            update(IntakeCaseRow)
            .where(IntakeCaseRow.id == case.id, IntakeCaseRow.tenant_id == case.tenant_id)
            .values(**await self._case_values(case, current))
        )
        before = _stage(found[1]) if found is not None else None
        if self._stages is not None and before is not None and before != case.stage:
            await self._stages.moved(case, before)

    async def _cases(self, statement: Any) -> builtins.list[Case]:
        rows = await self._session.scalars(statement.execution_options(populate_existing=True))
        return await self._read_cases(list(rows))

    async def list_cases(
        self, tenant_id: UUID, *, limit: int, since: datetime | None = None
    ) -> builtins.list[Case]:
        statement = select(IntakeCaseRow).where(IntakeCaseRow.tenant_id == tenant_id)
        if since is not None:
            statement = statement.where(IntakeCaseRow.created_at >= since)
        return await self._cases(statement.order_by(IntakeCaseRow.created_at.desc()).limit(limit))

    async def work_cases(self, tenant_id: UUID, *, finished_limit: int) -> builtins.list[Case]:
        # Every case still worked, however old, then the newest finished or closed ones.
        working = await self._cases(
            select(IntakeCaseRow)
            .where(
                IntakeCaseRow.tenant_id == tenant_id,
                IntakeCaseRow.state.in_(_WORKED),
            )
            .order_by(IntakeCaseRow.created_at.desc())
        )
        if finished_limit <= 0:
            return working
        finished = await self._cases(
            select(IntakeCaseRow)
            .where(IntakeCaseRow.tenant_id == tenant_id, IntakeCaseRow.state.in_(_FINISHED))
            .order_by(IntakeCaseRow.created_at.desc())
            .limit(finished_limit)
        )
        return sorted([*working, *finished], key=lambda case: case.created_at, reverse=True)

    async def fill_list_columns(self, tenant_id: UUID, *, limit: int) -> int:
        """Keep the list columns (t_0061) of up to `limit` cases saved before them, the
        newest first. Only those columns change. How many were filled."""
        rows = await self._session.scalars(
            select(IntakeCaseRow)
            .where(IntakeCaseRow.tenant_id == tenant_id, IntakeCaseRow.confidence.is_(None))
            .order_by(IntakeCaseRow.created_at.desc())
            .limit(limit)
        )
        found = list(rows)
        if not found:
            return 0
        cipher = await self._cipher()
        for row in found:
            case = await self._case_part(row)
            await self._session.execute(
                update(IntakeCaseRow)
                .where(IntakeCaseRow.id == row.id, IntakeCaseRow.tenant_id == tenant_id)
                .values(**list_columns(cipher, case))
            )
        return len(found)

    async def get_cases(self, tenant_id: UUID, case_ids: Sequence[UUID]) -> builtins.list[Case]:
        if not case_ids:
            return []
        return await self._cases(
            select(IntakeCaseRow).where(
                IntakeCaseRow.tenant_id == tenant_id, IntakeCaseRow.id.in_(set(case_ids))
            )
        )

    async def cases_of_faxes(self, tenant_id: UUID, fax_ids: Sequence[UUID]) -> builtins.list[Case]:
        if not fax_ids:
            return []
        return await self._cases(
            select(IntakeCaseRow)
            .where(IntakeCaseRow.tenant_id == tenant_id, IntakeCaseRow.fax_id.in_(set(fax_ids)))
            .order_by(IntakeCaseRow.created_at.desc())
        )

    async def compliance_cases(self, tenant_id: UUID) -> builtins.list[Case]:
        # A document is stored as [kind, pages] or [kind, pages, fax]: containment finds
        # any with the chart notes kind.
        return await self._cases(
            select(IntakeCaseRow)
            .where(
                IntakeCaseRow.tenant_id == tenant_id,
                or_(
                    IntakeCaseRow.order_id.is_not(None) & (IntakeCaseRow.state != "closed"),
                    IntakeCaseRow.patient_id.is_not(None)
                    & IntakeCaseRow.documents.contains([["chart_notes"]]),
                ),
            )
            .order_by(IntakeCaseRow.created_at.desc())
        )

    async def due_cases(self, tenant_id: UUID, now: datetime) -> builtins.list[Case]:
        return await self._cases(
            select(IntakeCaseRow)
            .where(
                IntakeCaseRow.tenant_id == tenant_id,
                or_(
                    IntakeCaseRow.state == "running",
                    IntakeCaseRow.state.in_(("waiting", "done"))
                    & (IntakeCaseRow.wait_until <= now),
                ),
            )
            .order_by(IntakeCaseRow.created_at)
            .limit(200)
        )

    async def case_for_order(self, tenant_id: UUID, order_id: UUID) -> Case | None:
        found = await self._cases(
            select(IntakeCaseRow)
            .where(IntakeCaseRow.tenant_id == tenant_id, IntakeCaseRow.order_id == order_id)
            .order_by(IntakeCaseRow.created_at)
            .limit(1)
        )
        return found[0] if found else None

    async def cases_of_patient(self, tenant_id: UUID, patient_id: UUID) -> builtins.list[Case]:
        return await self._cases(
            select(IntakeCaseRow).where(
                IntakeCaseRow.tenant_id == tenant_id, IntakeCaseRow.patient_id == patient_id
            )
        )

    # ---- patients ----------------------------------------------------------------
    # Patients are contacts, kept by the shared `contacts` module since wave 1, step 5.

    async def repoint_patient(self, tenant_id: UUID, from_id: UUID, to_id: UUID) -> None:
        """Intake's own records of the merged patient. The orders are repointed by `orders`,
        which contacts tells of the merge in the same transaction."""
        for row in (IntakeCaseRow, IntakeOpportunityRow):
            await self._session.execute(
                update(row)
                .where(row.tenant_id == tenant_id, row.patient_id == from_id)
                .values(patient_id=to_id)
            )

    # ---- orders -------------------------------------------------------------------
    # Orders are kept by the shared `orders` module since wave 1, step 8. Intake keeps its
    # own facts of each order in `intake_order_facts`.

    async def _with_facts(self, shared: Sequence[SharedOrder]) -> builtins.list[Order]:
        if not shared:
            return []
        rows = await self._session.scalars(
            select(IntakeOrderFactsRow)
            .where(
                IntakeOrderFactsRow.tenant_id == shared[0].tenant_id,
                IntakeOrderFactsRow.order_id.in_([order.id for order in shared]),
            )
            .execution_options(populate_existing=True)
        )
        facts = {row.order_id: row for row in rows}
        return [intake_order(order, facts.get(order.id)) for order in shared]

    async def _save_facts(self, order: Order) -> None:
        values = _facts_values(order)
        await self._session.execute(
            insert(IntakeOrderFactsRow)
            .values(order_id=order.id, **values)
            .on_conflict_do_update(index_elements=["order_id"], set_=values)
        )

    async def orders_of(self, tenant_id: UUID, patient_id: UUID) -> builtins.list[Order]:
        return await self._with_facts(await self._orders.of_contact(tenant_id, patient_id))

    async def add_order(self, order: Order) -> None:
        await self._orders.record(shared_order(order, None), by_module=INTAKE)
        await self._save_facts(order)

    async def get_order(self, tenant_id: UUID, order_id: UUID) -> Order | None:
        shared = await self._orders.get(tenant_id, order_id)
        if shared is None:
            return None
        return (await self._with_facts([shared]))[0]

    async def get_orders(self, tenant_id: UUID, order_ids: Sequence[UUID]) -> builtins.list[Order]:
        if not order_ids:
            return []
        return await self._with_facts(await self._orders.get_many(tenant_id, list(order_ids)))

    async def save_order(self, order: Order) -> None:
        """Save what Intake changed. A changed state is a status move, made through
        `orders` with its history; an order a person put on hold stays on hold while
        Intake reads it as open."""
        before = await self._orders.get(order.tenant_id, order.id)
        if before is None:
            return
        await self._orders.update(shared_order(order, before))
        if order.state != _intake_state(before.status):
            await self._orders.move(
                order.tenant_id,
                order.id,
                order.state,
                by_module=INTAKE,
                reason=_MOVED_BY_INTAKE,
                run_checks=False,
            )
        await self._save_facts(order)

    async def expiring_orders(self, tenant_id: UUID, before: str) -> builtins.list[Order]:
        ids = await self._session.scalars(
            select(IntakeOrderFactsRow.order_id).where(
                IntakeOrderFactsRow.tenant_id == tenant_id,
                IntakeOrderFactsRow.authorization_expires != "",
                IntakeOrderFactsRow.authorization_expires <= before,
                IntakeOrderFactsRow.expiry_alerted.is_(False),
            )
        )
        return await self._with_facts(await self._orders.get_many(tenant_id, list(ids)))

    # ---- needs you ----------------------------------------------------------------
    # Kept by the shared `workqueue` module since wave 1, step 9. Intake reads only the
    # items it raised.

    async def add_item(self, item: NeedsYou) -> None:
        await self._work.raise_item(work_item(item))

    async def get_item(self, tenant_id: UUID, item_id: UUID) -> NeedsYou | None:
        found = await self._work.get_item(tenant_id, item_id)
        if found is None or found.raised_by_module != INTAKE:
            return None
        return needs_you(found)

    async def save_item(self, item: NeedsYou) -> None:
        await self._work.update_item(work_item(item))

    async def items(
        self, tenant_id: UUID, *, open_only: bool = True, case_id: UUID | None = None
    ) -> builtins.list[NeedsYou]:
        found = await self._work.module_items(
            tenant_id,
            module=INTAKE,
            open_only=open_only,
            record_type=_CASE if case_id is not None else None,
            record_id=case_id,
        )
        return [needs_you(item) for item in found]

    # ---- activity -----------------------------------------------------------------

    async def add_activity(self, activity: Activity) -> None:
        await self._session.execute(
            insert(IntakeActivityRow).values(
                id=activity.id,
                tenant_id=activity.tenant_id,
                case_id=activity.case_id,
                at=activity.at,
                sub=activity.sub,
                kind=activity.kind,
                text=activity.text,
            )
        )

    async def activity(
        self, tenant_id: UUID, *, limit: int, case_id: UUID | None = None
    ) -> builtins.list[Activity]:
        statement = select(IntakeActivityRow).where(IntakeActivityRow.tenant_id == tenant_id)
        if case_id is not None:
            statement = statement.where(IntakeActivityRow.case_id == case_id)
        rows = await self._session.scalars(
            statement.order_by(IntakeActivityRow.seq.desc()).limit(limit)
        )
        return [
            Activity(
                id=row.id,
                tenant_id=row.tenant_id,
                case_id=row.case_id,
                at=row.at,
                sub=cast(SubEmployee, row.sub),
                kind=cast(ActivityKind, row.kind),
                text=row.text,
            )
            for row in rows
        ]

    # ---- rules and fees --------------------------------------------------------

    async def rule_sets(
        self, tenant_id: UUID, *, every_version: bool = False
    ) -> builtins.list[RuleSet]:
        found: builtins.list[RuleSet] = []
        for kind in KIND_OF_SOURCE.values():
            current = await self._rules.current(tenant_id, RULES_OWNER, kind)
            if not every_version:
                found.extend(rule_set_of(shared, current=True) for shared in current)
                continue
            now = {shared.id for shared in current}
            found.extend(
                rule_set_of(shared, current=shared.id in now)
                for shared in await self._rules.listed(tenant_id, RULES_OWNER, kind)
            )
        return found

    async def process(self, tenant_id: UUID, scope: Mapping[str, str]) -> SharedRuleSet | None:
        # The client's processes are rule sets kept by `rules`, of Intake's kind `process`.
        return await self._rules.resolve(tenant_id, PROCESS_OWNER, PROCESS_KIND, scope)

    async def processes(self, tenant_id: UUID) -> builtins.list[SharedRuleSet]:
        found, _total = await self._rules.page(
            tenant_id, owner=PROCESS_OWNER, kind=PROCESS_KIND, limit=200
        )
        return found

    async def process_set(self, tenant_id: UUID, rule_set_id: UUID) -> SharedRuleSet | None:
        found = await self._rules.get(tenant_id, rule_set_id)
        if found is None or (found.owner, found.kind) != (PROCESS_OWNER, PROCESS_KIND):
            return None
        return found

    async def save_rule_set(
        self, tenant_id: UUID, rule_set: RuleSet, *, by: UUID | None = None
    ) -> RuleSet:
        if by is None:
            raise PermissionDeniedError("a person saves the qualification rules")
        saved = await self._rules.approve_now(
            tenant_id,
            RuleActor.person(by),
            RULES_OWNER,
            KIND_OF_SOURCE[rule_set.source],
            rule_scope(rule_set),
            rule_set_body(rule_set),
            name=rule_set.name,
        )
        return rule_set_of(saved, current=True)

    async def lcd_references(self, tenant_id: UUID) -> builtins.list[Lcd]:
        rows = await self._session.scalars(
            select(IntakeLcdReferenceRow)
            .where(IntakeLcdReferenceRow.tenant_id == tenant_id)
            .order_by(IntakeLcdReferenceRow.lcd_id)
        )
        return [
            Lcd(
                lcd_id=row.lcd_id,
                title=row.title,
                version=row.version,
                effective=row.effective,
                contractors=tuple(str(c) for c in row.contractors),
                hcpcs=tuple(str(c) for c in row.hcpcs),
                text=row.body,
                source=row.source,
                loaded_at=row.loaded_at,
            )
            for row in rows
        ]

    async def save_lcd_references(self, tenant_id: UUID, lcds: Sequence[Lcd]) -> None:
        for lcd in lcds:
            values: dict[str, Any] = {
                "title": lcd.title,
                "version": lcd.version,
                "effective": lcd.effective,
                "contractors": list(lcd.contractors),
                "hcpcs": list(lcd.hcpcs),
                "body": lcd.text,
                "source": lcd.source,
                "loaded_at": lcd.loaded_at or utcnow(),
            }
            await self._session.execute(
                insert(IntakeLcdReferenceRow)
                .values(tenant_id=tenant_id, lcd_id=lcd.lcd_id, **values)
                .on_conflict_do_update(index_elements=["tenant_id", "lcd_id"], set_=values)
            )

    async def hcpcs_codes(self, tenant_id: UUID, codes: Sequence[str]) -> dict[str, HcpcsCode]:
        if self._hcpcs is None or not codes:
            return {}
        return dict(await self._hcpcs.codes(tenant_id, codes))

    def _billing(self) -> FeeSchedule:
        if self._fees is None:
            raise ServiceUnavailableError("billing is not connected")
        return self._fees

    async def fee_lines(self, tenant_id: UUID) -> builtins.list[FeeLine]:
        return await self._billing().lines(tenant_id)

    async def replace_fee_lines(self, tenant_id: UUID, lines: Sequence[FeeLine]) -> None:
        await self._billing().replace(tenant_id, lines)

    # ---- outside writes -----------------------------------------------------------

    async def get_action(self, tenant_id: UUID, key: str) -> OutsideAction | None:
        row = await self._session.scalar(
            select(IntakeActionRow)
            .where(IntakeActionRow.key == key, IntakeActionRow.tenant_id == tenant_id)
            .execution_options(populate_existing=True)
        )
        if row is None:
            return None
        return OutsideAction(
            key=row.key,
            tenant_id=row.tenant_id,
            case_id=row.case_id,
            kind=row.kind,
            state="confirmed"
            if row.state == "confirmed"
            else "failed"
            if row.state == "failed"
            else "started",
            started_at=row.started_at,
            reference=row.reference,
            problem=row.problem,
        )

    async def save_action(self, action: OutsideAction) -> None:
        values = {
            "tenant_id": action.tenant_id,
            "case_id": action.case_id,
            "kind": action.kind,
            "state": action.state,
            "started_at": action.started_at,
            "reference": action.reference,
            "problem": action.problem,
        }
        await self._session.execute(
            insert(IntakeActionRow)
            .values(key=action.key, **values)
            .on_conflict_do_update(index_elements=["key"], set_=values)
        )

    # ---- opportunities ------------------------------------------------------------

    async def opportunity_rules(self, tenant_id: UUID) -> builtins.list[OpportunityRule]:
        rows = await self._session.scalars(
            select(IntakeOpportunityRuleRow).where(IntakeOpportunityRuleRow.tenant_id == tenant_id)
        )
        return [OpportunityRule(row.icd_prefix, row.suggestion) for row in rows]

    async def replace_opportunity_rules(
        self, tenant_id: UUID, rules: Sequence[OpportunityRule]
    ) -> None:
        await self._session.execute(
            delete(IntakeOpportunityRuleRow).where(IntakeOpportunityRuleRow.tenant_id == tenant_id)
        )
        self._session.add_all(
            IntakeOpportunityRuleRow(
                id=new_id(),
                tenant_id=tenant_id,
                icd_prefix=rule.icd_prefix,
                suggestion=rule.suggestion,
            )
            for rule in rules
        )
        await self._session.flush()

    async def add_opportunity(self, opportunity: Opportunity) -> None:
        self._session.add(
            IntakeOpportunityRow(
                id=opportunity.id,
                tenant_id=opportunity.tenant_id,
                case_id=opportunity.case_id,
                patient_id=opportunity.patient_id,
                suggestion=opportunity.suggestion,
                created_at=opportunity.created_at,
                dismissed=opportunity.dismissed,
            )
        )
        await self._session.flush()

    async def opportunities(self, tenant_id: UUID) -> builtins.list[Opportunity]:
        rows = await self._session.scalars(
            select(IntakeOpportunityRow)
            .where(
                IntakeOpportunityRow.tenant_id == tenant_id,
                IntakeOpportunityRow.dismissed.is_(False),
            )
            .order_by(IntakeOpportunityRow.created_at.desc())
            .limit(200)
        )
        return [
            Opportunity(
                id=row.id,
                tenant_id=row.tenant_id,
                case_id=row.case_id,
                patient_id=row.patient_id,
                suggestion=row.suggestion,
                created_at=row.created_at,
                dismissed=row.dismissed,
            )
            for row in rows
        ]

    async def dismiss_opportunity(self, tenant_id: UUID, opportunity_id: UUID) -> None:
        await self._session.execute(
            update(IntakeOpportunityRow)
            .where(
                IntakeOpportunityRow.id == opportunity_id,
                IntakeOpportunityRow.tenant_id == tenant_id,
            )
            .values(dismissed=True)
        )

    # ---- notes --------------------------------------------------------------------
    # Kept by the shared `workqueue` module since wave 1, step 9, on the case as the record.

    async def add_note(self, note: Note) -> None:
        await self._work.record_note(work_note(note))

    async def get_note(self, tenant_id: UUID, note_id: UUID) -> Note | None:
        found = await self._work.get_note(tenant_id, note_id)
        if found is None or found.record_type != _CASE:
            return None
        return intake_note(found)

    async def save_note(self, note: Note) -> None:
        await self._work.update_note(work_note(note))

    async def notes(
        self, tenant_id: UUID, *, case_id: UUID | None = None, open_only: bool = False
    ) -> builtins.list[Note]:
        found = await self._work.module_notes(
            tenant_id, record_type=_CASE, record_id=case_id, open_only=open_only
        )
        return [intake_note(note) for note in found]

    # ---- faxes arriving by email --------------------------------------------------
    # The marks of what was taken are kept by `workqueue` since wave 1, step 9.

    async def seen(self, tenant_id: UUID, keys: Sequence[str]) -> bool:
        return await self._work.seen(tenant_id, keys)

    async def mark_seen(self, tenant_id: UUID, keys: Sequence[str], fax_id: UUID) -> None:
        await self._work.mark_seen(tenant_id, keys, _FAX_OWNER, fax_id)

    # ---- the order status form, templates and messages ------------------------------

    async def case_by_reference(self, tenant_id: UUID, reference: str) -> Case | None:
        if not reference:
            return None
        found = await self._cases(
            select(IntakeCaseRow)
            .where(
                IntakeCaseRow.tenant_id == tenant_id,
                IntakeCaseRow.form_reference == reference,
            )
            .limit(1)
        )
        return found[0] if found else None

    # Kept by the shared `messaging` module since wave 2, step 1, under the owner
    # "intake"; the messages name their case as the record.

    async def templates(self, tenant_id: UUID) -> builtins.list[Template]:
        found = await self._messaging.saved_templates(tenant_id, TEMPLATE_OWNER)
        return [t for t in map(_template, found) if t is not None]

    async def template(self, tenant_id: UUID, kind: MessageKind, channel: str) -> Template | None:
        found = await self._messaging.saved_template(tenant_id, TEMPLATE_OWNER, kind, channel)
        return _template(found) if found is not None else None

    async def save_template(self, template: Template) -> None:
        await self._messaging.put_template(
            SharedTemplate(
                tenant_id=template.tenant_id,
                owner=TEMPLATE_OWNER,
                key=template.kind,
                channel=template.channel,
                body=template.body,
                version=template.version,
                updated_at=template.updated_at,
                updated_by=template.updated_by,
            )
        )

    async def add_message(self, message: SentMessage) -> None:
        await self._messaging.record(shared_message(message))

    async def save_message(self, message: SentMessage) -> None:
        await self._messaging.update(shared_message(message))

    async def get_message(self, tenant_id: UUID, message_id: UUID) -> SentMessage | None:
        found = await self._messaging.get(tenant_id, message_id)
        return intake_message(found) if found is not None else None

    async def messages(self, tenant_id: UUID, case_id: UUID) -> builtins.list[SentMessage]:
        return _messages(await self._messaging.for_record(tenant_id, CASE_RECORD, case_id))

    async def due_messages(self, tenant_id: UUID, now: datetime) -> builtins.list[SentMessage]:
        return _messages(await self._messaging.module_due(tenant_id, TEMPLATE_OWNER, now))

    async def message_by_provider(self, tenant_id: UUID, provider_id: str) -> SentMessage | None:
        if not provider_id:
            return None
        found = await self._messaging.by_provider(tenant_id, provider_id)
        return intake_message(found) if found is not None else None

    # ---- the patient's steps ------------------------------------------------------

    async def add_signature(self, signature: Signature) -> None:
        cipher = await self._cipher()
        record = {
            "text": signature.text,
            "name": signature.name,
            "drawing": base64.b64encode(signature.drawing).decode("ascii"),
            "ip": signature.ip,
            "user_agent": signature.user_agent,
        }
        self._session.add(
            IntakeSignatureRow(
                id=signature.id,
                tenant_id=signature.tenant_id,
                case_id=signature.case_id,
                document=signature.document,
                version_hash=signature.version_hash,
                template_version=signature.template_version,
                signed_at=signature.signed_at,
                record_sealed=cipher.seal(
                    json.dumps(record), place("intake_signatures", "record", signature.id)
                ),
            )
        )
        await self._session.flush()

    async def signatures(self, tenant_id: UUID, case_id: UUID) -> builtins.list[Signature]:
        rows = await self._session.scalars(
            select(IntakeSignatureRow)
            .where(IntakeSignatureRow.tenant_id == tenant_id, IntakeSignatureRow.case_id == case_id)
            .order_by(IntakeSignatureRow.signed_at)
        )
        found: builtins.list[Signature] = []
        cipher = await self._cipher()
        for row in rows:
            record: dict[str, Any] = json.loads(
                cipher.open(bytes(row.record_sealed), place("intake_signatures", "record", row.id))
            )
            found.append(
                Signature(
                    id=row.id,
                    tenant_id=row.tenant_id,
                    case_id=row.case_id,
                    document=paper_kind(row.document),
                    version_hash=row.version_hash,
                    template_version=row.template_version,
                    signed_at=row.signed_at,
                    text=str(record.get("text", "")),
                    name=str(record.get("name", "")),
                    drawing=base64.b64decode(str(record.get("drawing", ""))),
                    ip=str(record.get("ip", "")),
                    user_agent=str(record.get("user_agent", "")),
                )
            )
        return found

    def _scheduling(self) -> Appointments:
        if self._appointments is None:
            raise ServiceUnavailableError("scheduling is not connected")
        return self._appointments

    async def add_appointment(self, appointment: Appointment) -> None:
        await self._scheduling().add(appointment)

    async def save_appointment(self, appointment: Appointment) -> None:
        await self._scheduling().save(appointment)

    async def appointments(self, tenant_id: UUID, case_id: UUID) -> builtins.list[Appointment]:
        return await self._scheduling().of_case(tenant_id, case_id)

    async def taken_slots(
        self, tenant_id: UUID, start: datetime, end: datetime
    ) -> builtins.list[datetime]:
        return await self._scheduling().taken(tenant_id, start, end)

    def _payments(self) -> PatientPayments:
        if self._payment_requests is None:
            raise ServiceUnavailableError("billing is not connected")
        return self._payment_requests

    async def payment(self, tenant_id: UUID, case_id: UUID) -> Payment | None:
        return await self._payments().of_case(tenant_id, case_id)

    async def save_payment(self, payment: Payment) -> None:
        await self._payments().save(payment)

    def card_payments(self) -> CardPayments | None:
        found = self._payment_requests
        return found if isinstance(found, CardPayments) else None

    async def lock_slot(self, tenant_id: UUID, starts_at: datetime) -> None:
        # One advisory lock per tenant and setup time, released when the transaction ends.
        # The key is a 64-bit hash of both; a rare clash only makes one request wait.
        await self._session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": f"intake-slot:{tenant_id}:{starts_at.timestamp()}"},
        )

    async def link_guard(self, tenant_id: UUID, case_id: UUID) -> LinkGuard:
        # The row is made once, then held FOR UPDATE: a parallel request for the same order
        # waits here until this one commits, and then reads what it saved.
        await self._session.execute(
            insert(IntakeLinkGuardRow)
            .values(tenant_id=tenant_id, case_id=case_id, updated_at=utcnow())
            .on_conflict_do_nothing(index_elements=["tenant_id", "case_id"])
        )
        row = await self._session.scalar(
            select(IntakeLinkGuardRow)
            .where(IntakeLinkGuardRow.tenant_id == tenant_id, IntakeLinkGuardRow.case_id == case_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if row is None:
            return LinkGuard(tenant_id, case_id)
        return LinkGuard(
            tenant_id=row.tenant_id,
            case_id=row.case_id,
            wrong=row.wrong,
            today=row.today,
            day_started=row.day_started,
            locked_until=row.locked_until,
            blocked=row.blocked,
            feedback_at=row.feedback_at,
        )

    async def save_link_guard(self, guard: LinkGuard) -> None:
        await self._session.execute(
            update(IntakeLinkGuardRow)
            .where(
                IntakeLinkGuardRow.tenant_id == guard.tenant_id,
                IntakeLinkGuardRow.case_id == guard.case_id,
            )
            .values(
                wrong=guard.wrong,
                today=guard.today,
                day_started=guard.day_started,
                locked_until=guard.locked_until,
                blocked=guard.blocked,
                feedback_at=guard.feedback_at,
                updated_at=utcnow(),
            )
        )

    async def clear_link_tries(self, tenant_id: UUID, case_id: UUID) -> None:
        await self._session.execute(
            update(IntakeLinkGuardRow)
            .where(IntakeLinkGuardRow.tenant_id == tenant_id, IntakeLinkGuardRow.case_id == case_id)
            .values(
                wrong=0,
                today=0,
                day_started=None,
                locked_until=None,
                blocked=False,
                updated_at=utcnow(),
            )
        )

    async def active_orders(self, tenant_id: UUID) -> builtins.list[Order]:
        return await self._with_facts(await self._orders.not_cancelled(tenant_id))

    async def compliance_messages(self, tenant_id: UUID) -> builtins.list[SentMessage]:
        return _messages(
            await self._messaging.module_messages(tenant_id, TEMPLATE_OWNER, "compliance_request")
        )

    async def outgoing_messages(
        self, tenant_id: UUID, kinds: Sequence[MessageKind], *, limit: int = 1000
    ) -> builtins.list[SentMessage]:
        found: list[SentMessage] = []
        for kind in dict.fromkeys(kinds):
            found.extend(
                _messages(
                    await self._messaging.module_messages(
                        tenant_id, TEMPLATE_OWNER, kind, limit=limit
                    )
                )
            )
        return sorted(found, key=lambda message: message.created_at, reverse=True)
