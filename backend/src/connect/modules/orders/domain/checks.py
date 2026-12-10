"""Order checks: a registry of named checks, the settings that choose which apply per order
type and per status with what severity, and how one run is judged.

The checks are fixed in code; a client chooses which apply to an order type when the order
moves to a status, and how much each one matters. An error blocks the move; a warning or
an information does not. A self-pay order skips the insurance and authorization checks. No
check runs on a completed order: what it was completed with stands.

The order forms check (2 December 2026) reads the forms printed from the order and their
signatures, which orders keeps itself, against the forms its type requires. The paperwork checks
(wave 2, step 3) read the order's paperwork, which orders keeps itself; the delivery and
appointment checks (wave 3, step 1) read the order's appointments, kept by `scheduling`.
A check no module can answer yet is registered as "not available yet", so a client sees
it, and cannot be switched on until its module exists.

A payer may have checks of its own (wave 2, step 2): a rule set of the kind `payer_checks`,
owned by orders and kept by the shared `rules` module, names per status which checks apply
and how much each matters for an order whose primary policy is with that payer (and, when
it names one, of that order type). It replaces the type's settings for that status; with
no such rule set the type's settings apply, else those for every type. A self-pay order
has no payer, so its type's settings apply.

Two safety changes the owner approved (master prompt v4, December 2026), each switched per
organization (`SafetySwitches`; an organization made after them has both on, one made before
keeps today's behavior until a person switches it on):

- **Locked mandatory checks.** A check that carries a mandatory (M) entry of the check
  catalog (`Check.mandatory`) always runs, as an error, on the move that completes an order
  (`MANDATORY_STATUSES`), whatever the settings say. It still passes when it does not apply
  (no item needs an authorization), and a self-pay order still skips an insurance check.
- **Payer checks add to the type's.** A payer's list for a status adds to the order type's
  list instead of replacing it; a check both name takes the payer's severity, and the value
  it replaced is kept to show (`Chosen.overrode`).

`choose` is the one place the lists are merged, used both to run the checks and to explain
them, so what a person is shown is what runs.

Wave 2 (master prompt v4, workstream 15) adds five checks beside the others, each off until
a client chooses it (or, for the recommended ones, until its approver applies the reviewed
starter pack, which adds them as warnings): the recall check (the units on the order
against FDA's recalls in the knowledge library), the home safety, setup and education
checks (the order's safety checklist), and "setup missing" (`healthcare_setup`: the
Healthcare Core setup the order needs). `healthcare_setup` is for medical organizations
only (`Check.medical_only`): it runs as a warning by default there, and an organization
outside healthcare never sees it.

Wave 3 (builder H1) adds the order entry to qualification checks (`domain/entry.py`,
`ENTRY_KEYS`), each off until a client chooses it; the DME-only ones are for medical
organizations only.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal, cast, get_args
from uuid import UUID

from connect.modules.orders.domain.delivery_checks import continued_use_gap
from connect.modules.orders.domain.entry import ENTRY_KEYS, EntryFacts, judge_entry
from connect.modules.orders.domain.orders import STATUSES, Order, OrderStatus, status_of
from connect.platform.common.errors import ValidationError

Severity = Literal["information", "warning", "error"]
SEVERITIES: tuple[Severity, ...] = get_args(Severity)

ResultState = Literal["passed", "failed", "skipped", "not_available"]

ANY_TYPE = ""
"""The order type of settings that apply to every type without settings of its own."""


@dataclass(frozen=True, slots=True)
class Check:
    key: str
    label: str
    available: bool = True
    insurance: bool = False
    """An insurance or authorization check: a self-pay order skips it."""
    takes_kinds: bool = False
    """The setting names document kinds the order must have."""
    mandatory: bool = False
    """It carries a mandatory (M) entry of the check catalog (kept by `rules`): locked when
    the organization's lock is on."""
    medical_only: bool = False
    """Shown and run only for an organization in healthcare."""


REGISTRY: tuple[Check, ...] = (
    Check("contact_present", "The contact is on the order and active"),
    Check(
        "contact_complete",
        "The contact's name, date of birth, a phone number and an address are filled in",
    ),
    Check("items_present", "The order has at least one item"),
    Check("prescriber_present", "The ordering doctor or prescriber is named"),
    Check("policy_present", "The contact has an insurance policy in force", insurance=True),
    Check(
        "authorization_present",
        "An approved authorization in force when an item needs one",
        insurance=True,
        mandatory=True,
    ),
    Check(
        "authorization_dates",
        "The setup day is inside an approved authorization's dates when an item needs one",
        insurance=True,
    ),
    Check("documents_present", "The document kinds the order needs are on it", takes_kinds=True),
    Check("diagnoses_present", "The medical part names at least one diagnosis"),
    Check("delivery_scheduled", "A delivery is scheduled"),
    Check(
        "order_forms_present",
        "The order forms the order needs are printed, and signed when they take a signature",
    ),
    Check("appointment_present", "An appointment is booked"),
    Check(
        "paperwork_valid",
        "The paperwork the order needs is received, signed and valid today",
    ),
    Check(
        "paperwork_expiring",
        "No paperwork the order needs expires within 30 days without a recertification",
    ),
    Check(
        "prescriber_pecos",
        "The ordering doctor is enrolled in Medicare (PECOS) to order equipment",
        insurance=True,
    ),
    Check(
        "diagnoses_allowed",
        "The order's diagnoses are on its order type's list of allowed codes",
    ),
    Check("recalls_clear", "No unit on the order is under an open FDA device recall"),
    Check("home_safety_checked", "The home was checked for safety with the equipment"),
    Check("setup_completed", "The equipment is set up and working"),
    Check("education_given", "The patient was taught to use the equipment"),
    Check(
        "healthcare_setup",
        "The organization's setup the order needs is in place (Healthcare Core)",
        medical_only=True,
    ),
    # ---- Wave 3 H1: order entry to qualification (`domain/entry.py`) ---------------------
    Check("duplicate_order", "No other order of the contact names the same items lately"),
    Check("order_type_known", "The order's type is one of your order types"),
    Check("branch_known", "The order's branch is one of your branches"),
    Check(
        "referring_present",
        "The referring provider is on the order with a valid NPI",
        medical_only=True,
    ),
    Check("pcp_present", "The primary care provider is on the order", medical_only=True),
    Check("service_area", "The patient's ZIP is in one of your service areas"),
    Check("equipment_history", "The patient's earlier equipment of the same kind is reviewed"),
    Check(
        "payer_plan_known",
        "The primary policy names one of your payers and one of its plans",
        insurance=True,
    ),
    Check(
        "documentation_dates",
        "Each dated paper is inside its window, measured from the right date",
        medical_only=True,
    ),
    Check("in_network", "A contract with the payer is in force (in network)", insurance=True),
    Check(
        "secondary_insurance",
        "Other coverage the payer names is on file",
        insurance=True,
    ),
    Check(
        "payers_ordered",
        "The payers' order is settled (coordination of benefits)",
        insurance=True,
    ),
    Check(
        "replacement_lifetime",
        "No item replaces equipment still inside its reasonable useful lifetime",
        medical_only=True,
    ),
    Check(
        "rental_purchase",
        "Each item's rental or purchase fits its payment category",
        medical_only=True,
    ),
    Check(
        "competitive_bidding",
        "A competitive bidding item in a bidding area is confirmed",
        insurance=True,
        medical_only=True,
    ),
    Check(
        "second_clinical_review",
        "Two clinical reviews by two people are recorded",
        medical_only=True,
    ),
    Check(
        "auth_documents_present",
        "The documents the authorization needs are on the order",
        insurance=True,
        takes_kinds=True,
    ),
    Check("disclosures_given", "The supplier disclosures are recorded as given"),
    Check("value_approved", "An order at or above the approval amount is approved"),
    Check("contract_linked", "The payer's contract is linked to the order", insurance=True),
    # Wave 3 (fulfilment and delivery): warnings, off until an organization chooses them.
    Check("stock_held", "Stock is held for every item on the order"),
    Check("equipment_matches", "The stock held or delivered is the product that was ordered"),
    Check("address_complete", "The delivery address is complete (street, city, state, ZIP)"),
    Check(
        "address_deliverable",
        "The postal service confirms the delivery address (needs a postal account)",
    ),
    Check("appointment_confirmed", "The appointment is confirmed with the patient"),
    Check(
        "delivery_proof_present",
        "The delivery has proof: the signed delivery ticket or the carrier's proof",
    ),
    Check(
        "continued_use_documented",
        "A rental's continued need and use are documented recently",
        takes_kinds=True,
    ),
)
BY_KEY: dict[str, Check] = {check.key: check for check in REGISTRY}
MEDICAL_ONLY: frozenset[str] = frozenset(c.key for c in REGISTRY if c.medical_only)
SETUP_CHECK = "healthcare_setup"
SETUP_SOURCE = "healthcare core"
"""Where `healthcare_setup` comes from when no setting names it: on by default, as a
warning, for a medical organization."""


@dataclass(frozen=True, slots=True)
class CheckSetting:
    key: str
    severity: Severity
    kinds: tuple[str, ...] = ()
    """For `documents_present`: the document kinds (codes of the `document_type` list)."""


@dataclass(frozen=True, slots=True)
class CheckSettings:
    """Which checks apply to an order type when its orders move to one status."""

    tenant_id: UUID
    order_type: str
    status: OrderStatus
    checks: tuple[CheckSetting, ...]
    updated_at: datetime
    updated_by: UUID | None = None


@dataclass(frozen=True, slots=True)
class ContactState:
    """What the contact checks read of the contact, asked of `contacts`."""

    active: bool
    complete: bool


@dataclass(frozen=True, slots=True)
class Facts:
    """What the checks read from other modules, gathered only for the checks that run. A
    value left None was not asked for."""

    contact: ContactState | None = None
    contact_asked: bool = False
    has_policy: bool | None = None
    has_authorization: bool | None = None
    setup_authorized: bool | None = None
    """An approved authorization of the order covers its setup day (the needed date, else
    the order date, else today)."""
    document_kinds: frozenset[str] | None = None
    paperwork_missing: tuple[str, ...] | None = None
    """The papers the order needs that are not valid today."""
    paperwork_expiring: tuple[str, ...] | None = None
    """The papers the order needs that expire within 30 days."""
    delivery_booked: bool | None = None
    """A delivery appointment is booked for the order (or, later, a shipment made)."""
    appointment_booked: bool | None = None
    diagnoses_allowed: DiagnosisFacts | None = None
    """For `diagnoses_allowed`: what the order type's list says of the order's codes."""
    forms_missing: tuple[str, ...] | None = None
    prescriber_enrolled: bool | None = None
    """CMS's Order and Referring data (PECOS) lists the ordering doctor's NPI for equipment.
    None: not asked, or the data could not be reached."""
    """The order forms the order needs that are not printed, or not signed."""
    recalls: tuple[str, ...] | None = None
    """For `recalls_clear`: the possible recalls of the order's units, in words (empty: none).
    None: not asked, or the recall list could not be read."""
    checklist: ChecklistFacts | None = None
    """For the home safety, setup and education checks: the order's safety checklist."""
    setup_missing: tuple[str, ...] | None = None
    """For `healthcare_setup`: the setup items the order needs that are missing."""
    entry: EntryFacts | None = None
    """For the order entry to qualification checks (wave 3, `ENTRY_KEYS`)."""
    stock_unheld: tuple[str, ...] | None = None
    """For `stock_held`: the item codes with no stock held. None: not asked or not connected."""
    equipment_mismatch: tuple[str, ...] | None = None
    """For `equipment_matches`: the item codes whose stock is another product."""
    address_gaps: tuple[str, ...] | None = None
    """For `address_complete`: what is wrong with the delivery address (empty: complete)."""
    postal_gaps: tuple[str, ...] | None = None
    """For `address_deliverable`: what the postal service says is wrong with the delivery
    address (empty: confirmed). None: not asked, or no postal account is set up."""
    appointment_confirmed: bool | None = None
    """For `appointment_confirmed`: an appointment of the order is confirmed or later."""
    delivery_proof: bool | None = None
    """For `delivery_proof_present`: the order's delivery has its proof attached."""
    continued_use_received: Mapping[str, date] | None = None
    """For `continued_use_documented`: the latest day a document of each kind arrived."""
    today: date | None = None


@dataclass(frozen=True, slots=True)
class ChecklistFacts:
    """What the order's safety checklist confirms. All False: nothing confirmed yet."""

    home_safety_checked: bool = False
    setup_completed: bool = False
    education_given: bool = False


@dataclass(frozen=True, slots=True)
class DiagnosisFacts:
    """For `diagnoses_allowed`: the order's diagnoses no code on its type's list covers."""

    off_list: tuple[str, ...] = ()
    has_list: bool = False
    """False when the type keeps no list, or its rule is "any": every code is allowed."""


@dataclass(frozen=True, slots=True)
class Result:
    key: str
    label: str
    severity: Severity
    state: ResultState
    detail: str = ""


@dataclass(frozen=True, slots=True)
class Outcome:
    results: tuple[Result, ...]
    frozen: bool = False
    """The order is completed: no check ran."""

    @property
    def errors(self) -> tuple[Result, ...]:
        return tuple(r for r in self.results if r.state == "failed" and r.severity == "error")

    @property
    def warnings(self) -> tuple[Result, ...]:
        return tuple(r for r in self.results if r.state == "failed" and r.severity == "warning")

    @property
    def blocked(self) -> bool:
        return bool(self.errors)


def severity_of(value: object) -> Severity:
    for severity in SEVERITIES:
        if severity == value:
            return severity
    raise ValidationError(f"{value} is not a severity: use information, warning or error")


def clean_settings(rows: Sequence[tuple[str, str, Sequence[str]]]) -> tuple[CheckSetting, ...]:
    """Each check once, a known and available one, with a severity. Only the document check
    names kinds, and it names at least one."""
    found: list[CheckSetting] = []
    seen: set[str] = set()
    for key, severity, kinds in rows:
        check = BY_KEY.get(key)
        if check is None:
            raise ValidationError(f"{key} is not an order check")
        if not check.available:
            raise ValidationError(f"the check {key} is not available yet")
        if key in seen:
            raise ValidationError(f"{key} is given twice")
        seen.add(key)
        codes = tuple(dict.fromkeys(code.strip().upper() for code in kinds if code.strip()))
        if check.takes_kinds and not codes:
            raise ValidationError("name the document kinds the order needs")
        if codes and not check.takes_kinds:
            raise ValidationError(f"{key} takes no document kinds")
        found.append(CheckSetting(key, severity_of(severity), codes))
    return tuple(found)


PAYER_CHECKS = "payer_checks"
"""The kind of rule set, owned by orders, that switches checks per payer."""
PAYER_SCOPE = ("payer_id", "order_type")
"""Its scope keys, the most telling first. A payer id is always named."""

PAYER_CHECKS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "required": ["statuses"],
    "properties": {
        "statuses": {
            "type": "object",
            "propertyNames": {"enum": list(STATUSES)},
            "additionalProperties": {
                "type": "array",
                "items": {
                    "type": "object",
                    "required": ["key", "severity"],
                    "properties": {
                        "key": {"enum": [c.key for c in REGISTRY if c.available]},
                        "severity": {"enum": list(SEVERITIES)},
                        "kinds": {"type": "array", "items": {"type": "string"}},
                    },
                },
            },
        }
    },
}


def _rows(value: object, status: str) -> list[tuple[str, str, Sequence[str]]]:
    if not isinstance(value, list):
        raise ValidationError(f"list the checks for {status}")
    rows: list[tuple[str, str, Sequence[str]]] = []
    for entry in cast(list[Any], value):
        if not isinstance(entry, dict):
            raise ValidationError("each check has a key and a severity")
        item = cast(dict[str, Any], entry)
        kinds = item.get("kinds") or []
        if not isinstance(kinds, list):
            raise ValidationError("the document kinds are a list")
        rows.append(
            (
                str(item.get("key") or ""),
                str(item.get("severity") or ""),
                [str(k) for k in cast(list[Any], kinds)],
            )
        )
    return rows


def clean_payer_checks(body: Mapping[str, Any]) -> dict[str, Any]:
    """The body of a `payer_checks` rule set, cleaned: per status, the checks that apply,
    each once, known and available, with a severity. An empty list switches every check off
    for that status."""
    statuses = body.get("statuses")
    if not isinstance(statuses, dict) or not statuses:
        raise ValidationError("name at least one status and its checks")
    cleaned: dict[str, Any] = {}
    for status, value in cast(dict[str, Any], statuses).items():
        known = status_of(status)
        cleaned[known] = [
            {"key": s.key, "severity": s.severity, "kinds": list(s.kinds)}
            for s in clean_settings(_rows(value, known))
        ]
    return {"statuses": cleaned}


def payer_settings(body: Mapping[str, Any], status: OrderStatus) -> tuple[CheckSetting, ...] | None:
    """The checks a payer's rule set names for this status, or None when it names none."""
    statuses = cast(dict[str, Any], body.get("statuses") or {})
    if status not in statuses:
        return None
    return clean_settings(_rows(statuses[status], status))


def settings_for(
    order: Order, status: OrderStatus, kept: Sequence[CheckSettings]
) -> tuple[CheckSetting, ...]:
    """The checks for the order's type and this status, else the ones for every type."""
    own = next((s for s in kept if s.order_type == order.order_type and s.status == status), None)
    if own is None and order.order_type != ANY_TYPE:
        own = next((s for s in kept if s.order_type == ANY_TYPE and s.status == status), None)
    return own.checks if own is not None else ()


TYPE_SOURCE = "order type"
EVERY_TYPE_SOURCE = "every order type"
PAYER_SOURCE = "payer"
EXTRA_SOURCE = "check studio"
LOCK_SOURCE = "mandatory lock"
NO_SOURCE = "none"


def settings_with_source(
    order: Order, status: OrderStatus, kept: Sequence[CheckSettings]
) -> tuple[tuple[CheckSetting, ...], str]:
    """As `settings_for`, with where the settings came from: the order's own type, every
    type, or none."""
    own = next((s for s in kept if s.order_type == order.order_type and s.status == status), None)
    if own is not None:
        return own.checks, TYPE_SOURCE if order.order_type != ANY_TYPE else EVERY_TYPE_SOURCE
    if order.order_type != ANY_TYPE:
        every = next((s for s in kept if s.order_type == ANY_TYPE and s.status == status), None)
        if every is not None:
            return every.checks, EVERY_TYPE_SOURCE
    return (), NO_SOURCE


@dataclass(frozen=True, slots=True)
class SafetySwitches:
    """The two approved safety changes, switched per organization. Both off is today's
    behavior; an organization made after the change has both on."""

    mandatory_lock: bool = False
    payer_adds: bool = False


TODAY = SafetySwitches()

MANDATORY_STATUSES: frozenset[OrderStatus] = frozenset({"done"})
"""The moves on which a locked mandatory check always runs: completing (fulfilling) the
order."""

RANK: dict[str, int] = {"information": 0, "warning": 1, "error": 2}


@dataclass(frozen=True, slots=True)
class Override:
    """A value a check had before another source replaced it."""

    source: str
    severity: str
    """information, warning, error, or off when the check was not chosen there."""


@dataclass(frozen=True, slots=True)
class Chosen:
    setting: CheckSetting
    source: str
    overrode: tuple[Override, ...] = ()
    locked: bool = False


@dataclass(frozen=True, slots=True)
class Choice:
    chosen: tuple[Chosen, ...]
    dropped: tuple[Chosen, ...] = ()
    """The type's checks a payer's list replaced (today's behavior, before payer checks add
    to the type's)."""

    @property
    def settings(self) -> tuple[CheckSetting, ...]:
        return tuple(c.setting for c in self.chosen)


def choose(
    type_settings: Sequence[CheckSetting],
    type_source: str,
    payer: Sequence[CheckSetting] | None,
    status: OrderStatus,
    switches: SafetySwitches = TODAY,
    extras: Sequence[CheckSetting] = (),
) -> Choice:
    """The checks for a move, and where each came from.

    Today's behavior (both switches off, no extras): a payer's list for the status replaces
    the type's, else the type's applies. With `payer_adds` the payer's list adds to the
    type's and wins where both name a check. `extras` (the Check Studio's choices for the
    order's item codes) add a check, or raise one's severity. With `mandatory_lock`, on a
    move in `MANDATORY_STATUSES`, every mandatory check runs as an error."""
    merged: dict[str, Chosen] = {}
    dropped: list[Chosen] = []
    base = [Chosen(s, type_source) for s in type_settings]
    if payer is None:
        merged = {c.setting.key: c for c in base}
    elif switches.payer_adds:
        merged = {c.setting.key: c for c in base}
        for setting in payer:
            before = merged.get(setting.key)
            overrode = (
                (*before.overrode, Override(before.source, before.setting.severity))
                if before is not None and before.setting != setting
                else ()
            )
            merged[setting.key] = Chosen(setting, PAYER_SOURCE, overrode)
    else:
        merged = {s.key: Chosen(s, PAYER_SOURCE) for s in payer}
        dropped = [c for c in base if c.setting.key not in merged]
        for c in base:
            if c.setting.key in merged and merged[c.setting.key].setting != c.setting:
                kept = merged[c.setting.key]
                merged[c.setting.key] = Chosen(
                    kept.setting, kept.source, (Override(c.source, c.setting.severity),)
                )
    for setting in extras:
        before = merged.get(setting.key)
        if before is None:
            merged[setting.key] = Chosen(setting, EXTRA_SOURCE, (Override(NO_SOURCE, "off"),))
        elif RANK[setting.severity] > RANK[before.setting.severity]:
            merged[setting.key] = Chosen(
                CheckSetting(setting.key, setting.severity, before.setting.kinds),
                EXTRA_SOURCE,
                (*before.overrode, Override(before.source, before.setting.severity)),
            )
    if switches.mandatory_lock and status in MANDATORY_STATUSES:
        for check in REGISTRY:
            if not check.mandatory or not check.available:
                continue
            before = merged.get(check.key)
            if before is None:
                merged[check.key] = Chosen(
                    CheckSetting(check.key, "error"),
                    LOCK_SOURCE,
                    (Override(NO_SOURCE, "off"),),
                    locked=True,
                )
            elif before.setting.severity != "error":
                merged[check.key] = Chosen(
                    CheckSetting(check.key, "error", before.setting.kinds),
                    LOCK_SOURCE,
                    (*before.overrode, Override(before.source, before.setting.severity)),
                    locked=True,
                )
            else:
                merged[check.key] = Chosen(
                    before.setting, before.source, before.overrode, locked=True
                )
    return Choice(tuple(merged.values()), tuple(dropped))


def wanted(order: Order, chosen: Sequence[CheckSetting]) -> frozenset[str]:
    """The checks that will read something: chosen, available, and not skipped."""
    if order.status == "done":
        return frozenset()
    return frozenset(
        s.key
        for s in chosen
        if BY_KEY[s.key].available and not (BY_KEY[s.key].insurance and order.self_pay)
    )


def _judge(check: Check, order: Order, setting: CheckSetting, facts: Facts) -> tuple[bool, str]:
    match check.key:
        case "contact_present":
            ok = facts.contact is not None and facts.contact.active
            return ok, "" if ok else "the contact is not found or not active"
        case "contact_complete":
            ok = facts.contact is not None and facts.contact.complete
            return ok, "" if ok else "the contact's details are not complete"
        case "items_present":
            return bool(order.items), "" if order.items else "no item on the order"
        case "prescriber_present":
            ok = bool(order.prescriber_name or order.prescriber_npi)
            return ok, "" if ok else "no one is named as ordering it"
        case "policy_present":
            ok = bool(facts.has_policy)
            return ok, "" if ok else "no insurance policy in force"
        case "authorization_dates":
            if not any(item.authorization_required for item in order.items):
                return True, "no item needs an authorization"
            ok = bool(facts.setup_authorized)
            return ok, "" if ok else "the setup day is outside every approved authorization"
        case "authorization_present":
            if not any(item.authorization_required for item in order.items):
                return True, "no item needs an authorization"
            ok = bool(facts.has_authorization)
            return ok, "" if ok else "no approved authorization in force"
        case "documents_present":
            have = facts.document_kinds or frozenset()
            missing = [kind for kind in setting.kinds if kind not in have]
            return not missing, f"missing: {', '.join(missing)}" if missing else ""
        case "paperwork_valid":
            if facts.paperwork_missing is None:
                return False, "not connected"
            missing = facts.paperwork_missing
            return not missing, f"missing: {', '.join(missing)}" if missing else ""
        case "paperwork_expiring":
            if facts.paperwork_expiring is None:
                return False, "not connected"
            soon = facts.paperwork_expiring
            return not soon, f"expiring: {', '.join(soon)}" if soon else ""
        case "delivery_scheduled":
            if facts.delivery_booked is None:
                return False, "not connected"
            ok = facts.delivery_booked
            return ok, "" if ok else "no delivery is booked"
        case "appointment_present":
            if facts.appointment_booked is None:
                return False, "not connected"
            ok = facts.appointment_booked
            return ok, "" if ok else "no appointment is booked"
        case "order_forms_present":
            if facts.forms_missing is None:
                return False, "not connected"
            gaps = facts.forms_missing
            return not gaps, "; ".join(gaps)
        case "diagnoses_present":
            ok = bool(order.medical.diagnoses)
            return ok, "" if ok else "no diagnosis on the order"
        case "prescriber_pecos":
            if not order.prescriber_npi:
                return False, "the ordering doctor's NPI is not on the order"
            if facts.prescriber_enrolled is None:
                return False, "not checked: CMS's Order and Referring data is not connected"
            ok = facts.prescriber_enrolled
            return ok, "" if ok else (
                f"NPI {order.prescriber_npi} is not in CMS's Order and Referring data for "
                "equipment: Medicare may refuse the claim"
            )
        case "diagnoses_allowed":
            if facts.diagnoses_allowed is None:
                return False, "not connected"
            off = facts.diagnoses_allowed.off_list
            if not facts.diagnoses_allowed.has_list:
                return True, "the order type allows every code"
            return not off, f"not on the type's list: {', '.join(off)}" if off else ""
        case "recalls_clear":
            if facts.recalls is None:
                return False, "not checked: the recall list is not connected"
            found = facts.recalls
            return not found, (
                "possible recall, a person confirms: " + "; ".join(found) if found else ""
            )
        case "home_safety_checked" | "setup_completed" | "education_given":
            if facts.checklist is None:
                return False, "not connected"
            ok = bool(getattr(facts.checklist, check.key))
            return ok, "" if ok else "not confirmed on the order's safety checklist"
        case "healthcare_setup":
            if facts.setup_missing is None:
                return False, "not connected"
            gaps = facts.setup_missing
            return not gaps, "setup missing: " + "; ".join(gaps) if gaps else ""
        case key if key in ENTRY_KEYS:
            # Wave 3 H1: order entry to qualification.
            return judge_entry(key, order, setting.kinds, facts.entry)
        case "stock_held":
            if facts.stock_unheld is None:
                return False, "not connected"
            held = facts.stock_unheld
            return not held, f"no stock held for: {', '.join(held)}" if held else ""
        case "equipment_matches":
            if facts.equipment_mismatch is None:
                return False, "not connected"
            wrong = facts.equipment_mismatch
            return not wrong, (
                f"the stock is another product than ordered for: {', '.join(wrong)}"
                if wrong
                else ""
            )
        case "address_complete":
            if facts.address_gaps is None:
                return False, "not connected"
            gaps = facts.address_gaps
            return not gaps, "; ".join(gaps)
        case "address_deliverable":
            if facts.postal_gaps is None:
                return False, "not connected"
            return not facts.postal_gaps, "; ".join(facts.postal_gaps)
        case "appointment_confirmed":
            if facts.appointment_confirmed is None:
                return False, "not connected"
            ok = facts.appointment_confirmed
            return ok, "" if ok else "no appointment is confirmed with the patient"
        case "delivery_proof_present":
            if facts.delivery_proof is None:
                return False, "not connected"
            ok = facts.delivery_proof
            return ok, "" if ok else "the delivery has no proof attached"
        case "continued_use_documented":
            if facts.continued_use_received is None or facts.today is None:
                return False, "not connected"
            gap = continued_use_gap(
                order.items, facts.continued_use_received, setting.kinds, facts.today
            )
            return not gap, gap
        case _:
            return False, "not available yet"


def evaluate(
    order: Order,
    chosen: Sequence[CheckSetting],
    facts: Facts,
    *,
    every_check: bool = False,
    hidden: frozenset[str] = frozenset(),
) -> Outcome:
    """Judge the chosen checks. With `every_check` every registered check is shown, at the
    severity chosen for it or as information, so a person sees all of them. A check in
    `hidden` (one for medical organizations only, outside healthcare) is neither run nor
    shown."""
    if order.status == "done":
        return Outcome((), frozen=True)
    by_key: Mapping[str, CheckSetting] = {s.key: s for s in chosen}
    keys = [c.key for c in REGISTRY] if every_check else [s.key for s in chosen]
    keys = [k for k in keys if k not in hidden]
    results: list[Result] = []
    for key in keys:
        check = BY_KEY[key]
        setting = by_key.get(key, CheckSetting(key, "information"))
        if not check.available:
            results.append(
                Result(key, check.label, setting.severity, "not_available", "not available yet")
            )
            continue
        if check.insurance and order.self_pay:
            results.append(Result(key, check.label, setting.severity, "skipped", "self pay"))
            continue
        ok, detail = _judge(check, order, setting, facts)
        results.append(
            Result(key, check.label, setting.severity, "passed" if ok else "failed", detail)
        )
    return Outcome(tuple(results))
