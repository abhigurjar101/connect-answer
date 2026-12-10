"""The effective configuration of one order: every check and rule that applies, where it
came from, what it overrode, and the conflicts a person must settle.

Enabled, applicable, executable and blocking are kept apart:

- enabled: chosen by the organization (or locked on);
- applicable: the order is one it is about (a self-pay order skips insurance checks);
- executable: an existing check carries it out (else "not available yet");
- blocking: it stops the move when it fails (an error).

More specific is not automatically authoritative: when two current rule sets fit the order
equally (each names as many scope keys, but different ones), the lookup still picks one by
the kind's key order, and the pair is reported as a conflict for a person. A mandatory check
that is off or not blocking while the lock is off is reported too. A retired (expired)
version is never used; it is listed so a person sees it no longer applies.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

from connect.modules.rules.domain.catalog import CATALOG, IMPL_LABEL, CatalogCheck
from connect.modules.rules.domain.rules import (
    RuleKind,
    RuleSet,
    clean_lookup,
    current_versions,
    fits,
    specificity,
)
from connect.modules.rules.domain.scope_keys import (
    DELIVERY_TYPE,
    PATIENT_COUNTY,
    PATIENT_STATE,
    PAYER_CLASS,
)

ConflictKind = Literal["tie", "mandatory_off", "mandatory_not_blocking", "payer_lowered"]


@dataclass(frozen=True, slots=True)
class Was:
    source: str
    value: str


@dataclass(frozen=True, slots=True)
class ConfigLine:
    """What the owner's code says of one configurable check for this order: an order check
    from orders' own merge, or a claim scrub check from billing's settings."""

    impl_kind: str
    key: str
    severity: str
    """off, information, warning or error."""
    source: str
    overrode: tuple[Was, ...] = ()
    locked: bool = False
    applicable: bool = True
    note: str = ""


@dataclass(frozen=True, slots=True)
class EffectiveCheck:
    key: str
    label: str
    stage: int
    klass: str
    impl_kind: str
    impl_key: str
    enabled: bool
    applicable: bool
    executable: bool
    blocking: bool
    severity: str
    source: str
    overrode: tuple[Was, ...]
    locked: bool
    why: str


@dataclass(frozen=True, slots=True)
class SetRef:
    id: str
    version: int
    scope: Mapping[str, str]
    name: str
    effective_from: date | None
    state: str


@dataclass(frozen=True, slots=True)
class RuleApplies:
    owner: str
    kind: str
    label: str
    lookup: Mapping[str, str]
    chosen: SetRef | None
    overridden: tuple[SetRef, ...]
    """Current sets that fit, less specific than the one chosen."""
    tied: tuple[SetRef, ...]
    """Current sets that fit as specifically as the one chosen, naming other keys."""
    expired: tuple[SetRef, ...]
    """Retired versions of a scope that fits: never used."""


@dataclass(frozen=True, slots=True)
class Conflict:
    kind: ConflictKind
    fingerprint: str
    """The same conflict has the same fingerprint, so it is raised once."""
    summary: str


@dataclass(frozen=True, slots=True)
class OrderScope:
    order_id: str
    order_type: str
    payer_id: str
    hcpcs: tuple[str, ...]
    self_pay: bool
    status: str
    plan_id: str = ""
    """The primary policy's plan (its code), when known (wave 3)."""
    contract_id: str = ""
    """The payer's contract in force for the order (its id), when known (wave 3)."""
    branch_id: str = ""
    """The order's branch (its id), when it names one (wave 3)."""
    payer_class: str = ""
    """GF1: the class of the order's payer (its plan's class first), when known."""
    patient_state: str = ""
    """GF1: the two-letter state of the patient's home address, when known."""
    patient_county: str = ""
    """GF1: the county of the patient's home address, when known."""
    delivery_type: str = ""
    """GF1: how the order reaches the patient, when it has a delivery."""

    def shared(self) -> dict[str, str]:
        """The shared scope keys (GF1) with a known value."""
        found = {
            PAYER_CLASS: self.payer_class,
            PATIENT_STATE: self.patient_state,
            PATIENT_COUNTY: self.patient_county,
            DELIVERY_TYPE: self.delivery_type,
        }
        return {key: value for key, value in found.items() if value}


def ref(rule_set: RuleSet) -> SetRef:
    return SetRef(
        id=str(rule_set.id),
        version=rule_set.version,
        scope=dict(rule_set.scope),
        name=rule_set.name,
        effective_from=rule_set.effective_from,
        state=rule_set.state,
    )


def lookups(scope: OrderScope) -> list[dict[str, str]]:
    """The scopes the order's rules are looked up by: one per item code, with the payer
    and the order type (or one with no code when the order has none)."""
    base = {"payer_id": scope.payer_id, "order_type": scope.order_type}
    # Wave 3: a plan, a contract and a branch, read only by kinds that name those keys.
    base |= {
        key: value
        for key, value in (
            ("plan_id", scope.plan_id),
            ("contract_id", scope.contract_id),
            ("branch_id", scope.branch_id),
        )
        if value
    }
    # GF1: the shared keys, read only by kinds that opt into them.
    base |= scope.shared()
    if not scope.hcpcs:
        return [dict(base)]
    return [base | {"item_code": c, "code": c, "hcpcs": c} for c in scope.hcpcs]


def fit_kind(
    kind: RuleKind, sets: Iterable[RuleSet], lookup: Mapping[str, object], day: date
) -> RuleApplies:
    mine = [s for s in sets if (s.owner, s.kind) == (kind.owner, kind.key)]
    cleaned = clean_lookup(kind, lookup)
    current = [s for s in current_versions(mine, day).values() if fits(s.scope, cleaned)]
    ranked = sorted(current, key=lambda s: specificity(kind, s.scope), reverse=True)
    chosen = ranked[0] if ranked else None
    tied: list[SetRef] = []
    overridden: list[SetRef] = []
    for other in ranked[1:]:
        if chosen is not None and len(other.scope) == len(chosen.scope):
            tied.append(ref(other))
        else:
            overridden.append(ref(other))
    expired = [ref(s) for s in mine if s.state == "retired" and s.scope and fits(s.scope, cleaned)]
    return RuleApplies(
        owner=kind.owner,
        kind=kind.key,
        label=kind.label,
        lookup=cleaned,
        chosen=ref(chosen) if chosen is not None else None,
        overridden=tuple(overridden),
        tied=tuple(tied),
        expired=tuple(sorted(expired, key=lambda r: -r.version)[:5]),
    )


def _builtin_why(check: CatalogCheck) -> str:
    kind = check.impl.kind
    if kind == "rx":
        return "Intake's prescription checklist runs it on every order"
    if kind == "requirement":
        return "applies where a qualification rule for the order's item asks for it"
    if kind == "intake_stage":
        return f"Intake's '{check.impl.key}' stage does it"
    return "the platform always does it"


def effective_checks(
    lines: Sequence[ConfigLine], scope: OrderScope, *, mandatory_lock: bool
) -> tuple[EffectiveCheck, ...]:
    """Every catalog check for the order, from what the owners' code said."""
    by_impl: dict[tuple[str, str], ConfigLine] = {(c.impl_kind, c.key): c for c in lines}
    rows: list[EffectiveCheck] = []
    for check in CATALOG:
        impl = check.impl
        common: dict[str, Any] = {
            "key": check.key,
            "label": check.label,
            "stage": check.stage,
            "klass": check.klass,
            "impl_kind": impl.kind,
            "impl_key": impl.key,
        }
        if not impl.available:
            rows.append(
                EffectiveCheck(
                    **common,
                    enabled=False,
                    applicable=False,
                    executable=False,
                    blocking=False,
                    severity="off",
                    source="catalog",
                    overrode=(),
                    locked=False,
                    why="not available yet: no existing check carries it out",
                )
            )
            continue
        if not impl.configurable:
            rows.append(
                EffectiveCheck(
                    **common,
                    enabled=True,
                    applicable=True,
                    executable=True,
                    blocking=check.mandatory,
                    severity="built in",
                    source=IMPL_LABEL[impl.kind],
                    overrode=(),
                    locked=check.mandatory,
                    why=_builtin_why(check),
                )
            )
            continue
        line = by_impl.get((impl.kind, impl.key))
        severity = line.severity if line is not None else "off"
        enabled = severity != "off"
        applicable = line.applicable if line is not None else True
        why_parts: list[str] = []
        if line is None or not enabled:
            why_parts.append("not chosen for this order")
        else:
            why_parts.append(f"from {line.source}")
        if line is not None and line.overrode:
            why_parts.append(
                "replacing " + ", ".join(f"{w.value} from {w.source}" for w in line.overrode)
            )
        if line is not None and line.locked:
            why_parts.append("locked: a mandatory check always blocks")
        if line is not None and line.note:
            why_parts.append(line.note)
        if not applicable:
            why_parts.append("does not apply to this order")
        if check.mandatory and not mandatory_lock and severity != "error":
            why_parts.append("mandatory, but the organization's lock is off")
        rows.append(
            EffectiveCheck(
                **common,
                enabled=enabled,
                applicable=applicable,
                executable=True,
                blocking=enabled and applicable and severity == "error",
                severity=severity,
                source=line.source if line is not None and enabled else "none",
                overrode=line.overrode if line is not None else (),
                locked=line.locked if line is not None else False,
                why="; ".join(why_parts),
            )
        )
    return tuple(rows)


def conflicts(
    rows: Sequence[EffectiveCheck], rules: Sequence[RuleApplies], scope: OrderScope
) -> tuple[Conflict, ...]:
    found: dict[str, Conflict] = {}
    for applies in rules:
        if applies.chosen is None or not applies.tied:
            continue
        ids = sorted([applies.chosen.id, *(t.id for t in applies.tied)])
        fingerprint = f"tie:{applies.owner}/{applies.kind}:" + ",".join(ids)
        scopes = " and ".join(
            ", ".join(f"{k} {v}" for k, v in s.scope.items())
            for s in (applies.chosen, *applies.tied)
        )
        found[fingerprint] = Conflict(
            "tie",
            fingerprint,
            f"{applies.label}: rule sets for {scopes} both fit this order equally; the"
            " lookup picked one by key order. Decide which applies.",
        )
    seen_impl: set[tuple[str, str]] = set()
    for row in rows:
        if row.klass != "M" or row.impl_kind not in ("order_check", "scrub"):
            continue
        if (row.impl_kind, row.impl_key) in seen_impl or not row.applicable:
            continue
        seen_impl.add((row.impl_kind, row.impl_key))
        if row.severity == "off":
            fingerprint = f"mandatory_off:{row.impl_kind}/{row.impl_key}:{scope.order_type}"
            found[fingerprint] = Conflict(
                "mandatory_off",
                fingerprint,
                f"The mandatory check '{row.label}' is switched off for this order's settings.",
            )
        elif row.severity != "error":
            fingerprint = f"mandatory_soft:{row.impl_kind}/{row.impl_key}:{scope.order_type}"
            found[fingerprint] = Conflict(
                "mandatory_not_blocking",
                fingerprint,
                f"The mandatory check '{row.label}' is a {row.severity} and does not block.",
            )
        for was in row.overrode:
            if row.source == "payer" and was.value == "error" and row.severity != "error":
                fingerprint = f"payer_lowered:{row.impl_key}:{scope.payer_id}"
                found[fingerprint] = Conflict(
                    "payer_lowered",
                    fingerprint,
                    f"Payer {scope.payer_id} lowers the mandatory check '{row.label}'"
                    f" from error to {row.severity}.",
                )
    return tuple(found.values())
