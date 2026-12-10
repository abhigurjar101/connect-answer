"""A person's insurance policies.

New as records of their own in wave 1, step 6. Until then Intake kept a patient's policies
inside the patient record. A policy belongs to one contact (the person covered), names a
payer from the client's list by its id (or the payer's name as written, when it is not in
the list), and has a level: primary, secondary, tertiary or worker's comp. The member id,
group and plan numbers, the subscriber and the benefit figures are sealed where they are
stored; the member id also gets a fingerprint so a person can be found by it.

The rules, from the existing product: two policies of the same level for one person may
not overlap in dates (an empty end date is open-ended); a policy is in force from its start
date to its end date; ending or shortening a policy is allowed, and the change is given back
to the caller so a module whose orders use the policy can react. Self pay is not a policy:
a person who pays for themselves has none, and no insurance check is made for them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from connect.modules.coverage.domain.lists import (
    LEVEL_LIST,
    RELATIONSHIP_LIST,
    SELF,
    SELF_PAY,
)
from connect.modules.reference.domain.lists import ListDef, allows
from connect.platform.common.errors import ConflictError, ValidationError

PolicySource = Literal["person", "intake", "legacy"]
"""Who added the policy: a person (on coverage's routes or Intake's patient screen), the
Intake employee, or a loader of the existing product's records."""

LEVEL_ORDER: dict[str, int] = {"P": 0, "S": 1, "T": 2, "W": 3}
_FAR = "9999-12-31"
_NOT_ALNUM = re.compile(r"[^A-Z0-9]")


def identifier_key(text: str) -> str:
    """An identifier such as a member id, letters and digits only, upper case: how it is
    compared and fingerprinted."""
    return _NOT_ALNUM.sub("", text.upper())


@dataclass(frozen=True, slots=True)
class Subscriber:
    """The policy holder when it is not the person covered, typed in. Sealed."""

    first_name: str = ""
    last_name: str = ""
    dob: str = ""
    gender: str = ""
    title: str = ""
    middle_name: str = ""
    address: str = ""
    """The subscriber's address on one line, as the old insurance screen kept it."""
    phone: str = ""
    mobile: str = ""
    ssn: str = ""
    """9 digits, or empty."""

    @property
    def given(self) -> bool:
        return bool(self.first_name or self.last_name)


@dataclass(frozen=True, slots=True)
class Employer:
    """The insured's employer, as the old insurance screen kept it. Sealed."""

    name: str = ""
    mobile: str = ""
    phone: str = ""
    line1: str = ""
    line2: str = ""
    zip: str = ""
    city: str = ""
    state: str = ""


@dataclass(frozen=True, slots=True)
class Benefits:
    """The benefit figures a person keeps on the policy, as the payer last gave them.
    Sealed. The stored answers of each check are eligibility results."""

    eligibility_status: str = "NV"
    eligibility_method: str = ""
    covered_percent: float | None = None
    deductible_cents: int | None = None
    deductible_met_cents: int | None = None
    copay_cents: int | None = None
    out_of_pocket_cents: int | None = None
    out_of_pocket_met_cents: int | None = None
    plan_network: str = ""


@dataclass(frozen=True, slots=True)
class Policy:
    id: UUID
    tenant_id: UUID
    contact_id: UUID
    level: str
    """A code of the `insurance_type` list, never self pay."""
    created_at: datetime
    updated_at: datetime
    payer_id: str = ""
    payer_name: str = ""
    """The payer's name as written, kept when the payer is not in the client's list."""
    member_id: str = ""
    """Sealed, with a fingerprint for search."""
    group_number: str = ""
    plan_name: str = ""
    plan_type: str = ""
    plan_number: str = ""
    relationship: str = SELF
    """The person's relationship to the subscriber: a code of `subscriber_relationship`."""
    subscriber_contact_id: UUID | None = None
    """The subscriber as a contact of the client, when they are one."""
    subscriber: Subscriber = field(default_factory=Subscriber)
    employer: Employer = field(default_factory=Employer)
    starts: str = ""
    ends: str = ""
    """ISO dates. Empty: not known (start) or open-ended (end)."""
    benefits: Benefits = field(default_factory=Benefits)
    notes: str = ""
    active: bool = True
    """False once deactivated: kept, but no longer the person's policy."""
    source: PolicySource = "person"
    legacy_id: str | None = None
    """The policy's id in the existing product, for loading it later. Never shown in a
    browser."""
    created_by: UUID | None = None
    updated_by: UUID | None = None

    def in_force(self, day: date) -> bool:
        """Active, started and not ended on this day."""
        today = day.isoformat()
        return (
            self.active
            and not (self.starts and self.starts > today)
            and not (self.ends and self.ends < today)
        )


@dataclass(frozen=True, slots=True)
class PolicySaved:
    """What a save did. `shortened` is set when the policy now ends earlier than it did
    (or ends where it was open-ended): orders that use it after the new end may need
    another policy, and the module that owns them decides."""

    policy: Policy
    shortened: Shortened | None = None


@dataclass(frozen=True, slots=True)
class Shortened:
    policy_id: UUID
    contact_id: UUID
    ended_before: str
    """The old end date; empty for an open-ended policy."""
    ends: str


@dataclass(frozen=True, slots=True)
class ListSaved:
    """What saving a person's whole list did: the list as kept, and every policy that now
    ends earlier."""

    policies: tuple[Policy, ...]
    shortened: tuple[PolicySaved, ...] = ()


# ---- cleaning ---------------------------------------------------------------------------


def _text(value: str, limit: int) -> str:
    return " ".join(value.split())[:limit]


def _iso(value: str, what: str) -> str:
    text = value.strip()
    if not text:
        return ""
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ValidationError(f"{what} is not a date (YYYY-MM-DD)") from None


def _choice(lists: Sequence[ListDef], key: str, code: str, what: str) -> str:
    code = code.strip()
    if not allows(lists, key, code):
        raise ValidationError(f"choose {what} from the list")
    return code


def _cents(value: int | None, what: str) -> int | None:
    if value is not None and value < 0:
        raise ValidationError(f"{what} cannot be negative")
    return value


def _phone(value: str, what: str) -> str:
    digits = re.sub(r"\D", "", value)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if digits and len(digits) != 10:
        raise ValidationError(f"{what} needs a 10-digit number")
    return digits


def _ssn(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if digits and (len(digits) != 9 or digits.startswith(("000", "666", "9"))):
        raise ValidationError("the subscriber's SSN needs 9 digits, as 123-45-6789")
    return digits


def clean_policy(policy: Policy, lists: Sequence[ListDef]) -> Policy:
    """A policy as it is kept: a level that is a policy, a payer, a member id, the
    subscriber's name when the person is not the subscriber, dates in order and figures
    that make sense."""
    level = policy.level.strip().upper()
    if level == SELF_PAY:
        raise ValidationError(
            "self pay is not a policy: a person who pays for themselves has no policy"
        )
    level = _choice(lists, LEVEL_LIST, level, "the insurance order")
    if not level:
        raise ValidationError("choose the insurance order: primary, secondary or tertiary")
    relationship = _choice(
        lists, RELATIONSHIP_LIST, policy.relationship or SELF, "the relationship"
    )
    starts, ends = _iso(policy.starts, "the start date"), _iso(policy.ends, "the end date")
    if starts and ends and ends < starts:
        raise ValidationError("the insurance end date is before its start date")
    subscriber = Subscriber(
        first_name=_text(policy.subscriber.first_name, 45),
        last_name=_text(policy.subscriber.last_name, 45),
        dob=_iso(policy.subscriber.dob, "the subscriber's date of birth"),
        gender=policy.subscriber.gender.strip()[:10],
        title=_text(policy.subscriber.title, 10),
        middle_name=_text(policy.subscriber.middle_name, 45),
        address=_text(policy.subscriber.address, 250),
        phone=_phone(policy.subscriber.phone, "the subscriber's phone"),
        mobile=_phone(policy.subscriber.mobile, "the subscriber's mobile"),
        ssn=_ssn(policy.subscriber.ssn),
    )
    employer = policy.employer
    employer = Employer(
        name=_text(employer.name, 120),
        mobile=_phone(employer.mobile, "the employer's mobile"),
        phone=_phone(employer.phone, "the employer's phone"),
        line1=_text(employer.line1, 120),
        line2=_text(employer.line2, 120),
        zip=_text(employer.zip, 10),
        city=_text(employer.city, 45),
        state=_text(employer.state, 2).upper(),
    )
    benefits = policy.benefits
    percent = benefits.covered_percent
    if percent is not None and not 0 <= percent <= 100:
        raise ValidationError("the covered percent must be between 0 and 100")
    cleaned = replace(
        policy,
        level=level,
        payer_id=_text(policy.payer_id, 40),
        payer_name=_text(policy.payer_name, 200),
        member_id=_text(policy.member_id, 45),
        group_number=_text(policy.group_number, 45),
        plan_name=_text(policy.plan_name, 200),
        plan_type=_text(policy.plan_type, 45),
        plan_number=_text(policy.plan_number, 45),
        relationship=relationship,
        subscriber=Subscriber() if relationship == SELF else subscriber,
        employer=employer,
        subscriber_contact_id=None if relationship == SELF else policy.subscriber_contact_id,
        starts=starts,
        ends=ends,
        benefits=replace(
            benefits,
            covered_percent=None if percent is None else round(percent, 2),
            deductible_cents=_cents(benefits.deductible_cents, "the deductible"),
            deductible_met_cents=_cents(benefits.deductible_met_cents, "the deductible met"),
            copay_cents=_cents(benefits.copay_cents, "the co-payment"),
            out_of_pocket_cents=_cents(benefits.out_of_pocket_cents, "the out of pocket"),
            out_of_pocket_met_cents=_cents(
                benefits.out_of_pocket_met_cents, "the out of pocket met"
            ),
        ),
        notes=policy.notes.strip()[:2000],
    )
    if not (cleaned.payer_id or cleaned.payer_name):
        raise ValidationError("a policy needs its insurance provider")
    if not cleaned.member_id:
        raise ValidationError("a policy needs its member id")
    if (
        relationship != SELF
        and cleaned.subscriber_contact_id is None
        and not (subscriber.first_name and subscriber.last_name)
    ):
        raise ValidationError(
            "when the person is not the subscriber, give the subscriber's first and last name"
        )
    return cleaned


# ---- dates ------------------------------------------------------------------------------


def overlaps(one: Policy, other: Policy) -> bool:
    """Whether two date ranges share a day. An empty start is the earliest day, an empty
    end is open-ended."""
    a_start, a_end = one.starts or "0001-01-01", one.ends or _FAR
    b_start, b_end = other.starts or "0001-01-01", other.ends or _FAR
    return a_start <= b_end and b_start <= a_end


def check_overlap(policy: Policy, others: Iterable[Policy]) -> None:
    """Two active policies of the same level for one person may not share a day."""
    if not policy.active:
        return
    for other in others:
        if (
            other.id != policy.id
            and other.active
            and other.contact_id == policy.contact_id
            and other.level == policy.level
            and overlaps(policy, other)
        ):
            raise ConflictError(
                "this person already has a policy of the same order for these dates; "
                "end that one first"
            )


NEEDS: dict[str, frozenset[str]] = {"S": frozenset({"P"}), "T": frozenset({"P", "S"})}
"""The benefit order rules, from the existing product: a secondary policy needs a primary
one, a tertiary a primary or a secondary. Worker's comp stands alone."""


def check_benefit_order(policies: Iterable[Policy]) -> None:
    """Each active secondary or tertiary policy of a person has an active policy before it
    in benefit order that shares at least one of its days. Run on the person's whole list
    as it would be after a change."""
    active = [policy for policy in policies if policy.active]
    for policy in active:
        need = NEEDS.get(policy.level)
        if need is None:
            continue
        if any(
            other.id != policy.id and other.level in need and overlaps(policy, other)
            for other in active
        ):
            continue
        name = policy.payer_name or policy.payer_id
        if policy.level == "S":
            raise ValidationError(
                f"the secondary policy ({name}) needs a primary policy for its dates; add or "
                "keep the primary first"
            )
        raise ValidationError(
            f"the tertiary policy ({name}) needs a primary or secondary policy for its dates; "
            "add or keep one first"
        )


def shortened(before: Policy, after: Policy) -> Shortened | None:
    """The change when a policy now ends earlier than it did."""
    old, new = before.ends or _FAR, after.ends or _FAR
    if new >= old:
        return None
    return Shortened(after.id, after.contact_id, before.ends, after.ends)


def end_policy(policy: Policy, ends: str, *, at: datetime, by: UUID | None) -> Policy:
    """The policy ending on `ends`, which may not be before it starts."""
    day = _iso(ends, "the end date")
    if not day:
        raise ValidationError("give the day the policy ends")
    if policy.starts and day < policy.starts:
        raise ValidationError("the insurance end date is before its start date")
    return replace(policy, ends=day, updated_at=at, updated_by=by)


# ---- what is in force -------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CoverageOn:
    """A person's policies in force on a day, in benefit order."""

    policies: tuple[Policy, ...]

    @property
    def self_pay(self) -> bool:
        """No policy in force: the person pays for themselves."""
        return not self.policies

    @property
    def needs_insurance_checks(self) -> bool:
        """Eligibility and authorization checks are made only for a person with a policy."""
        return not self.self_pay

    @property
    def primary(self) -> Policy | None:
        return next((p for p in self.policies if p.level == "P"), None)


def by_benefit_order(policies: Iterable[Policy]) -> list[Policy]:
    """Primary, secondary, tertiary, worker's comp, then any other level; newest start
    first within a level."""
    ordered = sorted(policies, key=lambda p: p.starts, reverse=True)
    return sorted(ordered, key=lambda p: LEVEL_ORDER.get(p.level, 9))


def coverage_on(policies: Iterable[Policy], day: date) -> CoverageOn:
    return CoverageOn(tuple(by_benefit_order(p for p in policies if p.in_force(day))))


def same_policy(one: Policy, other: Policy) -> bool:
    """Whether two policies are the same one, compared as a whole list is saved: the same
    level, payer, member id and start date."""
    return (
        one.level == other.level
        and one.payer_id == other.payer_id
        and identifier_key(one.member_id) == identifier_key(other.member_id)
        and one.starts == other.starts
    )


def changed(one: Policy, other: Policy) -> bool:
    """Whether a saved policy differs from another in anything a person edits."""
    keep = ("id", "tenant_id", "contact_id", "created_at", "updated_at", "created_by")
    keep = (*keep, "updated_by", "source", "legacy_id", "active")
    return replace(one, **{k: getattr(other, k) for k in keep}) != other  # pyright: ignore[reportArgumentType]
