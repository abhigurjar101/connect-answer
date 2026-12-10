"""The fixed checks on every order beside the client's rule sets (wireframe page 6).

- Rx validity: a checklist over the prescription or written order, the same for every
  client and every order: the patient's name and date of birth, each item with its
  quantity, the ordering practitioner's NPI (valid and, for Medicare, enrolled to order),
  the practitioner's signature, a legible signature date, and the length of need. Each
  item is OK, Missing, Invalid or Not checked, with the words and the page it rests on.
  Code decides every result: a model only read the values, and each was checked against
  the words on its page before it was kept. "Not checked" is never shown as OK.
- The record of a checks run: the matrix the order was checked under (order type x payer
  x HCPCS), the rule sets and versions used, and the Rx checks' version.
- The Same or Similar result with its source, time, codes and look-back, from a check the
  employee ran or one a person recorded themselves (`manual_result`, decision P31).

Nothing here reaches outside: what an outside check answered is passed in.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime, timedelta
from typing import Any, Literal, cast
from uuid import UUID

from connect.modules.intake.domain.directory import npi_valid
from connect.modules.intake.domain.fields import words
from connect.modules.intake.domain.order_type import KIND_LABEL
from connect.platform.common.errors import ValidationError

RX_CHECKS_VERSION = 2
"""Raised whenever what the Rx checklist checks changes, so a run names what it used.
2 (1 December 2026): the length of need warns and no longer blocks."""

RxStatus = Literal["ok", "missing", "invalid", "not_checked"]
RX_STATUS_LABEL: dict[str, str] = {
    "ok": "OK",
    "missing": "Missing",
    "invalid": "Invalid",
    "not_checked": "Not checked",
}
RX_ITEMS: tuple[tuple[str, str], ...] = (
    ("patient", "Patient name / DOB"),
    ("items", "Item & quantity"),
    ("npi", "NPI valid / enrolled"),
    ("signature", "Practitioner signature"),
    ("signature_date", "Signature date legible"),
    ("length_of_need", "Length of need"),
)
RX_LABEL: dict[str, str] = dict(RX_ITEMS)
RX_WHAT: dict[str, str] = {
    "patient": "the patient's name and date of birth",
    "items": "each item ordered and its quantity",
    "npi": "the ordering practitioner's NPI",
    "signature": "the practitioner's signature",
    "signature_date": "a legible date next to the signature",
    "length_of_need": "the length of need",
}
"""What a standard written order must show, as the request to the doctor says it."""

SURE = frozenset({"high", "confirmed"})

WARN_ONLY = frozenset({"length_of_need"})
"""Items that warn when missing or not valid but never block a clean order and are not
asked of the doctor by code (owner decision, 1 December 2026). Every other item is one
Medicare requires on a standard written order and blocks."""


@dataclass(frozen=True, slots=True)
class Seen:
    """One value read from the documents, as the checks need it."""

    value: str
    quote: str = ""
    page: int = 0
    confidence: str = "confirmed"
    fax_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class Enrollment:
    """What the outside checks of the NPI answered. `None` fields were not asked."""

    medicare: bool
    """Whether the order's payer is Medicare: only then is enrollment needed."""
    enrolled: bool | None = None
    """From the Order and Referring file. None: not checked."""
    enrollment_problem: str = ""
    """Why enrollment was not checked, when it was needed."""
    registry_found: bool | None = None
    """From NPPES. None: not asked (off by default)."""
    registry_active: bool = True
    registry_name: str = ""
    """The last name (or organization) NPPES gives for the NPI."""
    registry_individual: bool = True


NpiReason = Literal[
    "ok",
    "missing_on_document",
    "registry_only",
    "uncertain_read",
    "invalid_check_digit",
    "registry_not_found",
    "registry_inactive",
    "registry_mismatch",
    "not_enrolled",
    "enrollment_not_checked",
    "not_in_physician_list",
    "ambiguous_identity",
    "internal_approval_pending",
    "directory_missing_npi",
    "directory_npi_differs",
]
"""Why the NPI item came out as it did, beside its status (master prompt v4, section 10).
The status and its meaning are unchanged: the reason names it."""
NPI_REASON_LABEL: dict[str, str] = {
    "ok": "NPI on the prescription and checked",
    "missing_on_document": "NPI missing on the prescription",
    "registry_only": "NPI known only from the registry or our list, not on the prescription",
    "uncertain_read": "NPI read uncertainly: a person checks the page",
    "invalid_check_digit": "NPI check digit wrong",
    "registry_not_found": "NPI not in the NPI registry",
    "registry_inactive": "NPI not active in the NPI registry",
    "registry_mismatch": "NPI belongs to another practitioner in the registry",
    "not_enrolled": "Practitioner not enrolled in Medicare to order",
    "enrollment_not_checked": "Medicare enrollment not checked",
    "not_in_physician_list": "NPI on the prescription but not in our physician list",
    "ambiguous_identity": "More than one doctor could be meant: a person decides",
    "internal_approval_pending": "Doctor in our list waits for internal approval",
    "directory_missing_npi": (
        "Our directory has this doctor without an NPI: a gap in our setup, not the doctor's"
    ),
    "directory_npi_differs": (
        "Our directory has this doctor under another NPI: check the doctor's record"
    ),
}
INTERNAL_NPI_REASONS = frozenset(
    {
        "uncertain_read",
        "not_in_physician_list",
        "ambiguous_identity",
        "internal_approval_pending",
        "directory_missing_npi",
        "directory_npi_differs",
    }
)
"""NPI reasons that are ours to fix: a person corrects our records or the reading. They
never become a request to the doctor."""


@dataclass(frozen=True, slots=True)
class NpiKnown:
    """What our own records say about the NPI, for its reason. `None`: not looked up."""

    in_list: bool | None = None
    """Whether a doctor in our physician list has this NPI."""
    ambiguous: bool = False
    """More than one doctor in our list could be the one meant."""
    pending_approval: bool = False
    """The doctor in our list is not approved yet (inactive, or added by Intake and not
    reviewed by a person)."""
    elsewhere: str = ""
    """An NPI known from the order, our list or the registry when the documents show none.
    It never stands in for the NPI on the prescription."""
    directory: str = ""
    """The one doctor of the same name in our directory, when the NPI on the documents is
    not in it: `missing_npi` (kept without an NPI: our setup has a gap) or `differs` (kept
    under another NPI: a conflicting identity). Empty: not compared, or nothing to say."""


@dataclass(frozen=True, slots=True)
class RxItem:
    key: str
    status: RxStatus
    why: str
    quote: str = ""
    page: int = 0
    fax_id: UUID | None = None
    field: str = ""
    """The value the evidence is of, so the viewer can outline it."""
    reason: str = ""
    """For the NPI: a `NpiReason`. Empty for the other items and for runs kept before."""
    warn_only: bool | None = None
    """Set by the payer's approved prescription rules (wave 3, when the organization's
    switch is on): True only warns, False blocks. None: the fixed level (`WARN_ONLY`)."""

    @property
    def label(self) -> str:
        return RX_LABEL.get(self.key, self.key)

    @property
    def internal(self) -> bool:
        """An NPI problem that is ours to fix, never asked of the doctor."""
        return self.reason in INTERNAL_NPI_REASONS

    @property
    def reason_label(self) -> str:
        return NPI_REASON_LABEL.get(self.reason, "")

    @property
    def warning(self) -> bool:
        """Missing or not valid on an item that only warns (the length of need)."""
        warns = self.key in WARN_ONLY if self.warn_only is None else self.warn_only
        return warns and self.status in ("missing", "invalid")

    @property
    def problem(self) -> str:
        """The line in the result summary. Empty when the item is OK."""
        if self.status == "ok":
            return ""
        if self.warning:
            said = "not given" if self.status == "missing" else "not valid"
            return f"Warning: {self.label.lower()} {said}"
        if self.key == "signature_date" and self.status == "invalid":
            return "Rx: signature date illegible"
        word = {"missing": "missing", "invalid": "not valid", "not_checked": "not checked"}
        return f"Rx: {self.label.lower()} {word[self.status]}"


@dataclass(frozen=True, slots=True)
class RxResult:
    items: tuple[RxItem, ...]
    version: int = RX_CHECKS_VERSION

    @property
    def blocking(self) -> tuple[RxItem, ...]:
        """Missing or invalid: these block a clean order and go to the doctor. Warnings
        are not among them."""
        return tuple(
            item
            for item in self.items
            if item.status in ("missing", "invalid") and not item.warning
        )

    @property
    def warnings(self) -> tuple[RxItem, ...]:
        """Missing or not valid on an item that only warns: shown, never blocking."""
        return tuple(item for item in self.items if item.warning)

    @property
    def not_checked(self) -> tuple[RxItem, ...]:
        return tuple(item for item in self.items if item.status == "not_checked")

    @property
    def summary(self) -> str:
        """ "OK", or "Invalid - 2 issues", as the section's head says it."""
        count = len(self.blocking)
        if count:
            return f"Invalid - {count} issue{'s' if count != 1 else ''}"
        warned = len(self.warnings)
        tail = f" - {warned} warning{'s' if warned != 1 else ''}" if warned else ""
        if self.not_checked:
            return f"OK so far - some not checked{tail}"
        return f"OK{tail}"


def _item(key: str, status: RxStatus, why: str, seen: Seen | None, field: str) -> RxItem:
    if seen is None:
        return RxItem(key, status, why)
    return RxItem(key, status, why, seen.quote, seen.page, seen.fax_id, field)


def check_patient(values: Mapping[str, Seen], on_file: tuple[str, str, str] | None) -> RxItem:
    """Name and date of birth are on the order and match the patient on file, if any."""
    first = values.get("patient_first_name")
    last = values.get("patient_last_name")
    dob = values.get("patient_dob")
    missing = [
        what
        for what, seen in (("first name", first), ("last name", last), ("date of birth", dob))
        if seen is None or not seen.value.strip()
    ]
    shown = dob or last or first
    if missing:
        return _item(
            "patient",
            "missing",
            f"The order does not show the patient's {', '.join(missing)}.",
            shown,
            "patient_dob" if dob else "patient_last_name",
        )
    assert first is not None and last is not None and dob is not None
    if on_file is not None:
        file_first, file_last, file_dob = on_file
        names = {words(first.value), words(last.value)}
        if names != {words(file_first), words(file_last)} or (file_dob and dob.value != file_dob):
            return _item(
                "patient",
                "invalid",
                "The name or date of birth on the order does not match the patient on file.",
                dob,
                "patient_dob",
            )
    return _item("patient", "ok", "Name and date of birth are on the order.", dob, "patient_dob")


def check_items(items: Sequence[tuple[str, int]], codes_read: Mapping[str, Seen]) -> RxItem:
    """Each item ordered, with a quantity. A code a person added counts like one read."""
    if not items:
        return RxItem("items", "missing", "No item is on the order.")
    bad = [code for code, units in items if units < 1]
    if bad:
        return RxItem("items", "invalid", f"No quantity for {', '.join(bad)}.")
    first = next((codes_read[code] for code, _units in items if code in codes_read), None)
    listed = ", ".join(f"{code} x {units}" for code, units in items)
    return _item("items", "ok", f"Items on the order: {listed}.", first, "hcpcs_codes")


def check_npi(
    npi: Seen | None, physician: str, found: Enrollment, known: NpiKnown | None = None
) -> RxItem:
    """The NPI item with its reason beside its status. The status is decided exactly as
    before (`_npi_status`); the reason names it more closely from our own records."""
    item = _npi_status(npi, physician, found)
    return replace(item, reason=_npi_reason(item, npi, found, known or NpiKnown()))


def _npi_reason(item: RxItem, npi: Seen | None, found: Enrollment, known: NpiKnown) -> str:
    if item.status == "missing":
        return "registry_only" if known.elsewhere.strip() else "missing_on_document"
    if item.status == "invalid":
        number = npi.value.strip() if npi is not None else ""
        if not npi_valid(number):
            if npi is not None and npi.confidence not in SURE:
                return "uncertain_read"
            return "invalid_check_digit"
        if found.registry_found is False:
            return "registry_not_found"
        if found.registry_found and not found.registry_active:
            return "registry_inactive"
        if "belongs to" in item.why:
            return "registry_mismatch"
        return "not_enrolled"
    # OK or not checked: our own records may still need a person.
    if npi is not None and npi.confidence not in SURE:
        return "uncertain_read"
    if known.directory == "missing_npi":
        return "directory_missing_npi"
    if known.directory == "differs":
        return "directory_npi_differs"
    if known.ambiguous:
        return "ambiguous_identity"
    if known.pending_approval:
        return "internal_approval_pending"
    if known.in_list is False:
        return "not_in_physician_list"
    if item.status == "not_checked":
        return "enrollment_not_checked"
    return "ok"


def _npi_status(npi: Seen | None, physician: str, found: Enrollment) -> RxItem:
    """The NPI is there, has a right check digit, and, for Medicare, may order DMEPOS. When
    the registry is switched on, it names the same practitioner."""
    if npi is None or not npi.value.strip():
        return RxItem("npi", "missing", "The order does not show the practitioner's NPI.")
    number = npi.value.strip()

    def item(status: RxStatus, why: str) -> RxItem:
        return _item("npi", status, why, npi, "physician_npi")

    if not npi_valid(number):
        return item("invalid", f"NPI {number} does not have a right check digit.")
    if found.registry_found is False:
        return item("invalid", f"NPI {number} is not in the NPI registry (NPPES).")
    if found.registry_found and not found.registry_active:
        return item("invalid", f"NPI {number} is not active in the NPI registry (NPPES).")
    if found.registry_found and found.registry_name and physician.strip():
        said = set(words(physician).split())
        if not set(words(found.registry_name).split()) <= said:
            return item(
                "invalid",
                f"NPI {number} belongs to {found.registry_name} in the NPI registry, not to "
                f"{physician.strip()}.",
            )
    checked = "Check digit right"
    if found.registry_found:
        checked += "; found in the NPI registry"
    if not found.medicare:
        return item("ok", f"{checked}. Medicare enrollment is not needed for this payer.")
    if found.enrolled is None:
        why = found.enrollment_problem or "No Order and Referring file is set."
        return item("not_checked", f"{checked}. Medicare enrollment not checked: {why}")
    if not found.enrolled:
        return item(
            "invalid",
            f"NPI {number} is not enrolled in Medicare to order DMEPOS (CMS Order and "
            "Referring file).",
        )
    return item("ok", f"{checked}; enrolled to order DMEPOS (CMS Order and Referring file).")


def check_signature(signature: Seen | None) -> RxItem:
    if signature is None or not signature.value.strip():
        return RxItem("signature", "missing", "No practitioner signature was found on the order.")
    return _item(
        "signature",
        "ok",
        "A practitioner signature is on the order.",
        signature,
        "practitioner_signature",
    )


def check_signature_date(signed: Seen | None) -> RxItem:
    """Present and read at high confidence, or confirmed by a person."""
    if signed is None or not signed.value.strip():
        return RxItem("signature_date", "missing", "No date next to the signature was found.")
    if signed.confidence not in SURE:
        return _item(
            "signature_date",
            "invalid",
            f"The signature date was read at {signed.confidence} confidence only: it is not "
            "legible enough. Confirm it, or ask the doctor.",
            signed,
            "signed_date",
        )
    return _item("signature_date", "ok", "The signature date is legible.", signed, "signed_date")


def check_length_of_need(read: Seen | None, on_order: int | None) -> RxItem:
    """A warning only when missing or not a number of months from 1 to 99 (99 is for life)."""
    if read is not None and read.value.strip():
        months = read.value.strip()
        if not months.isdigit() or not 1 <= int(months) <= 99:
            return _item(
                "length_of_need",
                "invalid",
                f"The length of need {months!r} is not a number of months from 1 to 99.",
                read,
                "length_of_need",
            )
        said = "for life" if months == "99" else f"{months} months"
        return _item("length_of_need", "ok", f"Length of need: {said}.", read, "length_of_need")
    if on_order is not None:
        said = "for life" if on_order == 99 else f"{on_order} months"
        return RxItem("length_of_need", "ok", f"Length of need on the order: {said}.")
    return RxItem("length_of_need", "missing", "The order does not say the length of need.")


def check_rx(
    values: Mapping[str, Seen],
    *,
    items: Sequence[tuple[str, int]],
    codes_read: Mapping[str, Seen],
    on_file: tuple[str, str, str] | None,
    physician: str,
    enrollment: Enrollment,
    length_on_order: int | None,
    npi_known: NpiKnown | None = None,
) -> RxResult:
    """The Rx validity checklist, in its fixed order."""
    return RxResult(
        (
            check_patient(values, on_file),
            check_items(items, codes_read),
            check_npi(values.get("physician_npi"), physician, enrollment, npi_known),
            check_signature(values.get("practitioner_signature")),
            check_signature_date(values.get("signed_date")),
            check_length_of_need(values.get("length_of_need"), length_on_order),
        )
    )


RX_LEVEL_KEYS = ("required", "warn")
"""A payer's level for a prescription item (`rules`' `rx_requirements`)."""


def apply_payer_requirements(result: RxResult, levels: Mapping[str, str] | None) -> RxResult:
    """The checklist under the payer's approved prescription rules: an item `required`
    blocks when missing or not valid, one at `warn` only warns. None (the organization's
    switch is off, or no rule set fits): the checklist as it is."""
    if not levels:
        return result
    return replace(
        result,
        items=tuple(
            replace(item, warn_only=levels[item.key] == "warn")
            if levels.get(item.key) in RX_LEVEL_KEYS
            else item
            for item in result.items
        ),
    )


# ---- a checks run ------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RuleUsed:
    rule_set_id: UUID
    name: str
    version: int
    source: str


@dataclass(frozen=True, slots=True)
class ChecksRun:
    """One run of qualification and the Rx checks on an order."""

    at: datetime
    order_type: str
    """`new_setup`, `resupply`, `replacement` or `recertification` (`domain/order_type.py`)."""
    payer_id: str
    payer_name: str
    codes: tuple[str, ...]
    rules: tuple[RuleUsed, ...]
    rx: RxResult
    by_person: bool = False
    """True when a person pressed "Re-run checks"."""

    @property
    def matrix(self) -> str:
        """ "New setup x Medicare x E0601": what the required documents were chosen by."""
        kind = KIND_LABEL.get(cast(Any, self.order_type), "Order")
        payer = self.payer_name or self.payer_id or "Payer not known"
        return f"{kind} x {payer} x {', '.join(self.codes) or 'No item'}"

    @property
    def versions(self) -> str:
        """ "Rules run: CPAP v1, Rx checks v1" for the activity."""
        used = ", ".join(f"{rule.name or 'Rule set'} v{rule.version}" for rule in self.rules)
        return f"Rules run: {used or 'no rule set'}, Rx checks v{self.rx.version}"


def open_problems(
    checks: Sequence[Any], marks: Mapping[str, bool], rx: RxResult | None
) -> tuple[str, ...]:
    """Every open problem on the order, for the result summary: documents missing, rules
    not met, rules waiting for a person's review, and Rx items not OK. `checks` are the
    kept `RuleCheck`s; a person's mark (by requirement id) decides where there is one.
    Rx warnings are not open problems: `open_warnings` lists them."""
    found: list[str] = []
    for check in checks:
        if not check.counts:
            continue
        mark = marks.get(check.id)
        outcome = check.outcome if mark is None else ("pass" if mark else "fail")
        if outcome == "pass":
            continue
        if outcome == "needs_review":
            found.append(f"{check.label}: pending review")
        elif check.kind == "document":
            found.append(f"Document missing: {check.label}")
        else:
            found.append(f"Rule not met: {check.label}")
    if rx is not None:
        found.extend(item.problem for item in rx.items if item.problem and not item.warning)
    return tuple(dict.fromkeys(found))


def open_warnings(rx: RxResult | None) -> tuple[str, ...]:
    """The Rx warnings for the result summary: "Warning: length of need not given"."""
    return tuple(item.problem for item in rx.warnings) if rx is not None else ()


def rx_json(result: RxResult) -> dict[str, Any]:
    return {
        "v": result.version,
        "items": [
            [
                i.key,
                i.status,
                i.why,
                i.quote,
                i.page,
                str(i.fax_id) if i.fax_id else None,
                i.field,
                *([i.reason] if i.reason else []),
            ]
            for i in result.items
        ],
        **(
            {
                "levels": {
                    i.key: ("warn" if i.warn_only else "required")
                    for i in result.items
                    if i.warn_only is not None
                }
            }
            if any(i.warn_only is not None for i in result.items)
            else {}
        ),
    }


_STATUSES: dict[str, RxStatus] = {
    "ok": "ok",
    "missing": "missing",
    "invalid": "invalid",
    "not_checked": "not_checked",
}


def _uuid(value: object) -> UUID | None:
    try:
        return UUID(str(value)) if value else None
    except ValueError:
        return None


def rx_of(raw: object) -> RxResult | None:
    if not isinstance(raw, dict):
        return None
    item = cast(dict[str, Any], raw)
    rows: list[RxItem] = []
    for row in cast(list[Any], item.get("items") or []):
        if not isinstance(row, list) or len(cast(list[Any], row)) < 7:
            continue
        line = cast(list[Any], row)
        status = _STATUSES.get(str(line[1]))
        if status is None:
            continue
        rows.append(
            RxItem(
                str(line[0]),
                status,
                str(line[2]),
                str(line[3] or ""),
                int(line[4] or 0),
                _uuid(line[5]),
                str(line[6] or ""),
                str(line[7] or "") if len(line) > 7 else "",
            )
        )
    levels = item.get("levels")
    kept = RxResult(tuple(rows), int(item.get("v") or RX_CHECKS_VERSION))
    if isinstance(levels, dict):
        return apply_payer_requirements(
            kept, {str(k): str(v) for k, v in cast(dict[str, Any], levels).items()}
        )
    return kept


def run_json(run: ChecksRun | None) -> dict[str, Any] | None:
    if run is None:
        return None
    return {
        "at": run.at.isoformat(),
        "type": run.order_type,
        "payer": run.payer_id,
        "payer_name": run.payer_name,
        "codes": list(run.codes),
        "rules": [[str(r.rule_set_id), r.name, r.version, r.source] for r in run.rules],
        "rx": rx_json(run.rx),
        "by_person": run.by_person,
    }


def run_of(raw: object) -> ChecksRun | None:
    """A run a case kept. None when it does not read."""
    if not isinstance(raw, dict):
        return None
    item = cast(dict[str, Any], raw)
    rx = rx_of(item.get("rx"))
    try:
        at = datetime.fromisoformat(str(item.get("at")))
    except ValueError:
        return None
    if rx is None:
        return None
    rules: list[RuleUsed] = []
    for row in cast(list[Any], item.get("rules") or []):
        if isinstance(row, list) and len(cast(list[Any], row)) == 4:
            line = cast(list[Any], row)
            found = _uuid(line[0])
            if found is not None:
                rules.append(RuleUsed(found, str(line[1]), int(line[2]), str(line[3])))
    return ChecksRun(
        at=at,
        order_type=str(item.get("type") or ""),
        payer_id=str(item.get("payer") or ""),
        payer_name=str(item.get("payer_name") or ""),
        codes=tuple(str(code) for code in cast(list[Any], item.get("codes") or [])),
        rules=tuple(rules),
        rx=rx,
        by_person=item.get("by_person") is True,
    )


# ---- Same or Similar ---------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SameSimilarResult:
    """One Same or Similar check, as it is kept on the order and on the patient's file."""

    similar_found: bool
    detail: str
    source: str
    """The portal (Noridian Medicare Portal, myCGS), "Simulator", or "A person"."""
    checked_at: datetime
    codes: tuple[str, ...]
    years: int
    """How many years back the check looked."""
    reference: str = ""
    case_number: str = ""
    """The order the check was run for."""
    recorded_by: str = ""
    """The name of the person who recorded a result they got themselves (by phone or from
    a portal). Empty for a check the employee ran."""
    recorded_by_id: UUID | None = None
    found_hcpcs: str = ""
    """When a person found a same or similar item: its HCPCS code, date of service (ISO)
    and supplier."""
    found_on: str = ""
    found_supplier: str = ""
    note: str = ""
    """A person's note on the result."""

    @property
    def result_label(self) -> str:
        return "Similar item found" if self.similar_found else "Clear"

    @property
    def by_person(self) -> bool:
        return bool(self.recorded_by or self.recorded_by_id)


ManualSource = Literal["phone", "portal", "other"]
MANUAL_SOURCE_LABEL: dict[str, str] = {
    "phone": "Phone with the payer",
    "portal": "A portal",
    "other": "Other",
}
_HCPCS = re.compile(r"[A-Z][0-9]{4}")
MANUAL_YEARS_MAX = 10


@dataclass(frozen=True, slots=True)
class ManualSameSimilar:
    """A Same or Similar result a person got themselves, as they typed it (decision P31)."""

    source: str
    """phone, portal or other."""
    checked_at: datetime
    codes: tuple[str, ...]
    years: int
    similar_found: bool
    found_hcpcs: str = ""
    found_on: str = ""
    """The date of service of the item found, ISO."""
    found_supplier: str = ""
    reference: str = ""
    note: str = ""


def manual_result(
    typed: ManualSameSimilar, *, now: datetime, by: UUID, by_name: str, case_number: str
) -> SameSimilarResult:
    """The result a person recorded, checked and kept the same way as an automatic one."""
    if typed.source not in MANUAL_SOURCE_LABEL:
        raise ValidationError("say where the result came from: phone, a portal or other")
    if typed.checked_at.tzinfo is None:
        raise ValidationError("give the time the check was made with its time zone")
    if typed.checked_at > now + timedelta(minutes=5):
        raise ValidationError("the time checked cannot be in the future")
    codes = tuple(dict.fromkeys(code.strip().upper() for code in typed.codes if code.strip()))
    if not codes or len(codes) > 20 or not all(_HCPCS.fullmatch(code) for code in codes):
        raise ValidationError("give the HCPCS codes checked, like E0601")
    if not 1 <= typed.years <= MANUAL_YEARS_MAX:
        raise ValidationError(f"years looked back must be 1 to {MANUAL_YEARS_MAX}")
    reference = " ".join(typed.reference.split())
    note = typed.note.strip()
    if len(reference) > 120:
        raise ValidationError("keep the reference number under 120 characters")
    if len(note) > 1000:
        raise ValidationError("keep the note under 1000 characters")
    label = MANUAL_SOURCE_LABEL[typed.source]
    hcpcs = supplier = found_on = ""
    if typed.similar_found:
        hcpcs = typed.found_hcpcs.strip().upper()
        supplier = " ".join(typed.found_supplier.split())
        if not _HCPCS.fullmatch(hcpcs):
            raise ValidationError("give the HCPCS code of the item found, like E0601")
        try:
            served = date.fromisoformat(typed.found_on.strip())
        except ValueError:
            raise ValidationError("give the date of service of the item found") from None
        if served > now.date():
            raise ValidationError("the date of service cannot be in the future")
        if not supplier or len(supplier) > 120:
            raise ValidationError("give the supplier of the item found, under 120 characters")
        found_on = served.isoformat()
        detail = f"{label}: same or similar found: {hcpcs}, date of service {found_on}, {supplier}."
    else:
        detail = f"{label}: none found."
    return SameSimilarResult(
        similar_found=typed.similar_found,
        detail=detail,
        source=label,
        checked_at=typed.checked_at,
        codes=codes,
        years=typed.years,
        reference=reference,
        case_number=case_number,
        recorded_by=" ".join(by_name.split())[:120] or "A person",
        recorded_by_id=by,
        found_hcpcs=hcpcs,
        found_on=found_on,
        found_supplier=supplier,
        note=note,
    )


MAX_ON_FILE = 20
"""The newest checks kept on a patient's file."""


def same_similar_json(result: SameSimilarResult) -> dict[str, Any]:
    return {
        "found": result.similar_found,
        "detail": result.detail[:1000],
        "source": result.source[:80],
        "at": result.checked_at.isoformat(),
        "codes": list(result.codes),
        "years": result.years,
        "reference": result.reference[:120],
        "case": result.case_number,
        **(
            {
                "by": result.recorded_by[:120],
                "by_id": str(result.recorded_by_id) if result.recorded_by_id else None,
                "found_hcpcs": result.found_hcpcs,
                "found_on": result.found_on,
                "found_supplier": result.found_supplier[:120],
                "note": result.note[:1000],
            }
            if result.by_person
            else {}
        ),
    }


def same_similar_of(raw: object) -> SameSimilarResult | None:
    if not isinstance(raw, dict):
        return None
    item = cast(dict[str, Any], raw)
    try:
        at = datetime.fromisoformat(str(item.get("at")))
    except ValueError:
        return None
    return SameSimilarResult(
        similar_found=item.get("found") is True,
        detail=str(item.get("detail") or ""),
        source=str(item.get("source") or ""),
        checked_at=at,
        codes=tuple(str(code) for code in cast(list[Any], item.get("codes") or [])),
        years=int(item.get("years") or 0),
        reference=str(item.get("reference") or ""),
        case_number=str(item.get("case") or ""),
        recorded_by=str(item.get("by") or ""),
        recorded_by_id=_uuid_or_none(item.get("by_id")),
        found_hcpcs=str(item.get("found_hcpcs") or ""),
        found_on=str(item.get("found_on") or ""),
        found_supplier=str(item.get("found_supplier") or ""),
        note=str(item.get("note") or ""),
    )


def _uuid_or_none(raw: object) -> UUID | None:
    try:
        return UUID(str(raw)) if raw else None
    except ValueError:
        return None


def on_file(raw: object) -> tuple[SameSimilarResult, ...]:
    """The checks a patient's file holds, newest first."""
    if not isinstance(raw, list):
        return ()
    found = [r for row in cast(list[Any], raw) if (r := same_similar_of(row)) is not None]
    found.sort(key=lambda result: result.checked_at, reverse=True)
    return tuple(found)


def with_result(raw: object, result: SameSimilarResult) -> list[dict[str, Any]]:
    """The patient's file with one more check, the newest `MAX_ON_FILE` kept."""
    kept = [result, *on_file(raw)]
    return [same_similar_json(item) for item in kept[:MAX_ON_FILE]]
