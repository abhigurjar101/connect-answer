"""The short answer (`answer.NormalisedAnswer`) read from the payer's whole answer and the
business answers: what billing's share estimate, Intake's case and the kept eligibility
result read. Nothing here decides anything the business answers did not."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from connect.modules.coverage.domain.answer import (
    Amount,
    CoverageStatus,
    NormalisedAnswer,
    OtherPlan,
    Person,
    Traced,
    identity_checks,
)
from connect.modules.coverage.domain.document import PRIMARY_CARE, CoverageDocument
from connect.modules.coverage.domain.verdict import Verdict


def _t(value: str, where: str) -> Traced[str] | None:
    return Traced(value, where) if value else None


def summary_of(
    document: CoverageDocument,
    verdict: Verdict,
    sent: Mapping[str, str],
    service_types: Sequence[str],
) -> NormalisedAnswer:
    picked = document.plan(tuple(service_types))
    plan = picked[1] if picked else None
    covered = verdict.answer("covered")
    coverage: CoverageStatus = "unknown"
    if covered is not None and covered.certainty == "yes":
        coverage = "active"
    elif covered is not None and covered.certainty == "no":
        coverage = "inactive"
    patient = document.patient
    subscriber = document.subscriber
    pw = patient.where or "patient"
    sw = subscriber.where or "subscriber"
    member_id = patient.member_id or subscriber.member_id
    member = Person(
        member_id=_t(member_id, f"{pw}.memberId" if patient.member_id else f"{sw}.memberId"),
        first_name=_t(patient.first_name, f"{pw}.firstName"),
        last_name=_t(patient.last_name, f"{pw}.lastName"),
        birth_date=_t(patient.birth_date, f"{pw}.birthDate"),
    )
    sub = Person(
        member_id=_t(subscriber.member_id, f"{sw}.memberId"),
        first_name=_t(subscriber.first_name, f"{sw}.firstName"),
        last_name=_t(subscriber.last_name, f"{sw}.lastName"),
        birth_date=_t(subscriber.birth_date, f"{sw}.birthDate"),
    )
    start = end = None
    if plan is not None:
        for what, first, last, _name in plan.dates.ranges():
            start = start or _t(first, f"{plan.where}.{what}Start")
            end = end or _t(last if not last.startswith("9999") else "", f"{plan.where}.{what}End")
    amounts = tuple(
        Amount(
            kind=m.kind,
            level=m.level,
            network="" if m.network == "any" else m.network,
            total_cents=Traced(m.total_cents, m.sources[0] if m.sources else "")
            if m.total_cents is not None
            else None,
            remaining_cents=Traced(m.remaining_cents, m.sources[-1] if m.sources else "")
            if m.remaining_cents is not None
            else None,
        )
        for m in verdict.money
    )
    coinsurance: Traced[float] | None = None
    copay: Traced[int] | None = None
    for line in verdict.lines:
        for terms in line.terms:
            where = terms.sources[0] if terms.sources else ""
            if coinsurance is None and terms.coinsurance_percent is not None:
                coinsurance = Traced(float(terms.coinsurance_percent), where)
            if copay is None and terms.copay_cents is not None:
                copay = Traced(terms.copay_cents, terms.sources[-1] if terms.sources else "")
    network = verdict.answer("in_network")
    in_network = (
        Traced(network.certainty == "yes", network.sources[0] if network.sources else "")
        if network is not None and network.certainty in ("yes", "no")
        else None
    )
    items = verdict.answer("items")
    dme = (
        Traced(items.certainty == "yes", items.sources[0] if items.sources else "")
        if items is not None and items.certainty in ("yes", "no") and verdict.lines
        else None
    )
    before = verdict.answer("before_delivery")
    authorization = (
        Traced(before.certainty == "yes", before.sources[0] if before.sources else "")
        if before is not None and before.certainty in ("yes", "no")
        else None
    )
    referral = next(
        (
            Traced(True, line.authorization_sources[0] if line.authorization_sources else "")
            for line in verdict.lines
            if line.referral == "yes"
        ),
        None,
    )
    others: list[OtherPlan] = []
    replacing: OtherPlan | None = None
    for step in verdict.payer_order:
        plan_of = OtherPlan(
            payer=_t(step.payer, step.where or "payer"),
            payer_id=_t(step.payer_id, step.where or "payer"),
            kind=_t(step.kind, step.where or "payer"),
        )
        if step.kind == "replacing":
            replacing = plan_of
        elif step.kind in ("other", "medicare", "primary"):
            others.append(plan_of)
    pcp_name = pcp_npi = None
    if plan is not None:
        contacts = [*plan.contacts, *(c for b in plan.benefits for c in b.contacts)]
        found = next((c for c in contacts if c.type_code == PRIMARY_CARE and c.name), None)
        if found is not None:
            pcp_name = _t(found.name, found.where)
    benefit_types = tuple(
        code for code in service_types if plan is not None and plan.benefits_for(code)
    )
    first_line = verdict.lines[0] if verdict.lines else None
    return NormalisedAnswer(
        coverage=coverage,
        coverage_where=covered.sources[0] if covered and covered.sources else "",
        reference=document.reference,
        coverage_start=start,
        coverage_end=end,
        plan_name=_t(plan.plan_name, f"{plan.where}.planName") if plan else None,
        plan_type=_t(plan.insurance_type, f"{plan.where}.insuranceType") if plan else None,
        group_number=_t(plan.group_number, f"{plan.where}.groupNumber") if plan else None,
        member=member,
        subscriber=sub,
        identity=identity_checks(sent, member),
        amounts=amounts,
        coinsurance_percent=coinsurance,
        copay_cents=copay,
        in_network=in_network,
        benefit_types=benefit_types,
        dme_covered=dme,
        dme_benefit=" ".join(first_line.service_types) if first_line else "",
        authorization_required=authorization,
        referral_required=referral,
        limits=tuple(Traced(x, "") for line in verdict.lines for x in line.limits),
        other_insurance=tuple(others),
        replacing_plan=replacing,
        pcp_name=pcp_name,
        pcp_npi=pcp_npi,
        notes=tuple(Traced(r.text, r.where) for r in verdict.readings),
    )
