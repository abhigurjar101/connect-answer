"""The check catalog's use cases: the Check Studio, the safety switches with their preview,
the starter pack's review, custom checks, the seven-stage map of an order and its effective
configuration.

Who may do it is decided before the call, by the route's permission. The Studio writes to
the settings that already run the checks: an order type's (or every type's) order check
settings through orders, billing's scrub settings through billing, and a payer's rules as a
draft rule set the organization's approver approves in the rule set flow. A check chosen
for an item code is kept here. Every change writes a line of the Studio's history; a safety
switch and the starter pack's review are also written to the organization's audit log.

The effective configuration raises each conflict once, as a "Needs you" item on the order
for the approver; a simulation never raises anything and never sends anything.
"""

from __future__ import annotations

import builtins
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Any, cast
from uuid import UUID, uuid4

from connect.modules.rules.application.check_ports import (
    ConflictQueue,
    LevelStore,
    OrderCheckConfig,
    OrderFacts,
    ScrubConfig,
    StudioStore,
    TypeSettings,
)
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.application.words import CheckWriter
from connect.modules.rules.domain.catalog import (
    CATALOG,
    CatalogCheck,
    FilterClass,
    check_of,
    search,
)
from connect.modules.rules.domain.custom import (
    CUSTOM_CHECK,
    FIELDS,
    CustomResult,
    clean_custom_check,
    runs_on,
)
from connect.modules.rules.domain.custom import OWNER as RULES_OWNER
from connect.modules.rules.domain.custom import judge as judge_custom
from connect.modules.rules.domain.dependencies import dependency_notes
from connect.modules.rules.domain.effective import (
    Conflict,
    EffectiveCheck,
    OrderScope,
    RuleApplies,
    conflicts,
    effective_checks,
    fit_kind,
    lookups,
)
from connect.modules.rules.domain.rules import Actor, RuleSet, scope_key
from connect.modules.rules.domain.scope_keys import shared_fit
from connect.modules.rules.domain.stages import StageMap, stage_map
from connect.modules.rules.domain.studio import (
    LEVEL_DEFAULTS,
    NEEDS_KINDS,
    SETUP_CHECK,
    CodeChoice,
    Scope,
    StudioAction,
    StudioLine,
    Switches,
    check_change,
    check_level,
    check_scope,
    level_of,
    locked,
    new_organization,
    scrub_severity_of,
    severity_of,
    starter_changes,
)
from connect.modules.rules.domain.templates import NEEDS_REVIEW, template_of
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError
from connect.platform.common.time import utcnow

ORDERS = "orders"
PAYER_CHECKS = "payer_checks"
BILLING = "billing"
CLAIM_SCRUB = "claim_scrub"
ANY_TYPE = ""
PREVIEW_LIMIT = 500


@dataclass(frozen=True, slots=True)
class CatalogRow:
    check: CatalogCheck
    current: str
    """What every order (or every claim) uses today: off, information, warning, error, or
    "built in" / "not available yet"."""
    locked: bool
    scoped: int
    """Settings narrower than every order: order types, payers' current rules and item
    codes."""


@dataclass(frozen=True, slots=True)
class StudioResult:
    message: str
    rule_set_id: UUID | None = None
    """A draft written for a payer: it applies once the approver approves it."""
    notes: tuple[str, ...] = ()
    """What a person should know: a check it rests on is off, or checks rest on it
    (wave 3). Advice only."""


@dataclass(frozen=True, slots=True)
class BulkLine:
    key: str
    label: str
    done: bool
    message: str


@dataclass(frozen=True, slots=True)
class WordsDraft:
    """A custom check drafted from a person's words: the draft, or why none was kept."""

    rule_set: RuleSet | None
    body: Mapping[str, Any]
    problem: str = ""
    writer: str = ""


@dataclass(frozen=True, slots=True)
class TemplateApplied:
    template: str
    drafts: tuple[RuleSet, ...]
    suggested: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class AffectedOrder:
    order_id: UUID
    checks: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class SwitchPreview:
    mandatory_lock: bool
    payer_adds: bool
    affected: tuple[AffectedOrder, ...]
    scanned: int
    limited: bool
    """More open orders than the preview reads."""


@dataclass(frozen=True, slots=True)
class Effective:
    scope: OrderScope
    switches: Switches
    checks: tuple[EffectiveCheck, ...]
    rules: tuple[RuleApplies, ...]
    custom: tuple[CustomResult, ...]
    conflicts: tuple[Conflict, ...]
    raised: int
    """Conflicts raised as new 'Needs you' items by this look."""


@dataclass(frozen=True, slots=True)
class Simulation:
    rule_set: RuleSet
    before: RuleApplies | None
    after: RuleApplies | None
    custom: CustomResult | None
    changes: bool
    """The draft would change what applies to the order."""


class CheckStudioService:
    def __init__(
        self,
        store: StudioStore,
        rules: RuleService,
        *,
        orders: OrderCheckConfig | None = None,
        scrub: ScrubConfig | None = None,
        facts: OrderFacts | None = None,
        queue: ConflictQueue | None = None,
        audit: AuditLog | None = None,
        levels: LevelStore | None = None,
        medical: Callable[[UUID], Awaitable[bool]] | None = None,
        writer: CheckWriter | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._store = store
        self._rules = rules
        # The levels the Studio keeps itself (revenue review checks, "setup missing").
        self._levels = levels
        # Whether the organization is in healthcare: "setup missing" is for it only.
        self._medical = medical
        self._orders = orders
        self._scrub = scrub
        self._facts = facts
        self._queue = queue
        self._audit = audit
        # Turns a person's words into a draft custom check (wave 3). None: not offered.
        self._writer = writer
        self._now = now
        self._new_id = new_id

    # ---- reading ---------------------------------------------------------------------

    async def switches(self, tenant_id: UUID) -> Switches:
        found = await self._store.switches(tenant_id)
        return found if found is not None else new_organization(tenant_id)

    def _need_orders(self) -> OrderCheckConfig:
        if self._orders is None:
            raise ValidationError("order checks are not connected")
        return self._orders

    def _need_scrub(self) -> ScrubConfig:
        if self._scrub is None:
            raise ValidationError("claim checks are not connected")
        return self._scrub

    def _need_facts(self) -> OrderFacts:
        if self._facts is None:
            raise ValidationError("orders are not connected")
        return self._facts

    async def _type_settings(self, tenant_id: UUID) -> builtins.list[TypeSettings]:
        return await self._orders.settings(tenant_id) if self._orders is not None else []

    async def catalog(
        self,
        tenant_id: UUID,
        *,
        text: str = "",
        stage: int | None = None,
        klass: FilterClass = "",
        available: bool | None = None,
    ) -> builtins.list[CatalogRow]:
        """The catalog with what the organization uses for each check today."""
        switches = await self.switches(tenant_id)
        kept = await self._type_settings(tenant_id)
        every = {
            key: severity
            for s in kept
            if s.order_type == ANY_TYPE and s.status == "done"
            for key, severity, _ in s.checks
        }
        scrub = await self._scrub.settings(tenant_id) if self._scrub is not None else {}
        payer_checks = (
            await self._rules.current(tenant_id, ORDERS, PAYER_CHECKS)
            if (self._has_kind(ORDERS, PAYER_CHECKS))
            else []
        )
        payer_scrub = (
            await self._rules.current(tenant_id, BILLING, CLAIM_SCRUB)
            if (self._has_kind(BILLING, CLAIM_SCRUB))
            else []
        )
        choices = await self._store.choices(tenant_id)
        levels = await self._levels.levels(tenant_id) if self._levels is not None else {}
        rows: list[CatalogRow] = []
        for check in search(text, stage=stage, klass=klass, available=available):
            impl = check.impl
            scoped = 0
            if not impl.available:
                current = "not available yet"
            elif impl.kind == "order_check":
                current = every.get(impl.key, "off")
                scoped += sum(
                    1
                    for s in kept
                    if s.order_type != ANY_TYPE and any(k == impl.key for k, _, _ in s.checks)
                )
                scoped += sum(1 for r in payer_checks if _names_check(r.body, impl.key))
                scoped += sum(1 for c in choices if c.order_check == impl.key)
            elif impl.kind == "scrub":
                current = scrub.get(impl.key, "default")
                scoped += sum(
                    1
                    for r in payer_scrub
                    if impl.key in cast(dict[str, Any], r.body.get("checks") or {})
                )
            elif impl.kind in ("review", "library"):
                current = level_of(impl.key, levels)
            else:
                current = "built in"
            rows.append(CatalogRow(check, current, locked(check, switches), scoped))
        return rows

    def _has_kind(self, owner: str, key: str) -> bool:
        return any((k.owner, k.key) == (owner, key) for k in self._rules.kinds())

    def has_kind(self, owner: str, key: str) -> bool:
        return self._has_kind(owner, key)

    def order_facts(self) -> OrderFacts:
        """The orders port, for the check runs (wave 3)."""
        return self._need_facts()

    async def note(
        self,
        tenant_id: UUID,
        by: UUID | None,
        action: StudioAction,
        check_key: str = "",
        **detail: Any,
    ) -> None:
        """A line of the Studio's history, for the check runs (wave 3)."""
        await self._line(tenant_id, by, action, check_key, **detail)

    async def history(
        self, tenant_id: UUID, check_key: str = "", limit: int = 100
    ) -> builtins.list[StudioLine]:
        return await self._store.lines(tenant_id, check_key=check_key, limit=max(1, limit))

    # ---- writing ---------------------------------------------------------------------

    async def _line(
        self,
        tenant_id: UUID,
        by: UUID | None,
        action: StudioAction,
        check_key: str = "",
        **detail: Any,
    ) -> None:
        await self._store.add_line(
            StudioLine(
                id=self._new_id(),
                tenant_id=tenant_id,
                at=self._now(),
                action=action,
                check_key=check_key,
                by_user=by,
                detail=detail,
            )
        )

    async def _audit_entry(
        self, by: UUID, action: str, target: str, **detail: str | int | bool | None
    ) -> None:
        if self._audit is not None:
            await self._audit.record(
                AuditRecord(
                    actor_kind="user",
                    actor_id=by,
                    action=action,
                    target_type="check_catalog",
                    target_id=target,
                    detail=detail,
                )
            )

    async def set_check(
        self,
        tenant_id: UUID,
        by: UUID,
        key: str,
        scope: Scope,
        severity: str,
        *,
        kinds: Sequence[str] = (),
        note: str = "",
    ) -> StudioResult:
        """Switch a check on or off, or change its severity, for a scope."""
        check = check_of(key)
        switches = await self.switches(tenant_id)
        chosen = severity_of(severity)
        check_change(check, chosen, switches, scope.status)
        check_scope(check, scope)
        if check.impl.kind in ("review", "library"):
            made = await self._set_level(tenant_id, by, check.impl.key, chosen, check.key)
        elif check.impl.kind == "scrub":
            made = await self._set_scrub(tenant_id, by, check, scope, chosen)
        else:
            made = await self._set_order_check(tenant_id, by, check, scope, chosen, kinds, note)
        notes = await self.dependency_notes(tenant_id, key, chosen)
        return replace(made, notes=tuple(notes)) if notes else made

    async def dependency_notes(self, tenant_id: UUID, key: str, severity: str) -> list[str]:
        """Advice before a change: a check this one rests on is off for every order, or
        checks that rest on it stay on (wave 3). Never stops the change."""
        current = {row.check.key: row.current for row in await self.catalog(tenant_id)}
        return dependency_notes(check_of(key), severity, current)

    # ---- select all eligible (wave 3) --------------------------------------------------

    async def eligible(
        self, tenant_id: UUID, keys: Sequence[str], scope: Scope, severity: str
    ) -> builtins.list[BulkLine]:
        """For each check, whether the Studio may set it to `severity` for `scope`, and
        why not. Reads only."""
        switches = await self.switches(tenant_id)
        chosen = severity_of(severity)
        found: list[BulkLine] = []
        for key in dict.fromkeys(keys):
            check = check_of(key)
            try:
                check_change(check, chosen, switches, scope.status)
                check_scope(check, scope)
                if check.impl.kind == "scrub":
                    scrub_severity_of(chosen)
                if check.impl.kind in ("review", "library"):
                    check_level(check.impl.key, chosen)
                if check.impl.key in NEEDS_KINDS and chosen != "off":
                    raise ValidationError("it needs the document kinds: set it on its own")
            except (ValidationError, ConflictError) as problem:
                found.append(BulkLine(key, check.label, False, problem.message))
                continue
            found.append(BulkLine(key, check.label, True, "eligible"))
        return found

    async def set_many(
        self,
        tenant_id: UUID,
        by: UUID,
        keys: Sequence[str],
        scope: Scope,
        severity: str,
        *,
        note: str = "",
    ) -> builtins.list[BulkLine]:
        """Set every eligible check of the list to `severity` for `scope` at once; a check
        that is not eligible is left as it is and says why."""
        done: list[BulkLine] = []
        for line in await self.eligible(tenant_id, keys, scope, severity):
            if not line.done:
                done.append(line)
                continue
            result = await self.set_check(tenant_id, by, line.key, scope, severity, note=note)
            message = result.message + ("; " + "; ".join(result.notes) if result.notes else "")
            done.append(BulkLine(line.key, line.label, True, message))
        return done

    async def _set_order_check(
        self,
        tenant_id: UUID,
        by: UUID,
        check: CatalogCheck,
        scope: Scope,
        severity: str,
        kinds: Sequence[str],
        note: str,
    ) -> StudioResult:
        impl = check.impl.key
        if scope.kind == "hcpcs":
            return await self._set_code_choice(tenant_id, by, check, scope, severity, note)
        if scope.kind == "payer":
            return await self._set_payer_checks(tenant_id, by, check, scope, severity, kinds)
        orders = self._need_orders()
        order_type = scope.order_type if scope.kind == "order_type" else ANY_TYPE
        kept = await orders.settings(tenant_id)
        own = next(
            (s for s in kept if s.order_type == order_type and s.status == scope.status), None
        )
        rows = [(k, s, tuple(kd)) for k, s, kd in (own.checks if own is not None else ())]
        rows = _with(rows, impl, severity, kinds)
        await orders.save(tenant_id, by, order_type, scope.status, rows)
        await self._line(
            tenant_id,
            by,
            "set",
            check.key,
            scope=scope.describe(),
            status=scope.status,
            severity=severity,
            order_check=impl,
        )
        return StudioResult(f"{check.label}: {severity} for {scope.describe()}")

    async def _set_code_choice(
        self,
        tenant_id: UUID,
        by: UUID,
        check: CatalogCheck,
        scope: Scope,
        severity: str,
        note: str,
        cloned_from: UUID | None = None,
    ) -> StudioResult:
        now = self._now()
        found = next(
            (
                c
                for c in await self._store.choices(tenant_id)
                if c.order_check == check.impl.key
                and c.hcpcs == scope.hcpcs
                and c.status == scope.status
            ),
            None,
        )
        if severity == "off":
            if found is not None:
                await self._store.save_choice(
                    replace(found, state="restored", updated_at=now, updated_by=by)
                )
        elif found is not None:
            await self._store.save_choice(
                replace(found, severity=severity_of(severity), updated_at=now, updated_by=by)
            )
        else:
            await self._store.save_choice(
                CodeChoice(
                    id=self._new_id(),
                    tenant_id=tenant_id,
                    check_key=check.key,
                    order_check=check.impl.key,
                    hcpcs=scope.hcpcs,
                    status=scope.status,
                    severity=severity_of(severity),
                    state="active",
                    created_at=now,
                    updated_at=now,
                    created_by=by,
                    updated_by=by,
                    cloned_from=cloned_from,
                    note=" ".join(note.split())[:500],
                )
            )
        await self._line(tenant_id, by, "set", check.key, scope=scope.describe(), severity=severity)
        return StudioResult(f"{check.label}: {severity} for {scope.describe()}")

    async def _current_body(
        self, tenant_id: UUID, owner: str, kind: str, scope: Mapping[str, str]
    ) -> dict[str, Any]:
        key = scope_key({k: v for k, v in scope.items() if v})
        for found in await self._rules.current(tenant_id, owner, kind):
            if found.scope_key == key:
                return dict(found.body)
        return {}

    async def _set_payer_checks(
        self,
        tenant_id: UUID,
        by: UUID,
        check: CatalogCheck,
        scope: Scope,
        severity: str,
        kinds: Sequence[str],
    ) -> StudioResult:
        rule_scope = {"payer_id": scope.payer_id, "order_type": scope.order_type}
        body = await self._current_body(tenant_id, ORDERS, PAYER_CHECKS, rule_scope)
        statuses = dict(cast(dict[str, Any], body.get("statuses") or {}))
        if scope.status in statuses:
            current = cast(list[dict[str, Any]], statuses[scope.status])
            rows = [
                (str(e.get("key")), str(e.get("severity")), tuple(e.get("kinds") or ()))
                for e in current
            ]
        else:
            # A status the payer did not name yet starts from what every order uses.
            kept = await self._type_settings(tenant_id)
            base = next(
                (
                    s
                    for s in kept
                    if s.order_type == (scope.order_type or ANY_TYPE) and s.status == scope.status
                ),
                None,
            )
            rows = [(k, s, tuple(kd)) for k, s, kd in (base.checks if base else ())]
        rows = _with(rows, check.impl.key, severity, kinds)
        statuses[scope.status] = [{"key": k, "severity": s, "kinds": list(kd)} for k, s, kd in rows]
        made = await self._rules.draft(
            tenant_id,
            Actor.person(by),
            ORDERS,
            PAYER_CHECKS,
            rule_scope,
            {"statuses": statuses},
            name=f"Check Studio: {check.label}",
            note=f"{check.label} {severity} for {scope.describe()}, from the Check Studio",
        )
        await self._line(
            tenant_id,
            by,
            "set",
            check.key,
            scope=scope.describe(),
            severity=severity,
            rule_set_id=str(made.id),
        )
        return StudioResult(
            f"A draft of payer {scope.payer_id}'s order checks is written: it applies once"
            " your approver approves it",
            made.id,
        )

    async def _set_scrub(
        self, tenant_id: UUID, by: UUID, check: CatalogCheck, scope: Scope, severity: str
    ) -> StudioResult:
        value = scrub_severity_of(severity)
        if scope.kind == "payer":
            rule_scope = {"payer_id": scope.payer_id}
            body = await self._current_body(tenant_id, BILLING, CLAIM_SCRUB, rule_scope)
            checks = dict(cast(dict[str, str], body.get("checks") or {}))
            checks[check.impl.key] = value
            made = await self._rules.draft(
                tenant_id,
                Actor.person(by),
                BILLING,
                CLAIM_SCRUB,
                rule_scope,
                {"checks": checks},
                name=f"Check Studio: {check.label}",
                note=f"{check.label} {value} for {scope.describe()}, from the Check Studio",
            )
            await self._line(
                tenant_id,
                by,
                "set",
                check.key,
                scope=scope.describe(),
                severity=value,
                rule_set_id=str(made.id),
            )
            return StudioResult(
                f"A draft of payer {scope.payer_id}'s claim checks is written: it applies once"
                " your approver approves it",
                made.id,
            )
        scrub = self._need_scrub()
        checks = dict(await scrub.settings(tenant_id))
        checks[check.impl.key] = value
        await scrub.save(tenant_id, by, checks)
        await self._line(tenant_id, by, "set", check.key, scope="every claim", severity=value)
        return StudioResult(f"{check.label}: {value} for every claim")

    async def clone(
        self, tenant_id: UUID, by: UUID, key: str, source: Scope, target: Scope
    ) -> StudioResult:
        """Copy a check's setting from one scope to another (for example from every order to
        one payer)."""
        check = check_of(key)
        severity = await self._severity_at(tenant_id, check, source)
        if severity == "off":
            raise ValidationError(f"the check is off for {source.describe()}: nothing to copy")
        result = await self.set_check(tenant_id, by, key, target, severity)
        await self._line(
            tenant_id, by, "cloned", key, source=source.describe(), target=target.describe()
        )
        return result

    # ---- levels the Studio keeps (t_0096) -------------------------------------------

    def _need_levels(self) -> LevelStore:
        if self._levels is None:
            raise ValidationError("the Studio's levels are not connected")
        return self._levels

    async def _set_level(
        self, tenant_id: UUID, by: UUID, key: str, severity: str, line_key: str
    ) -> StudioResult:
        value = check_level(key, severity)
        await self._need_levels().save_level(tenant_id, key, value, by, self._now())
        await self._line(tenant_id, by, "set", line_key, scope="every order", severity=value)
        return StudioResult(f"{line_key}: {value}")

    async def levels(self, tenant_id: UUID) -> dict[str, str]:
        """Every level the Studio keeps, the organization's or the default."""
        kept = await self._levels.levels(tenant_id) if self._levels is not None else {}
        return {key: level_of(key, kept) for key in LEVEL_DEFAULTS}

    async def medical(self, tenant_id: UUID) -> bool:
        return await self._medical(tenant_id) if self._medical is not None else False

    async def setup_check(self, tenant_id: UUID) -> tuple[bool, str]:
        """Whether "setup missing" applies (a medical organization) and its level."""
        if not await self.medical(tenant_id):
            return False, "off"
        return True, (await self.levels(tenant_id))[SETUP_CHECK]

    async def set_setup_check(self, tenant_id: UUID, by: UUID, severity: str) -> StudioResult:
        """Set the level of "setup missing" for every order: a warning by default."""
        if not await self.medical(tenant_id):
            raise ValidationError("this check is for organizations in healthcare only")
        return await self._set_level(tenant_id, by, SETUP_CHECK, severity, SETUP_CHECK)

    async def _severity_at(self, tenant_id: UUID, check: CatalogCheck, scope: Scope) -> str:
        impl = check.impl.key
        if check.impl.kind in ("review", "library"):
            return (await self.levels(tenant_id)).get(impl, "off")
        if check.impl.kind == "scrub":
            if scope.kind == "payer":
                body = await self._current_body(
                    tenant_id, BILLING, CLAIM_SCRUB, {"payer_id": scope.payer_id}
                )
                return str(cast(dict[str, str], body.get("checks") or {}).get(impl, "off"))
            return (await self._need_scrub().settings(tenant_id)).get(impl, "off")
        if scope.kind == "hcpcs":
            for c in await self._store.choices(tenant_id):
                if c.order_check == impl and c.hcpcs == scope.hcpcs and c.status == scope.status:
                    return c.severity
            return "off"
        if scope.kind == "payer":
            body = await self._current_body(
                tenant_id,
                ORDERS,
                PAYER_CHECKS,
                {"payer_id": scope.payer_id, "order_type": scope.order_type},
            )
            entries = cast(dict[str, Any], body.get("statuses") or {}).get(scope.status) or []
            for e in cast(list[dict[str, Any]], entries):
                if e.get("key") == impl:
                    return str(e.get("severity"))
            return "off"
        order_type = scope.order_type if scope.kind == "order_type" else ANY_TYPE
        for s in await self._type_settings(tenant_id):
            if s.order_type == order_type and s.status == scope.status:
                for k, sev, _ in s.checks:
                    if k == impl:
                        return sev
        return "off"

    async def restore(self, tenant_id: UUID, by: UUID, key: str) -> StudioResult:
        """Back to the defaults: for every order, the reviewed starter pack's severity (an
        order check) or billing's own (a claim check); item code choices end. A payer's
        rules are not changed here: they are retired in the rule set flow."""
        check = check_of(key)
        switches = await self.switches(tenant_id)
        if not check.impl.configurable:
            raise ValidationError("this check has no settings to restore")
        if check.impl.kind in ("review", "library"):
            await self._need_levels().save_level(
                tenant_id, check.impl.key, LEVEL_DEFAULTS[check.impl.key], by, self._now()
            )
        elif check.impl.kind == "scrub":
            scrub = self._need_scrub()
            checks = dict(await scrub.settings(tenant_id))
            checks.pop(check.impl.key, None)
            await scrub.save(tenant_id, by, checks)
        else:
            if switches.starter != "reviewed":
                raise ConflictError(
                    "the platform's starter pack needs your approver's review before its"
                    " defaults can be restored"
                )
            default = "error" if locked(check, switches) else check.default_severity
            orders = self._need_orders()
            kept = await orders.settings(tenant_id)
            own = next((s for s in kept if s.order_type == ANY_TYPE and s.status == "done"), None)
            rows = [(k, s, tuple(kd)) for k, s, kd in (own.checks if own is not None else ())]
            current_kinds = next((kd for k, _, kd in rows if k == check.impl.key), ())
            if check.impl.key in NEEDS_KINDS and default != "off" and not current_kinds:
                default = "off"
            rows = _with(rows, check.impl.key, default, current_kinds)
            await orders.save(tenant_id, by, ANY_TYPE, "done", rows)
            now = self._now()
            for choice in await self._store.choices(tenant_id):
                if choice.order_check == check.impl.key:
                    await self._store.save_choice(
                        replace(choice, state="restored", updated_at=now, updated_by=by)
                    )
        await self._line(tenant_id, by, "restored", key)
        return StudioResult(f"{check.label}: defaults restored")

    # ---- safety switches -------------------------------------------------------------

    async def preview_switches(
        self, tenant_id: UUID, *, mandatory_lock: bool, payer_adds: bool
    ) -> SwitchPreview:
        """The open orders that would now stop on completion with the switches as given.
        Reads only."""
        facts = self._need_facts()
        before = await self.switches(tenant_id)
        after = replace(before, mandatory_lock=mandatory_lock, payer_adds=payer_adds)
        ids = await facts.open_orders(tenant_id, PREVIEW_LIMIT + 1)
        affected: list[AffectedOrder] = []
        for order_id in ids[:PREVIEW_LIMIT]:
            stops = await facts.newly_blocking(tenant_id, order_id, before, after)
            if stops:
                affected.append(AffectedOrder(order_id, stops))
        return SwitchPreview(
            mandatory_lock=mandatory_lock,
            payer_adds=payer_adds,
            affected=tuple(affected),
            scanned=min(len(ids), PREVIEW_LIMIT),
            limited=len(ids) > PREVIEW_LIMIT,
        )

    async def set_switches(
        self,
        tenant_id: UUID,
        by: UUID,
        *,
        mandatory_lock: bool,
        payer_adds: bool,
        previewed: int | None,
    ) -> Switches:
        """Switch the safety changes. Switching one on needs the preview's count, so a
        person saw what would stop; it is written to the audit log."""
        before = await self.switches(tenant_id)
        turning_on = (mandatory_lock and not before.mandatory_lock) or (
            payer_adds and not before.payer_adds
        )
        if turning_on and previewed is None:
            raise ValidationError("look at the preview of the open orders first")
        if turning_on and self._facts is not None:
            preview = await self.preview_switches(
                tenant_id, mandatory_lock=mandatory_lock, payer_adds=payer_adds
            )
            if len(preview.affected) != previewed:
                raise ConflictError(
                    "the open orders changed since the preview: look at the preview again"
                )
        now = self._now()
        saved = replace(
            before,
            mandatory_lock=mandatory_lock,
            payer_adds=payer_adds,
            updated_at=now,
            updated_by=by,
            kept=True,
        )
        await self._store.save_switches(saved)
        await self._line(
            tenant_id,
            by,
            "switched",
            mandatory_lock=mandatory_lock,
            payer_adds=payer_adds,
            was_lock=before.mandatory_lock,
            was_payer_adds=before.payer_adds,
            previewed=previewed,
        )
        await self._audit_entry(
            by,
            "rules.checks.safety_switched",
            str(tenant_id),
            mandatory_lock=mandatory_lock,
            payer_adds=payer_adds,
            was_lock=before.mandatory_lock,
            was_payer_adds=before.payer_adds,
            previewed=previewed,
        )
        return saved

    # ---- the starter pack ------------------------------------------------------------

    async def starter_preview(self, tenant_id: UUID) -> list[tuple[str, str, str]]:
        """What applying the reviewed starter pack would add to every order's completion."""
        switches = await self.switches(tenant_id)
        kept = await self._type_settings(tenant_id)
        own = next((s for s in kept if s.order_type == ANY_TYPE and s.status == "done"), None)
        existing = {k: s for k, s, _ in (own.checks if own is not None else ())}
        return starter_changes(CATALOG, existing, switches)

    async def review_starter(self, tenant_id: UUID, by: UUID, *, apply: bool) -> Switches:
        """The organization's approver reviews the platform's starter pack. With `apply`, the
        recommended order checks not chosen yet are added for every order (as warnings), the
        mandatory ones as errors when the lock is on."""
        before = await self.switches(tenant_id)
        added = 0
        if apply:
            changes = await self.starter_preview(tenant_id)
            if changes:
                orders = self._need_orders()
                kept = await orders.settings(tenant_id)
                own = next(
                    (s for s in kept if s.order_type == ANY_TYPE and s.status == "done"), None
                )
                rows = [(k, s, tuple(kd)) for k, s, kd in (own.checks if own else ())]
                for _, key, severity in changes:
                    rows = _with(rows, key, severity, ())
                await orders.save(tenant_id, by, ANY_TYPE, "done", rows)
                added = len(changes)
        now = self._now()
        saved = replace(
            before,
            starter="reviewed",
            reviewed_by=by,
            reviewed_at=now,
            updated_at=now,
            updated_by=by,
            kept=True,
        )
        await self._store.save_switches(saved)
        await self._line(tenant_id, by, "starter_reviewed", applied=apply, added=added)
        await self._audit_entry(
            by, "rules.checks.starter_reviewed", str(tenant_id), applied=apply, added=added
        )
        return saved

    # ---- custom checks ---------------------------------------------------------------

    async def draft_custom(
        self, tenant_id: UUID, by: UUID, body: Mapping[str, Any], scope: Mapping[str, str]
    ) -> RuleSet:
        """A custom check from the building blocks, as a draft for the approver."""
        cleaned = clean_custom_check(body)
        made = await self._rules.draft(
            tenant_id,
            Actor.person(by),
            RULES_OWNER,
            CUSTOM_CHECK,
            {**dict(scope), "check": cleaned["key"]},
            cleaned,
            name=cleaned["label"],
            note="written in the Check Studio",
        )
        await self._line(tenant_id, by, "custom", cleaned["key"], rule_set_id=str(made.id))
        return made

    async def draft_from_words(
        self,
        tenant_id: UUID,
        by: UUID,
        words: str,
        scope: Mapping[str, str],
        *,
        writer: CheckWriter | None = None,
    ) -> WordsDraft:
        """A person's words turned into a draft custom check (wave 3): the writer proposes
        a body from the building blocks; it is checked against them like any other custom
        check, and only a body that fits is kept, as a draft for the approver. Nothing is
        run: a body is data, never code."""
        text = " ".join(words.split())
        if len(text) < 10:
            raise ValidationError("say in a sentence what the check should look for")
        if len(text) > 2000:
            raise ValidationError("say it in at most 2000 characters")
        chosen = writer or self._writer
        if chosen is None:
            raise ValidationError("writing a check from words is not set up here")
        proposed = dict(await chosen.write(text, FIELDS))
        proposed["description"] = f"{NEEDS_REVIEW}. Written from: {text}"[:1000]
        try:
            cleaned = clean_custom_check(proposed)
        except ValidationError as problem:
            return WordsDraft(None, proposed, problem.message, chosen.kind)
        made = await self.draft_custom(tenant_id, by, cleaned, scope)
        return WordsDraft(made, cleaned, "", chosen.kind)

    async def apply_template(
        self, tenant_id: UUID, by: UUID, key: str, scope: Mapping[str, str]
    ) -> TemplateApplied:
        """A product line's template: its starter custom checks written as drafts marked
        "needs your review" for the approver, and the catalog checks it suggests listed
        for a person to choose. Nothing applies until approved or chosen."""
        template = template_of(key)
        drafts: list[RuleSet] = []
        for body in template.custom:
            drafts.append(await self.draft_custom(tenant_id, by, body, scope))
        await self._line(
            tenant_id,
            by,
            "template",
            template=template.key,
            drafts=len(drafts),
            rule_set_ids=[str(d.id) for d in drafts],
        )
        return TemplateApplied(template.key, tuple(drafts), template.suggested)

    async def rule_fits(
        self, tenant_id: UUID, order_scope: OrderScope, day: date | None = None
    ) -> tuple[RuleApplies, ...]:
        """Every kind's rule sets that fit the scope, and what each overrode (wave 3:
        also for a scope with no order yet)."""
        return await self._rule_fits(tenant_id, order_scope, day or self._now().date())

    async def custom_fitting(
        self, tenant_id: UUID, order_scope: OrderScope, day: date | None = None
    ) -> tuple[RuleSet, ...]:
        """The approved custom checks whose scope fits, the most specific of each."""
        if not self._has_kind(RULES_OWNER, CUSTOM_CHECK):
            return ()
        current = await self._rules.current(
            tenant_id, RULES_OWNER, CUSTOM_CHECK, day or self._now().date()
        )
        best: dict[str, RuleSet] = {}
        for rule_set in current:
            if not _custom_fits(rule_set.scope, order_scope):
                continue
            key = rule_set.scope.get("check", "")
            found = best.get(key)
            if found is None or len(rule_set.scope) > len(found.scope):
                best[key] = rule_set
        return tuple(best.values())

    async def custom_run(
        self, tenant_id: UUID, order_id: UUID, sets: Sequence[RuleSet]
    ) -> tuple[CustomResult, ...]:
        """The given custom checks judged on the order now. Reads only."""
        if not sets:
            return ()
        facts = self._need_facts()
        known = (await facts.scope(tenant_id, order_id)).shared()
        values = await facts.values(tenant_id, order_id)
        return tuple(judge_custom(s.scope, s.body, known, values) for s in sets)

    async def clone_custom(
        self, tenant_id: UUID, by: UUID, rule_set_id: UUID, key: str, label: str
    ) -> RuleSet:
        found = await self._rules.existing(tenant_id, rule_set_id)
        if (found.owner, found.kind) != (RULES_OWNER, CUSTOM_CHECK):
            raise NotFoundError("that is not a custom check")
        body = dict(found.body) | {
            "key": key,
            "label": label or f"{found.body.get('label', '')} (copy)",
            "cloned_from": str(found.body.get("key", "")),
        }
        scope = {k: v for k, v in found.scope.items() if k != "check"}
        return await self.draft_custom(tenant_id, by, body, scope)

    async def _custom_results(
        self, tenant_id: UUID, order_scope: OrderScope, values: Mapping[str, Any], day: date
    ) -> tuple[CustomResult, ...]:
        """Each approved custom check whose scope fits the order, the most specific version
        of each check."""
        if not self._has_kind(RULES_OWNER, CUSTOM_CHECK):
            return ()
        current = await self._rules.current(tenant_id, RULES_OWNER, CUSTOM_CHECK, day)
        best: dict[str, RuleSet] = {}
        for rule_set in current:
            if not _custom_fits(rule_set.scope, order_scope):
                continue
            key = rule_set.scope.get("check", "")
            found = best.get(key)
            if found is None or len(rule_set.scope) > len(found.scope):
                best[key] = rule_set
        known = order_scope.shared()
        return tuple(judge_custom(s.scope, s.body, known, values) for s in best.values())

    async def custom_for_move(
        self, tenant_id: UUID, order_id: UUID, status: str | None
    ) -> tuple[CustomResult, ...]:
        """The approved custom checks that apply to the order, judged now: those that name
        `status` as the move they run on, or every one when `status` is None (for showing).
        Reads only."""
        facts = self._need_facts()
        day = self._now().date()
        order_scope = await facts.scope(tenant_id, order_id)
        if not self._has_kind(RULES_OWNER, CUSTOM_CHECK):
            return ()
        current = await self._rules.current(tenant_id, RULES_OWNER, CUSTOM_CHECK, day)
        wanted = [
            s
            for s in current
            if _custom_fits(s.scope, order_scope) and (status is None or runs_on(s.body) == status)
        ]
        if not wanted:
            return ()
        best: dict[str, RuleSet] = {}
        for rule_set in wanted:
            key = rule_set.scope.get("check", "")
            found = best.get(key)
            if found is None or len(rule_set.scope) > len(found.scope):
                best[key] = rule_set
        values = await facts.values(tenant_id, order_id)
        known = order_scope.shared()
        return tuple(judge_custom(s.scope, s.body, known, values) for s in best.values())

    # ---- an order --------------------------------------------------------------------

    async def stages(self, tenant_id: UUID, order_id: UUID) -> StageMap:
        return stage_map(await self._need_facts().stage_facts(tenant_id, order_id))

    async def _rule_fits(
        self, tenant_id: UUID, order_scope: OrderScope, day: date
    ) -> tuple[RuleApplies, ...]:
        found: list[RuleApplies] = []
        for kind in self._rules.kinds():
            if (kind.owner, kind.key) == (RULES_OWNER, CUSTOM_CHECK):
                continue
            sets = await self._rules.listed(tenant_id, kind.owner, kind.key)
            seen: set[str] = set()
            for lookup in lookups(order_scope):
                applies = fit_kind(kind, sets, lookup, day)
                mark = repr(sorted(applies.lookup.items()))
                if mark in seen:
                    continue
                seen.add(mark)
                if applies.chosen is not None or applies.expired:
                    found.append(applies)
        return tuple(found)

    async def effective(
        self, tenant_id: UUID, order_id: UUID, *, raise_conflicts: bool = True
    ) -> Effective:
        """Every check and rule that applies to the order, its source and what it overrode.
        Each conflict is raised once as a 'Needs you' item on the order."""
        facts = self._need_facts()
        order_scope = await facts.scope(tenant_id, order_id)
        switches = await self.switches(tenant_id)
        day = self._now().date()
        rows = effective_checks(
            await facts.config_lines(tenant_id, order_id),
            order_scope,
            mandatory_lock=switches.mandatory_lock,
        )
        rule_fits = await self._rule_fits(tenant_id, order_scope, day)
        custom = await self._custom_results(
            tenant_id, order_scope, await facts.values(tenant_id, order_id), day
        )
        found = conflicts(rows, rule_fits, order_scope)
        raised = 0
        if raise_conflicts and found and self._queue is not None:
            already = await self._queue.open_fingerprints(tenant_id, order_id)
            for conflict in found:
                if conflict.fingerprint in already:
                    continue
                await self._queue.raise_conflict(
                    tenant_id, order_id, conflict.fingerprint, conflict.summary
                )
                raised += 1
        return Effective(order_scope, switches, rows, rule_fits, custom, found, raised)

    async def simulate(self, tenant_id: UUID, order_id: UUID, rule_set_id: UUID) -> Simulation:
        """What a draft rule set would change for the order if it were approved today.
        Writes nothing, raises nothing and sends nothing."""
        facts = self._need_facts()
        draft = await self._rules.existing(tenant_id, rule_set_id)
        if draft.state != "draft":
            raise ConflictError("only a draft is simulated")
        order_scope = await facts.scope(tenant_id, order_id)
        day = self._now().date()
        if (draft.owner, draft.kind) == (RULES_OWNER, CUSTOM_CHECK):
            values = await facts.values(tenant_id, order_id)
            result = judge_custom(draft.scope, draft.body, order_scope.shared(), values)
            return Simulation(draft, None, None, result, _custom_fits(draft.scope, order_scope))
        kind = self._rules.kind(draft.owner, draft.kind)
        sets = await self._rules.listed(tenant_id, kind.owner, kind.key)
        as_approved = replace(draft, state="approved", effective_from=day)
        before: RuleApplies | None = None
        after: RuleApplies | None = None
        for lookup in lookups(order_scope):
            old = fit_kind(kind, sets, lookup, day)
            new = fit_kind(kind, [*sets, as_approved], lookup, day)
            if new.chosen != old.chosen or before is None:
                before, after = old, new
            if new.chosen != old.chosen:
                break
        changed = before is not None and after is not None and before.chosen != after.chosen
        return Simulation(draft, before, after, None, changed)


def _names_check(body: Mapping[str, Any], key: str) -> bool:
    statuses = cast(dict[str, Any], body.get("statuses") or {})
    return any(
        e.get("key") == key
        for entries in statuses.values()
        for e in cast(list[dict[str, Any]], entries or [])
    )


def _custom_fits(scope: Mapping[str, str], order: OrderScope) -> bool:
    for key, value in scope.items():
        if key == "payer_id" and value != order.payer_id:
            return False
        if key == "order_type" and value != order.order_type:
            return False
        if key == "hcpcs" and value not in order.hcpcs:
            return False
        # Wave 3: a plan, a contract or a branch the order is not of.
        if key == "plan_id" and value != order.plan_id:
            return False
        if key == "contract_id" and value != order.contract_id:
            return False
        if key == "branch_id" and value.lower() != order.branch_id.lower():
            return False
    # GF1: a shared key with another value does not fit; one not known for the order
    # fits, and the check then needs a person's review (`judge_custom`), never a pass.
    return shared_fit(scope, order.shared()) != "no"


def _with(
    rows: Sequence[tuple[str, str, tuple[str, ...]]],
    key: str,
    severity: str,
    kinds: Sequence[str],
) -> list[tuple[str, str, tuple[str, ...]]]:
    """The settings with one check set (or left out when off), the others kept in order."""
    kept_kinds = tuple(kinds) or next((kd for k, _, kd in rows if k == key), ())
    out: list[tuple[str, str, tuple[str, ...]]] = []
    placed = False
    for k, s, kd in rows:
        if k == key:
            placed = True
            if severity != "off":
                out.append((k, severity, kept_kinds))
        else:
            out.append((k, s, kd))
    if not placed and severity != "off":
        if key in NEEDS_KINDS and not kept_kinds:
            raise ValidationError("name the document kinds the order needs")
        out.append((key, severity, kept_kinds))
    return out
