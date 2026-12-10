"""The business answers kept as JSON, sealed with the check, and read back tolerantly."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any, Literal, cast

from connect.modules.coverage.domain.notes import NOTE_FLAGS, NoteFlag, NoteReading
from connect.modules.coverage.domain.verdict import (
    QUESTION_CODES,
    Answer,
    Candidate,
    Certainty,
    ConfidenceReason,
    LineEstimate,
    LineVerdict,
    Mode,
    Money,
    PayerKind,
    PayerStep,
    QuestionCode,
    Suggestion,
    SuggestionState,
    Terms,
    Vendor,
    Verdict,
)


def _rows(value: object) -> list[Mapping[str, Any]]:
    if not isinstance(value, list):
        return []
    return [cast(Mapping[str, Any], r) for r in cast(list[Any], value) if isinstance(r, Mapping)]


def _strs(value: object) -> tuple[str, ...]:
    return tuple(str(x) for x in cast(list[Any], value)) if isinstance(value, list) else ()


def _s(data: Mapping[str, Any], key: str) -> str:
    value = data.get(key)
    return "" if value is None else str(value)


def _i(data: Mapping[str, Any], key: str) -> int | None:
    value = data.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _certainty(value: object) -> Certainty:
    return "yes" if value == "yes" else "no" if value == "no" else "unknown"


def _network(value: object) -> Literal["in", "out", "any"]:
    return "in" if value == "in" else "out" if value == "out" else "any"


def _mode(value: object) -> Mode:
    return "purchase" if value == "purchase" else "rental" if value == "rental" else ""


def _code(value: object) -> QuestionCode | None:
    return next((c for c in QUESTION_CODES if c == value), None)


def _flag(value: object) -> NoteFlag | None:
    return next((f for f in NOTE_FLAGS if f == value), None)


def _kind(value: object) -> PayerKind:
    for kind in ("asked", "responding", "medicare", "primary", "replacing", "other"):
        if kind == value:
            return kind
    return "asked"


def _state(value: object) -> SuggestionState:
    return "accepted" if value == "accepted" else "dismissed" if value == "dismissed" else "open"


def _decimal(value: object) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _answer_json(a: Answer) -> dict[str, Any]:
    return {
        "code": a.code,
        "certainty": a.certainty,
        "value": a.value,
        "reasons": list(a.reasons),
        "sources": list(a.sources),
        "check": a.check,
        "phone": a.phone,
    }


def _terms_json(t: Terms) -> dict[str, Any]:
    return {
        "network": t.network,
        "coinsurance_percent": str(t.coinsurance_percent)
        if t.coinsurance_percent is not None
        else None,
        "copay_cents": t.copay_cents,
        "deductible_applies": t.deductible_applies,
        "sources": list(t.sources),
        "unknown": t.unknown,
    }


def _estimate_json(e: LineEstimate) -> dict[str, Any]:
    return {
        "network": e.network,
        "allowed_cents": e.allowed_cents,
        "deductible_cents": e.deductible_cents,
        "coinsurance_cents": e.coinsurance_cents,
        "copay_cents": e.copay_cents,
        "patient_cents": e.patient_cents,
        "payer_cents": e.payer_cents,
        "unknown": e.unknown,
    }


def _line_json(line: LineVerdict) -> dict[str, Any]:
    return {
        "key": line.key,
        "code": line.code,
        "category": line.category,
        "mode": line.mode,
        "quantity": line.quantity,
        "service_types": list(line.service_types),
        "covered": line.covered,
        "covered_words": line.covered_words,
        "covered_sources": list(line.covered_sources),
        "authorization": line.authorization,
        "authorization_words": line.authorization_words,
        "authorization_sources": list(line.authorization_sources),
        "vendor": {"name": line.vendor.name, "phone": line.vendor.phone, "where": line.vendor.where}
        if line.vendor
        else None,
        "referral": line.referral,
        "limits": list(line.limits),
        "waiting": list(line.waiting),
        "places": list(line.places),
        "choice": line.choice,
        "choice_words": line.choice_words,
        "candidates": [
            {
                "where": c.where,
                "group": c.group,
                "network": c.network,
                "amount": c.amount,
                "notes": list(c.notes),
            }
            for c in line.candidates
        ],
        "terms": [_terms_json(t) for t in line.terms],
        "estimates": [_estimate_json(e) for e in line.estimates],
        "allowed_cents": line.allowed_cents,
    }


def verdict_json(v: Verdict) -> dict[str, Any]:
    return {
        "version": v.version,
        "questions": [_answer_json(a) for a in v.questions],
        "lines": [_line_json(line) for line in v.lines],
        "payer_order": [
            {
                "position": p.position,
                "payer": p.payer,
                "payer_id": p.payer_id,
                "why": p.why,
                "where": p.where,
                "kind": p.kind,
            }
            for p in v.payer_order
        ],
        "other_coverage": v.other_coverage,
        "suggestions": [
            {
                "index": s.index,
                "field": s.field,
                "record": s.record,
                "current": s.current,
                "proposed": s.proposed,
                "why": s.why,
                "where": s.where,
                "state": s.state,
                "decided_by": s.decided_by,
                "decided_at": s.decided_at,
            }
            for s in v.suggestions
        ],
        "readings": [
            {
                "text": r.text,
                "where": r.where,
                "flags": list(r.flags),
                "details": [[f, d] for f, d in r.details],
            }
            for r in v.readings
        ],
        "money": [
            {
                "kind": m.kind,
                "level": m.level,
                "network": m.network,
                "total_cents": m.total_cents,
                "remaining_cents": m.remaining_cents,
                "met_cents": m.met_cents,
                "sources": list(m.sources),
            }
            for m in v.money
        ],
        "estimate_rule_version": v.estimate_rule_version,
        "estimate_range": v.estimate_range,
        "patient_low_cents": v.patient_low_cents,
        "patient_high_cents": v.patient_high_cents,
        "score": v.score,
        "reasons": [
            {"code": r.code, "passed": r.passed, "weight": r.weight, "words": r.words}
            for r in v.reasons
        ],
        "what_to_check": list(v.what_to_check),
        "required": list(v.required),
        "phone": v.phone,
        "manual": v.manual,
    }


def _answer_of(row: Mapping[str, Any]) -> Answer | None:
    code = _code(row.get("code"))
    if code is None:
        return None
    return Answer(
        code=code,
        certainty=_certainty(row.get("certainty")),
        value=_s(row, "value"),
        reasons=_strs(row.get("reasons")),
        sources=_strs(row.get("sources")),
        check=_s(row, "check"),
        phone=_s(row, "phone"),
    )


def _line_of(row: Mapping[str, Any]) -> LineVerdict:
    vendor = row.get("vendor")
    v = cast(Mapping[str, Any], vendor) if isinstance(vendor, Mapping) else None
    return LineVerdict(
        key=_s(row, "key"),
        code=_s(row, "code"),
        category=_s(row, "category"),
        mode=_mode(row.get("mode")),
        quantity=_i(row, "quantity") or 1,
        service_types=_strs(row.get("service_types")),
        covered=_certainty(row.get("covered")),
        covered_words=_s(row, "covered_words"),
        covered_sources=_strs(row.get("covered_sources")),
        authorization=_certainty(row.get("authorization")),
        authorization_words=_s(row, "authorization_words"),
        authorization_sources=_strs(row.get("authorization_sources")),
        vendor=Vendor(_s(v, "name"), _s(v, "phone"), _s(v, "where")) if v else None,
        referral=_certainty(row.get("referral")),
        limits=_strs(row.get("limits")),
        waiting=_strs(row.get("waiting")),
        places=_strs(row.get("places")),
        choice=_certainty(row.get("choice")),
        choice_words=_s(row, "choice_words"),
        candidates=tuple(
            Candidate(
                _s(c, "where"),
                _s(c, "group"),
                _s(c, "network"),
                _s(c, "amount"),
                _strs(c.get("notes")),
            )
            for c in _rows(row.get("candidates"))
        ),
        terms=tuple(
            Terms(
                network=_network(t.get("network")),
                coinsurance_percent=_decimal(t.get("coinsurance_percent")),
                copay_cents=_i(t, "copay_cents"),
                deductible_applies=bool(t.get("deductible_applies", True)),
                sources=_strs(t.get("sources")),
                unknown=_s(t, "unknown"),
            )
            for t in _rows(row.get("terms"))
        ),
        estimates=tuple(
            LineEstimate(
                network=_network(e.get("network")),
                allowed_cents=_i(e, "allowed_cents"),
                deductible_cents=_i(e, "deductible_cents"),
                coinsurance_cents=_i(e, "coinsurance_cents"),
                copay_cents=_i(e, "copay_cents"),
                patient_cents=_i(e, "patient_cents"),
                payer_cents=_i(e, "payer_cents"),
                unknown=_s(e, "unknown"),
            )
            for e in _rows(row.get("estimates"))
        ),
        allowed_cents=_i(row, "allowed_cents"),
    )


def verdict_of(data: Mapping[str, Any] | None) -> Verdict | None:
    if not data:
        return None
    other = data.get("other_coverage")
    readings: list[NoteReading] = []
    for r in _rows(data.get("readings")):
        flags: list[NoteFlag] = []
        for text in _strs(r.get("flags")):
            flag = _flag(text)
            if flag is not None:
                flags.append(flag)
        details: list[tuple[NoteFlag, str]] = []
        for pair in cast(list[Any], r.get("details") or []):
            if isinstance(pair, list) and len(cast(list[Any], pair)) == 2:
                flag = _flag(cast(list[Any], pair)[0])
                if flag is not None:
                    details.append((flag, str(cast(list[Any], pair)[1])))
        readings.append(NoteReading(_s(r, "text"), _s(r, "where"), tuple(flags), tuple(details)))
    required: list[QuestionCode] = []
    for text in _strs(data.get("required")):
        code = _code(text)
        if code is not None:
            required.append(code)
    return Verdict(
        version=_i(data, "version") or 1,
        questions=tuple(a for a in (_answer_of(r) for r in _rows(data.get("questions"))) if a),
        lines=tuple(_line_of(r) for r in _rows(data.get("lines"))),
        payer_order=tuple(
            PayerStep(
                position=_i(p, "position") or 0,
                payer=_s(p, "payer"),
                payer_id=_s(p, "payer_id"),
                why=_s(p, "why"),
                where=_s(p, "where"),
                kind=_kind(p.get("kind")),
            )
            for p in _rows(data.get("payer_order"))
        ),
        other_coverage=other if isinstance(other, bool) else None,
        suggestions=tuple(
            Suggestion(
                index=_i(s, "index") or 0,
                field=_s(s, "field"),
                record="policy" if s.get("record") == "policy" else "contact",
                current=_s(s, "current"),
                proposed=_s(s, "proposed"),
                why=_s(s, "why"),
                where=_s(s, "where"),
                state=_state(s.get("state")),
                decided_by=_s(s, "decided_by"),
                decided_at=_s(s, "decided_at"),
            )
            for s in _rows(data.get("suggestions"))
        ),
        readings=tuple(readings),
        money=tuple(
            Money(
                kind="out_of_pocket" if m.get("kind") == "out_of_pocket" else "deductible",
                level=_s(m, "level"),
                network=_network(m.get("network")),
                total_cents=_i(m, "total_cents"),
                remaining_cents=_i(m, "remaining_cents"),
                met_cents=_i(m, "met_cents"),
                sources=_strs(m.get("sources")),
            )
            for m in _rows(data.get("money"))
        ),
        estimate_rule_version=_i(data, "estimate_rule_version"),
        estimate_range=bool(data.get("estimate_range")),
        patient_low_cents=_i(data, "patient_low_cents"),
        patient_high_cents=_i(data, "patient_high_cents"),
        score=_i(data, "score"),
        reasons=tuple(
            ConfidenceReason(
                _s(r, "code"), bool(r.get("passed")), _i(r, "weight") or 0, _s(r, "words")
            )
            for r in _rows(data.get("reasons"))
        ),
        what_to_check=_strs(data.get("what_to_check")),
        required=tuple(required),
        phone=_s(data, "phone"),
        manual=bool(data.get("manual")),
    )
