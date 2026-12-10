"""The request to the doctor as it will be printed: its lines with reasons, the cover sheet,
the prefilled written order and, where the rules need one, the CMN page.

Kept apart from the engine so the engine's step and the "Request to doctor" screen build
exactly the same pages. Nothing here sends anything.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime

from connect.modules.intake.domain import messages
from connect.modules.intake.domain.case import Case
from connect.modules.intake.domain.doctor_request import (
    RequestLine,
    lines_to_send,
    request_lines,
    rx_line,
)
from connect.modules.intake.domain.forms import (
    LENGTH_OF_NEED,
    OrderStatusForm,
    cmn_page,
    order_status_form,
    proven_values,
    with_pages,
    written_order,
)
from connect.modules.intake.domain.npi_lookup import NPI_CONFIRMED, REGISTRY_NPI
from connect.modules.intake.domain.order_checks import RX_WHAT, RxItem
from connect.modules.intake.domain.order_lines import fax_words
from connect.modules.intake.domain.orders import Order
from connect.modules.intake.domain.request_tracking import PlannedStep, ReminderPlan
from connect.modules.intake.domain.rules import Requirement, RuleSet, leaves, missing_of
from connect.modules.intake.domain.templates import render
from connect.modules.intake.domain.workflow import Settings


@dataclass(frozen=True, slots=True)
class RequestView:
    """The request to the doctor as the screen shows it."""

    case: Case
    written: tuple[RequestLine, ...]
    """The lines written by code, removed ones too (the case's edits say which)."""
    sending: tuple[RequestLine, ...]
    """What would go now: the written lines not removed, then the added ones."""
    pages: tuple[bytes, ...]
    """Each page as a PNG."""
    page_count: int
    fax_number: str
    default_note: str
    """The cover note from the client's template, for "Use the template"."""
    problem: str
    """Why there is no preview, or empty."""
    already_sent: bool
    """True when this request went and nothing was changed since: Send would not send."""
    next_reminder: datetime | None
    plan: ReminderPlan | None = None
    """This order's reminders and days, and whether the patient is texted."""
    upcoming: tuple[PlannedStep, ...] = ()
    """The faxes still to go and the day a person is asked, from the next one on."""
    doctor_prefers: str = ""
    """How the directory says the doctor wants documents sent (`doctor_contact_preference`
    code: F fax, E email, B both), or empty when it does not say."""


def requirements_used(case: Case, rule_sets: Sequence[RuleSet]) -> dict[str, Requirement]:
    """Each requirement of the rule sets the case was last qualified with, by id, so a line
    can say what a criterion asks. A rule set no longer there is left out."""
    used = {tree.rule_set_id for tree in case.rule_trees}
    found: dict[str, Requirement] = {}
    for rule_set in rule_sets:
        if used and rule_set.id not in used:
            continue
        for requirement in leaves(rule_set.root):
            found.setdefault(requirement.id, requirement)
    return found


def rule_lines(case: Case, rule_sets: Sequence[RuleSet]) -> tuple[RequestLine, ...]:
    """The lines written by code for what the order still needs. When the checks give none
    but the case names what is missing (a person typed it at "Something is missing"), each
    of those is a line, with the reason that our staff asked for it."""
    lines = (
        *request_lines(case.checks, case.rule_trees, requirements_used(case, rule_sets)),
        *rx_lines(case),
    )
    if lines and set(case.missing) <= set(_qualified_missing(case)):
        return lines
    # What is asked is not what the rules found missing: a person said what is missing.
    return tuple(
        RequestLine(
            f"asked:{number}",
            text,
            "Our staff found this is needed to go ahead with the order.",
            "The document or detail named, signed and dated where that applies.",
        )
        for number, text in enumerate(case.missing, start=1)
    )


def rx_lines(case: Case) -> tuple[RequestLine, ...]:
    """One line for each Rx validity item missing or not valid at the last checks run."""
    run = case.checks_run
    if run is None:
        return ()
    return tuple(
        rx_line(item.key, item.label, RX_WHAT.get(item.key, item.label.lower()), item.why)
        for item in run.rx.blocking
        if not stays_internal(case, item)
    )


NPI_INTERNAL = "npi:internal"
"""The case mark the engine sets when the organization keeps NPI problems that are ours to
fix off the doctor's fax (`AccuracySettings.internal_npi_no_fax`)."""


def stays_internal(case: Case, item: RxItem) -> bool:
    """An Rx item that is ours to fix and must not become a request to the doctor. A
    missing NPI that our directory and the public registry already gave (`REGISTRY_NPI`,
    only when the organization asked for the lookup) is confirmed by a person instead."""
    if item.key == "npi" and item.status == "missing" and registry_npi(case):
        return True
    return NPI_INTERNAL in case.marks and item.internal


def registry_npi(case: Case) -> str:
    """The NPI found active in the registry for this order's doctor, when it was looked
    up before asking the doctor (`domain/npi_lookup.py`); empty otherwise."""
    return next(
        (mark.removeprefix(REGISTRY_NPI) for mark in case.marks if mark.startswith(REGISTRY_NPI)),
        "",
    )


def registry_npi_confirmed(case: Case) -> bool:
    """A person confirmed the NPI the registry found for the doctor (`registry_before_doctor`):
    nothing about the missing NPI is left to fix or to ask."""
    found = registry_npi(case)
    return bool(found) and f"{NPI_CONFIRMED}{found}" in case.marks


def rx_internal(case: Case) -> tuple[RxItem, ...]:
    """The blocking Rx items a person at the organization fixes, not the doctor."""
    run = case.checks_run
    if run is None:
        return ()
    confirmed = registry_npi_confirmed(case)
    return tuple(
        item
        for item in run.rx.blocking
        if stays_internal(case, item)
        and not (confirmed and item.key == "npi" and item.status == "missing")
    )


def rx_missing(case: Case) -> tuple[str, ...]:
    """What the Rx checks found missing or not valid, as `case.missing` names it. A
    problem that is ours to fix is not among it: it never goes to the doctor."""
    run = case.checks_run
    if run is None:
        return ()
    return tuple(item.problem for item in run.rx.blocking if not stays_internal(case, item))


def _qualified_missing(case: Case) -> tuple[str, ...]:
    """What the last qualification found missing, worked out as `Qualification.missing`
    does, so it can be told apart from what a person typed. The Rx checks' problems are
    part of it."""
    if case.rule_trees:
        found: list[str] = []
        for tree in case.rule_trees:
            labels = {check.id: check.label for check in case.checks}
            found.extend(missing_of(tree.root, labels))
        return tuple(dict.fromkeys((*found, *rx_missing(case))))
    return tuple(
        dict.fromkeys(
            (
                *(check.label for check in case.checks if check.counts and check.outcome == "fail"),
                *rx_missing(case),
            )
        )
    )


def lines_for(case: Case, rule_sets: Sequence[RuleSet]) -> tuple[RequestLine, ...]:
    """What goes to the doctor: the lines written by code less those a person removed, then
    those a person added."""
    return lines_to_send(rule_lines(case, rule_sets), case.doctor_request)


def cmn_for(case: Case, order: Order, rule_sets: Sequence[RuleSet]) -> tuple[str, ...] | None:
    """The codes that need a CMN page, or None. A product needs one when a rule set that
    applies to it says so and no CMN is on the order yet."""
    if any(document.kind == "cmn" for document in case.documents):
        return None
    codes = {item.hcpcs for item in order.items}
    needing = tuple(
        dict.fromkeys(
            code
            for rule_set in rule_sets
            if rule_set.needs_cmn
            for code in (rule_set.hcpcs, *rule_set.codes)
            if code in codes
        )
    )
    return needing or None


def cmn_questions(rule_sets: Sequence[RuleSet], codes: Sequence[str]) -> tuple[str, ...]:
    """The rule sets' own questions for these codes, as the practitioner answers them."""
    found: list[str] = []
    for rule_set in rule_sets:
        if not rule_set.needs_cmn or not ({rule_set.hcpcs, *rule_set.codes} & set(codes)):
            continue
        found.extend(r.label for r in leaves(rule_set.root) if r.kind == "question")
    return tuple(dict.fromkeys(found))


def proven_of(case: Case) -> dict[str, tuple[str, ...]]:
    """The case's values that may be printed for the prescriber to sign: High or confirmed
    by a person, and for a single field, every reading agreeing."""
    return proven_values((v.name, v.value, v.confidence) for v in case.values)


def cover_note(case: Case, settings: Settings, template: str, order_number: str, pages: int) -> str:
    """The note on the cover sheet: the person's note for this order, or the client's
    wording with its fields filled. No patient detail goes on a cover sheet."""
    if case.doctor_request.cover_note:
        return case.doctor_request.cover_note
    return render(
        "doctor_cover_note",
        template,
        {
            "client_name": settings.practice_name,
            "client_phone": settings.callback_phone,
            "client_fax": settings.return_fax,
            "order_number": order_number,
            "reference": case.form_reference,
            "page_count": str(pages),
        },
    ).strip()


def request_form(
    case: Case,
    order: Order,
    settings: Settings,
    fax_number: str,
    *,
    rule_sets: Sequence[RuleSet],
    note_template: str,
    date: str,
    lines: Sequence[RequestLine] | None = None,
    reminder: int = 0,
    final: bool = False,
    on_file: Sequence[tuple[str, str]] = (),
    names: Mapping[str, str] | None = None,
) -> OrderStatusForm:
    """Every page of the request: the cover sheet, the order status form with a reason for
    each line, the prefilled written order when a prescription or an order detail is
    asked for, and the CMN page when the rules need one. `names` are the items' names by
    code (`application/item_names.py`); without them the words on the fax name an item."""
    named = names or {}
    asked = tuple(lines) if lines is not None else lines_for(case, rule_sets)
    form = order_status_form(
        client_name=settings.practice_name,
        client_phone=settings.callback_phone,
        client_fax=settings.return_fax,
        doctor_name=order.physician_name,
        doctor_fax=fax_number,
        reference=case.form_reference,
        date=date,
        patient_initials=messages.initials(
            case.value("patient_first_name"), case.value("patient_last_name")
        ),
        patient_dob=case.value("patient_dob"),
        order_number=order.number,
        missing=tuple(line.what for line in asked),
        length_of_need_labels=(
            check.label
            for check in case.checks
            if check.kind == "field" and check.key == LENGTH_OF_NEED
        ),
        on_file=on_file,
        reminder=reminder,
        final=final,
        lines=asked,
        doctor_npi=order.physician_npi or case.value("physician_npi"),
        ordered=tuple(
            (named.get(item.hcpcs) or fax_words(item.hcpcs, case.values), item.hcpcs)
            for item in order.items
        ),
    )
    written = written_order(
        proven_of(case),
        supplier_name=settings.practice_name,
        supplier_phone=settings.callback_phone,
        supplier_fax=settings.return_fax,
        reference=case.form_reference,
        item_codes=[item.hcpcs for item in order.items],
        descriptions=named,
    )
    codes = cmn_for(case, order, rule_sets)
    cmn = cmn_page(written, codes, cmn_questions(rule_sets, codes)) if codes else None
    signed = written if needs_written_order(asked) else None
    # The cover sheet, the form, and the written order and CMN page when they go.
    pages = 2 + (signed is not None) + (cmn is not None)
    return with_pages(
        form,
        note=cover_note(case, settings, note_template, order.number, pages),
        written=signed,
        cmn=cmn,
        client_phone=settings.callback_phone,
        client_fax=settings.return_fax,
        doctor_fax=fax_number,
    )


WRITTEN_ORDER_KEYS = frozenset(
    {
        "document:prescription",
        "field:order_date",
        "field:signed_date",
        "field:length_of_need",
        "field:hcpcs_codes",
        "field:icd10_codes",
        "field:physician_npi",
        "field:physician_name",
    }
)
"""Lines a signed written order answers: the prefilled order goes with the request when
one of these is asked for."""


def needs_written_order(lines: Sequence[RequestLine]) -> bool:
    for line in lines:
        if line.key in WRITTEN_ORDER_KEYS or line.key.startswith("signed_within_days:"):
            return True
        if line.key.startswith("any:") and any(
            part in WRITTEN_ORDER_KEYS for part in line.key.removeprefix("any:").split("|")
        ):
            return True
        if line.key.startswith("person:") and line.what == "Prescription":
            return True
    return False
