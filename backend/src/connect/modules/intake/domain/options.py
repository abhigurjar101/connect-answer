"""Intake's referral and document options (master prompt v4, wave 3, builder G): switches
beside the accuracy switches, each off for every organization until its owner or an
administrator switches it on after a preview.

- `copies_every_route`: a near copy is set aside for a person whatever way the fax came
  (a fax vendor, an upload, a referral portal), not only from the fax mailbox.
- `urgent_first`: a referral marked urgent or stat gets the priority "urgent".
- `receipt_confirmation`: a draft "we received your referral" fax to the sender, which a
  person sends (never sent by itself).
- `native_text`: a PDF's own text layer is used instead of reading the page pictures when
  it is reliable on every page.
- `image_cleanup`: page pictures are straightened before they are read.
- `no_rule_stop`: an order stops for a person when a product has no rule the organization
  approved for the order's payer (only the base Medicare rules, for a payer that is not
  Medicare).
- `registry_before_doctor`: when the NPI is missing from the prescription, the doctor's
  NPI is looked up in our directory and checked in the public registry before anything is
  asked of the doctor; a person confirms it instead of a fax going out.
- `retention`: faxes and finished orders older than the organization's periods have their
  files and read values deleted by the retention job, with an audit record.
- `same_similar_not_applicable`: payers for which the Same or Similar check does not apply,
  each with the reason. Empty: the check runs for every payer on a new setup, as today.

Pure: nothing here reaches outside.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, fields, replace
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from connect.platform.common.errors import ValidationError

RETENTION_MIN_DAYS = 30
RETENTION_MAX_DAYS = 36500
RETENTION_DEFAULT_DAYS = 2557
"""Seven years, the common records period. The organization sets its own."""
MAX_REASON = 300
MAX_PAYERS = 200
RECEIPT_WORDS = (
    "{practice} received your referral sent {received} ({pages} page{plural}). We will "
    "contact you if anything is missing. Reference {reference}."
)
"""The words of a receipt confirmation. It names no patient: only the practice, when it
arrived, how many pages and an opaque reference."""

SWITCHES: tuple[str, ...] = (
    "copies_every_route",
    "urgent_first",
    "receipt_confirmation",
    "native_text",
    "image_cleanup",
    "no_rule_stop",
    "registry_before_doctor",
    "retention",
)
SWITCH_LABEL: dict[str, str] = {
    "copies_every_route": "Set aside near copies from every route, not only the fax mailbox",
    "urgent_first": "Give referrals marked urgent or stat the priority Urgent",
    "receipt_confirmation": "Draft a receipt confirmation to the sender for a person to send",
    "native_text": "Use a PDF's own text when it is reliable on every page",
    "image_cleanup": "Straighten page pictures before reading them",
    "no_rule_stop": "Stop an order for a person when no approved rule covers its payer",
    "registry_before_doctor": "Look up a missing NPI in the registry before asking the doctor",
    "retention": "Delete files and read values after the retention period",
}


@dataclass(frozen=True, slots=True)
class IntakeOptions:
    copies_every_route: bool = False
    urgent_first: bool = False
    receipt_confirmation: bool = False
    native_text: bool = False
    image_cleanup: bool = False
    no_rule_stop: bool = False
    registry_before_doctor: bool = False
    retention: bool = False
    fax_days: int = RETENTION_DEFAULT_DAYS
    """Days a fax's file is kept after it arrived, once every order from it is finished."""
    case_days: int = RETENTION_DEFAULT_DAYS
    """Days a finished or closed order's read values are kept after it last changed."""
    same_similar_not_applicable: tuple[tuple[str, str], ...] = ()
    """(payer id, reason) for each payer the Same or Similar check does not apply to."""
    saved: bool = False
    updated_at: datetime | None = None
    updated_by: UUID | None = None

    def on(self, switch: str) -> bool:
        return bool(getattr(self, switch)) if switch in SWITCHES else False

    def same_similar_skip(self, payer_id: str) -> str:
        """Why the Same or Similar check does not apply to this payer; empty: it applies."""
        return next(
            (why for payer, why in self.same_similar_not_applicable if payer == payer_id), ""
        )


def clean_options(options: IntakeOptions) -> IntakeOptions:
    for days, what in ((options.fax_days, "faxes"), (options.case_days, "orders")):
        if not RETENTION_MIN_DAYS <= days <= RETENTION_MAX_DAYS:
            raise ValidationError(
                f"the retention period for {what} must be {RETENTION_MIN_DAYS} to "
                f"{RETENTION_MAX_DAYS} days"
            )
    seen: dict[str, str] = {}
    for payer, why in options.same_similar_not_applicable:
        payer_id = payer.strip()
        reason = " ".join(why.split())
        if not payer_id:
            raise ValidationError("name the payer the Same or Similar check does not apply to")
        if not reason:
            raise ValidationError("say why the Same or Similar check does not apply to the payer")
        seen[payer_id[:80]] = reason[:MAX_REASON]
    if len(seen) > MAX_PAYERS:
        raise ValidationError(f"at most {MAX_PAYERS} payers")
    return replace(options, same_similar_not_applicable=tuple(sorted(seen.items())))


def options_json(options: IntakeOptions) -> dict[str, Any]:
    found: dict[str, Any] = {switch: options.on(switch) for switch in SWITCHES}
    found["fax_days"] = options.fax_days
    found["case_days"] = options.case_days
    found["same_similar_not_applicable"] = [
        {"payer_id": payer, "reason": why} for payer, why in options.same_similar_not_applicable
    ]
    return found


def options_of(
    data: Mapping[str, Any], *, updated_at: datetime | None = None, updated_by: UUID | None = None
) -> IntakeOptions:
    """A saved row. A key it does not have keeps today's behavior (off)."""

    def days(key: str) -> int:
        value = data.get(key)
        if isinstance(value, int) and RETENTION_MIN_DAYS <= value <= RETENTION_MAX_DAYS:
            return value
        return RETENTION_DEFAULT_DAYS

    payers: list[tuple[str, str]] = []
    for item in data.get("same_similar_not_applicable") or ():
        if isinstance(item, Mapping):
            entry: Mapping[str, Any] = item  # pyright: ignore[reportUnknownVariableType]
            payer = str(entry.get("payer_id") or "").strip()
            if payer:
                payers.append((payer, str(entry.get("reason") or "")))
    found = IntakeOptions(
        fax_days=days("fax_days"),
        case_days=days("case_days"),
        same_similar_not_applicable=tuple(payers),
        saved=True,
        updated_at=updated_at,
        updated_by=updated_by,
    )
    return replace(found, **{switch: data.get(switch) is True for switch in SWITCHES})


def changed(before: IntakeOptions, after: IntakeOptions) -> tuple[str, ...]:
    """The names of the options that differ, for the audit record."""
    skip = {"saved", "updated_at", "updated_by"}
    return tuple(
        item.name
        for item in fields(IntakeOptions)
        if item.name not in skip and getattr(before, item.name) != getattr(after, item.name)
    )


# ---- the preview ----------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OpenFax:
    """What the preview needs of one fax or order now: no patient detail."""

    numbers: tuple[str, ...]
    """The order numbers from it (IN-...)."""
    urgent: bool = False
    priority_set: bool = False
    copy_route: bool = False
    """It came another way than the fax mailbox and would be checked for a copy."""
    sender_known: bool = False


@dataclass(frozen=True, slots=True)
class RetentionCount:
    faxes: int = 0
    orders: int = 0


@dataclass(frozen=True, slots=True)
class PreviewLine:
    key: str
    label: str
    count: int
    numbers: tuple[str, ...]
    words: str


def preview(
    current: IntakeOptions,
    proposed: IntakeOptions,
    open_faxes: Sequence[OpenFax],
    retention: RetentionCount,
) -> tuple[PreviewLine, ...]:
    """What saving `proposed` would change, switch by switch, for what is open now. Only
    switches that change are named."""
    lines: list[PreviewLine] = []

    def line(key: str, count: int, numbers: Iterable[str], words: str) -> None:
        kept = tuple(numbers)[:20]
        lines.append(PreviewLine(key, SWITCH_LABEL.get(key, key), count, kept, words))

    for switch in SWITCHES:
        if current.on(switch) == proposed.on(switch):
            continue
        turning_on = proposed.on(switch)
        if switch == "urgent_first":
            hit = [f for f in open_faxes if f.urgent and not f.priority_set]
            line(
                switch,
                len(hit),
                (n for f in hit for n in f.numbers),
                f"{len(hit)} open order{'s' if len(hit) != 1 else ''} marked urgent would "
                + ("get the priority Urgent from the next fax on." if turning_on else "keep it."),
            )
        elif switch == "copies_every_route":
            hit = [f for f in open_faxes if f.copy_route]
            line(
                switch,
                len(hit),
                (),
                (
                    "Faxes from a fax vendor, an upload or a portal will be set aside when they "
                    f"look like a copy ({len(hit)} such fax{'es' if len(hit) != 1 else ''} now)."
                )
                if turning_on
                else "Only faxes from the fax mailbox will be checked for a copy.",
            )
        elif switch == "receipt_confirmation":
            hit = [f for f in open_faxes if f.sender_known]
            line(
                switch,
                len(hit),
                (),
                "A draft receipt confirmation will wait for a person for each new referral "
                "from a sender in your directory. Nothing is sent by itself."
                if turning_on
                else "No more receipt drafts are made. Drafts already made stay.",
            )
        elif switch == "retention":
            count = retention.faxes + retention.orders
            line(
                switch,
                count,
                (),
                (
                    f"The next retention run would delete the files of {retention.faxes} "
                    f"fax{'es' if retention.faxes != 1 else ''} and the read values of "
                    f"{retention.orders} finished order{'s' if retention.orders != 1 else ''}. "
                    "This cannot be undone."
                )
                if turning_on
                else "Nothing more is deleted.",
            )
        else:
            line(
                switch,
                0,
                (),
                "Applies to new faxes and orders from now on."
                if turning_on
                else "Back to today's behavior from now on.",
            )
    if proposed.retention and (
        proposed.fax_days != current.fax_days or proposed.case_days != current.case_days
    ):
        line(
            "retention_days",
            retention.faxes + retention.orders,
            (),
            f"With these periods the next run would delete {retention.faxes} fax file"
            f"{'s' if retention.faxes != 1 else ''} and {retention.orders} order"
            f"{'s' if retention.orders != 1 else ''}' read values.",
        )
    if proposed.same_similar_not_applicable != current.same_similar_not_applicable:
        names = sorted(payer for payer, _why in proposed.same_similar_not_applicable)
        line(
            "same_similar_not_applicable",
            len(names),
            (),
            "Same or Similar will not be checked on new setups for: " + ", ".join(names) + "."
            if names
            else "Same or Similar will be checked for every payer on a new setup.",
        )
    return tuple(lines)


# ---- retention ------------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class RetentionItem:
    """A fax or an order old enough for the retention job."""

    kind: str
    """`fax` or `order`."""
    id: UUID
    since: datetime


def fax_due(received_at: datetime, every_case_finished: bool, now: datetime, days: int) -> bool:
    """A fax's file is deleted only once every order from it is finished or closed, and
    the fax is older than the period."""
    return every_case_finished and now - received_at >= timedelta(days=days)


def case_due(state: str, updated_at: datetime, now: datetime, days: int) -> bool:
    """A finished or closed order's read values go after the period since it last changed.
    An open order is never touched."""
    return state in ("done", "closed") and now - updated_at >= timedelta(days=days)


# ---- documents not needed -------------------------------------------------------------------

ALWAYS_NEEDED: frozenset[str] = frozenset(
    {"prescription", "written_order", "swo", "dwo", "rx", "cmn", "order"}
)
"""Document requirements a person can never mark "not needed": the written order itself."""
MIN_NOT_NEEDED_REASON = 10


def not_needed_problem(kind: str, key: str, outcome: str, reason: str, finished: bool) -> str:
    """Why a document requirement cannot be marked "not needed" now; empty when it can.
    Only a document the order still lacks, never the written order itself, never on a
    finished order, and always with a reason a person can read later."""
    if finished:
        return "this order is finished or closed"
    if kind != "document":
        return "only a document can be marked not needed"
    if key.strip().lower() in ALWAYS_NEEDED:
        return "the written order is always needed"
    if outcome == "pass":
        return "this document is already on the order"
    if len(" ".join(reason.split())) < MIN_NOT_NEEDED_REASON:
        return f"say why the document is not needed (at least {MIN_NOT_NEEDED_REASON} letters)"
    return ""


NOT_NEEDED_PREFIX = "Not needed: "


# ---- no approved rule for the payer ---------------------------------------------------------


@dataclass(frozen=True, slots=True)
class AppliedRule:
    """One rule set applied to one product, as the stop needs it."""

    hcpcs: str
    source: str
    """`medicare` (the base rules) or `client`."""
    payer_id: str
    """The payer the rule set is scoped to; empty: every payer."""


def without_payer_rule(
    codes: Sequence[str], applied: Sequence[AppliedRule], payer_id: str, medicare: bool
) -> tuple[str, ...]:
    """The products of an order with no rule the organization approved for its payer: for
    a payer that is not Medicare, a product whose only rules are the base Medicare rules.
    A product with no rule at all is left out (Intake already stops for it)."""
    if medicare:
        return ()
    found: list[str] = []
    for code in dict.fromkeys(codes):
        mine = [rule for rule in applied if rule.hcpcs == code]
        if not mine:
            continue
        if all(rule.source == "medicare" and rule.payer_id != payer_id for rule in mine):
            found.append(code)
    return tuple(found)


# ---- per payer: Same or Similar and prior authorization ---------------------------------------


@dataclass(frozen=True, slots=True)
class PayerApplicability:
    """Whether Same or Similar and prior authorization apply to one payer, and why."""

    payer_id: str
    name: str
    medicare: bool
    same_similar: bool
    same_similar_why: str
    authorization: str
    """`needed` (some products), `not_flagged` (the schedule flags none), `no_lines` (the
    fee schedule prices nothing for it: a person confirms each order)."""
    authorization_codes: tuple[str, ...] = ()
    authorization_why: str = ""


@dataclass(frozen=True, slots=True)
class PayerFacts:
    payer_id: str
    name: str
    medicare: bool
    active: bool = True


@dataclass(frozen=True, slots=True)
class FeeFlag:
    payer_id: str
    hcpcs: str
    authorization_required: bool


def applicability(
    payers: Sequence[PayerFacts], fees: Sequence[FeeFlag], options: IntakeOptions
) -> tuple[PayerApplicability, ...]:
    """For every active payer: Same or Similar applies on every new setup unless the
    organization recorded that it does not for this payer; prior authorization comes from
    the payer's own fee schedule lines (or the default schedule's)."""
    found: list[PayerApplicability] = []
    default = [fee for fee in fees if not fee.payer_id]
    for payer in payers:
        if not payer.active:
            continue
        skip = options.same_similar_skip(payer.payer_id)
        own = {fee.hcpcs: fee for fee in default} | {
            fee.hcpcs: fee for fee in fees if fee.payer_id == payer.payer_id
        }
        needed = tuple(sorted(code for code, fee in own.items() if fee.authorization_required))
        if not own:
            auth, why = "no_lines", "No fee schedule line prices an item for this payer: a person"
            why += " confirms prior authorization on each order."
        elif needed:
            auth, why = "needed", f"The fee schedule flags {len(needed)} item code(s)."
        else:
            auth, why = "not_flagged", "The fee schedule flags no item code for this payer."
        found.append(
            PayerApplicability(
                payer_id=payer.payer_id,
                name=payer.name,
                medicare=payer.medicare,
                same_similar=not skip,
                same_similar_why=skip
                or (
                    "Checked on every new setup."
                    + ("" if payer.medicare else " Not only for Medicare: for this payer too.")
                ),
                authorization=auth,
                authorization_codes=needed,
                authorization_why=why,
            )
        )
    return tuple(found)


@dataclass(frozen=True, slots=True)
class OptionsView:
    options: IntakeOptions
    origin: str
    """`today` (nothing saved: every option off) or `saved`."""
    labels: Mapping[str, str] = field(default_factory=lambda: dict(SWITCH_LABEL))
