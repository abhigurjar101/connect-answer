"""The normalised eligibility answer: the payer's answer in short, typed terms that billing,
Intake and older screens read, whichever provider asked.

It is read from the payer's whole answer (`document`) and the business answers (`verdict`)
by `summary.summary_of`. Every value keeps where it came from (`Traced.where`). A value the
payer did not give stays unknown (None): nothing is made up, and a number is never
invented.

The answer holds patient data (names, birth date, member id): it is sealed where it is
stored and never logged.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal, cast

CoverageStatus = Literal["active", "inactive", "unknown"]
AmountKind = Literal["deductible", "out_of_pocket"]
DME_TYPES = frozenset({"12", "18"})
"""Durable medical equipment purchase (12) and rental (18)."""
MANUAL = "manual"
"""Where every value of a manual result came from."""

_NOT_LETTER = re.compile(r"[^a-z]")
_NOT_ALNUM = re.compile(r"[^A-Z0-9]")


@dataclass(frozen=True, slots=True)
class Traced[T]:
    value: T
    where: str


@dataclass(frozen=True, slots=True)
class Amount:
    kind: AmountKind
    level: str
    """`individual`, `family` or empty."""
    network: str
    """`in`, `out` or empty."""
    period: str = ""
    service_type: str = ""
    total_cents: Traced[int] | None = None
    remaining_cents: Traced[int] | None = None


@dataclass(frozen=True, slots=True)
class Person:
    member_id: Traced[str] | None = None
    first_name: Traced[str] | None = None
    last_name: Traced[str] | None = None
    birth_date: Traced[str] | None = None


@dataclass(frozen=True, slots=True)
class IdentityCheck:
    """One identity field: what we sent, what the payer returned, whether they match."""

    field: str
    sent: str
    returned: str
    matches: bool
    where: str = ""


@dataclass(frozen=True, slots=True)
class OtherPlan:
    payer: Traced[str] | None = None
    payer_id: Traced[str] | None = None
    member_id: Traced[str] | None = None
    kind: Traced[str] | None = None

    @property
    def label(self) -> str:
        return (self.payer.value if self.payer else "") or (
            self.payer_id.value if self.payer_id else "another plan"
        )


@dataclass(frozen=True, slots=True)
class NormalisedAnswer:
    coverage: CoverageStatus
    coverage_where: str = ""
    reference: str = ""
    coverage_start: Traced[str] | None = None
    coverage_end: Traced[str] | None = None
    plan_name: Traced[str] | None = None
    plan_type: Traced[str] | None = None
    group_number: Traced[str] | None = None
    member: Person = field(default_factory=Person)
    subscriber: Person = field(default_factory=Person)
    identity: tuple[IdentityCheck, ...] = ()
    amounts: tuple[Amount, ...] = ()
    coinsurance_percent: Traced[float] | None = None
    copay_cents: Traced[int] | None = None
    in_network: Traced[bool] | None = None
    benefit_types: tuple[str, ...] = ()
    """The service types asked that the plan has a benefit for."""
    dme_covered: Traced[bool] | None = None
    dme_benefit: str = ""
    """The service type and benefit name durable medical equipment is covered under."""
    authorization_required: Traced[bool] | None = None
    referral_required: Traced[bool] | None = None
    limits: tuple[Traced[str], ...] = ()
    other_insurance: tuple[OtherPlan, ...] = ()
    replacing_plan: OtherPlan | None = None
    """A Medicare Advantage or managed care plan that replaces the payer asked."""
    pcp_name: Traced[str] | None = None
    pcp_npi: Traced[str] | None = None
    notes: tuple[Traced[str], ...] = ()
    manual: bool = False
    """True when a person recorded it, not a payer's system."""

    @property
    def identity_matches(self) -> bool | None:
        """None when the payer returned nothing to compare."""
        if not self.identity:
            return None
        return all(check.matches for check in self.identity)

    @property
    def differences(self) -> tuple[IdentityCheck, ...]:
        return tuple(check for check in self.identity if not check.matches)

    def amount(
        self, kind: AmountKind, *, level: str = "individual", network: str = "in"
    ) -> Amount | None:
        """The amount of this kind, level and network; an entry with no level or network
        named stands for any."""
        for wanted in ((level, network), (level, ""), ("", network), ("", "")):
            for found in self.amounts:
                if found.kind == kind and (found.level, found.network) == wanted:
                    return found
        return None

    def remaining_cents(self, kind: AmountKind) -> int | None:
        found = self.amount(kind)
        return found.remaining_cents.value if found and found.remaining_cents else None


def _name_key(text: str) -> str:
    return _NOT_LETTER.sub("", text.casefold())


def _id_key(text: str) -> str:
    return _NOT_ALNUM.sub("", text.upper())


def identity_checks(sent: Mapping[str, str], member: Person) -> tuple[IdentityCheck, ...]:
    """Each identity field the payer returned, against what was sent."""
    found: list[IdentityCheck] = []
    pairs = (
        ("member_id", member.member_id, _id_key),
        ("first_name", member.first_name, _name_key),
        ("last_name", member.last_name, _name_key),
        ("birth_date", member.birth_date, str.strip),
    )
    for name, returned, key in pairs:
        if returned is None or not sent.get(name, "").strip():
            continue
        found.append(
            IdentityCheck(
                field=name,
                sent=sent[name].strip(),
                returned=returned.value,
                matches=key(sent[name]) == key(returned.value),
                where=returned.where,
            )
        )
    return tuple(found)


# ---- kept as JSON (sealed) ---------------------------------------------------------------


def _t(value: Traced[Any] | None) -> dict[str, Any] | None:
    return None if value is None else {"value": value.value, "where": value.where}


def _person_json(person: Person) -> dict[str, Any]:
    return {
        "member_id": _t(person.member_id),
        "first_name": _t(person.first_name),
        "last_name": _t(person.last_name),
        "birth_date": _t(person.birth_date),
    }


def _plan_json(plan: OtherPlan) -> dict[str, Any]:
    return {
        "payer": _t(plan.payer),
        "payer_id": _t(plan.payer_id),
        "member_id": _t(plan.member_id),
        "kind": _t(plan.kind),
    }


def answer_json(answer: NormalisedAnswer) -> dict[str, Any]:
    return {
        "coverage": answer.coverage,
        "coverage_where": answer.coverage_where,
        "reference": answer.reference,
        "coverage_start": _t(answer.coverage_start),
        "coverage_end": _t(answer.coverage_end),
        "plan_name": _t(answer.plan_name),
        "plan_type": _t(answer.plan_type),
        "group_number": _t(answer.group_number),
        "member": _person_json(answer.member),
        "subscriber": _person_json(answer.subscriber),
        "identity": [
            {
                "field": c.field,
                "sent": c.sent,
                "returned": c.returned,
                "matches": c.matches,
                "where": c.where,
            }
            for c in answer.identity
        ],
        "amounts": [
            {
                "kind": a.kind,
                "level": a.level,
                "network": a.network,
                "period": a.period,
                "service_type": a.service_type,
                "total_cents": _t(a.total_cents),
                "remaining_cents": _t(a.remaining_cents),
            }
            for a in answer.amounts
        ],
        "coinsurance_percent": _t(answer.coinsurance_percent),
        "copay_cents": _t(answer.copay_cents),
        "in_network": _t(answer.in_network),
        "benefit_types": list(answer.benefit_types),
        "dme_covered": _t(answer.dme_covered),
        "dme_benefit": answer.dme_benefit,
        "authorization_required": _t(answer.authorization_required),
        "referral_required": _t(answer.referral_required),
        "limits": [_t(x) for x in answer.limits],
        "other_insurance": [_plan_json(p) for p in answer.other_insurance],
        "replacing_plan": _plan_json(answer.replacing_plan) if answer.replacing_plan else None,
        "pcp_name": _t(answer.pcp_name),
        "pcp_npi": _t(answer.pcp_npi),
        "notes": [_t(x) for x in answer.notes],
        "manual": answer.manual,
    }


def _r(data: object) -> Traced[Any] | None:
    if not isinstance(data, Mapping):
        return None
    found = cast(Mapping[str, Any], data)
    return Traced(found.get("value"), str(found.get("where") or ""))


def _rs(data: object) -> Traced[str] | None:
    found = _r(data)
    return Traced(str(found.value), found.where) if found and found.value is not None else None


def _person_of(data: object) -> Person:
    found = cast(Mapping[str, Any], data) if isinstance(data, Mapping) else {}
    return Person(
        member_id=_rs(found.get("member_id")),
        first_name=_rs(found.get("first_name")),
        last_name=_rs(found.get("last_name")),
        birth_date=_rs(found.get("birth_date")),
    )


def _plan_of(data: object) -> OtherPlan:
    found = cast(Mapping[str, Any], data) if isinstance(data, Mapping) else {}
    return OtherPlan(
        payer=_rs(found.get("payer")),
        payer_id=_rs(found.get("payer_id")),
        member_id=_rs(found.get("member_id")),
        kind=_rs(found.get("kind")),
    )


def _rows(data: object) -> list[Mapping[str, Any]]:
    if not isinstance(data, list):
        return []
    return [cast(Mapping[str, Any], r) for r in cast(list[Any], data) if isinstance(r, Mapping)]


def answer_of(data: Mapping[str, Any]) -> NormalisedAnswer:
    coverage = str(data.get("coverage") or "unknown")
    status: CoverageStatus = (
        cast(CoverageStatus, coverage) if coverage in ("active", "inactive") else "unknown"
    )

    def number(key: str) -> Traced[Any] | None:
        found = _r(data.get(key))
        return found if found is not None and found.value is not None else None

    replacing = data.get("replacing_plan")
    return NormalisedAnswer(
        coverage=status,
        coverage_where=str(data.get("coverage_where") or ""),
        reference=str(data.get("reference") or ""),
        coverage_start=_rs(data.get("coverage_start")),
        coverage_end=_rs(data.get("coverage_end")),
        plan_name=_rs(data.get("plan_name")),
        plan_type=_rs(data.get("plan_type")),
        group_number=_rs(data.get("group_number")),
        member=_person_of(data.get("member")),
        subscriber=_person_of(data.get("subscriber")),
        identity=tuple(
            IdentityCheck(
                field=str(r.get("field") or ""),
                sent=str(r.get("sent") or ""),
                returned=str(r.get("returned") or ""),
                matches=bool(r.get("matches")),
                where=str(r.get("where") or ""),
            )
            for r in _rows(data.get("identity"))
        ),
        amounts=tuple(
            Amount(
                kind="out_of_pocket" if r.get("kind") == "out_of_pocket" else "deductible",
                level=str(r.get("level") or ""),
                network=str(r.get("network") or ""),
                period=str(r.get("period") or ""),
                service_type=str(r.get("service_type") or ""),
                total_cents=_r(r.get("total_cents")),
                remaining_cents=_r(r.get("remaining_cents")),
            )
            for r in _rows(data.get("amounts"))
        ),
        coinsurance_percent=number("coinsurance_percent"),
        copay_cents=number("copay_cents"),
        in_network=number("in_network"),
        benefit_types=tuple(str(x) for x in cast(list[Any], data.get("benefit_types") or [])),
        dme_covered=number("dme_covered"),
        dme_benefit=str(data.get("dme_benefit") or ""),
        authorization_required=number("authorization_required"),
        referral_required=number("referral_required"),
        limits=tuple(x for x in (_rs(r) for r in _rows(data.get("limits"))) if x),
        other_insurance=tuple(_plan_of(r) for r in _rows(data.get("other_insurance"))),
        replacing_plan=_plan_of(replacing) if isinstance(replacing, Mapping) else None,
        pcp_name=_rs(data.get("pcp_name")),
        pcp_npi=_rs(data.get("pcp_npi")),
        notes=tuple(x for x in (_rs(r) for r in _rows(data.get("notes"))) if x),
        manual=bool(data.get("manual")),
    )
