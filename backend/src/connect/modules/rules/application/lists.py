"""The list checks, the payer prescription rules switch and the diagnosis mapping drafts
(wave 3, master prompt v4 7).

- The list checks (`domain/lists.py`) read the knowledge library's published WOPD, prior
  authorization and competitive bidding lists. Each is off until a person sets it to
  information or warning; it never blocks. Its level is kept with the Studio's levels.
- The payer prescription rules (`domain/rx.py`) are rule sets approved like any other; Intake
  reads them only when the organization's switch `rx_payer_rules` is on. Switching it on
  needs the preview (what each approved rule set changes, and Intake's open cases for those
  payers) and is written to the audit log and the Studio's history.
- The diagnosis mapping (`domain/dx_mapping.py`) is drafted from the published policy
  articles for the item codes a person names; a draft is approved in the rule set flow.

Who may do it is decided by the route.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID, uuid4

from connect.modules.rules.application.check_ports import LevelStore, StudioStore
from connect.modules.rules.application.list_ports import (
    FeatureSwitches,
    OpenCases,
    PublishedList,
    PublishedLists,
    SwitchState,
)
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.domain.custom import OWNER
from connect.modules.rules.domain.dx_mapping import DIAGNOSIS_MAPPING, clean_hcpcs, draft_body
from connect.modules.rules.domain.lists import LIST_BY_KEY, LIST_CHECKS, ListCheck
from connect.modules.rules.domain.rules import Actor, RuleSet
from connect.modules.rules.domain.rx import (
    RX_KEY_LABELS,
    RX_REQUIREMENTS,
    RX_SWITCH,
    differences,
    levels_of,
)
from connect.modules.rules.domain.studio import StudioLine, check_level, level_of
from connect.platform.audit import AuditLog, AuditRecord
from connect.platform.common.errors import ConflictError, ServiceUnavailableError, ValidationError
from connect.platform.common.time import utcnow


@dataclass(frozen=True, slots=True)
class ListCheckRow:
    check: ListCheck
    level: str
    published: PublishedList | None
    needs_review: bool = True
    """The content needs the organization's DME billing or compliance reviewer."""


@dataclass(frozen=True, slots=True)
class RxChange:
    item: str
    label: str
    before: str
    after: str


@dataclass(frozen=True, slots=True)
class RxSetPreview:
    rule_set_id: UUID
    name: str
    payer_id: str
    plan_id: str
    changes: tuple[RxChange, ...]
    open_cases: int


@dataclass(frozen=True, slots=True)
class RxPreview:
    switch: SwitchState
    sets: tuple[RxSetPreview, ...]

    @property
    def open_cases(self) -> int:
        """Intake's open cases whose payer has an approved rule set (each payer once)."""
        seen: dict[str, int] = {}
        for s in self.sets:
            seen[s.payer_id] = s.open_cases
        return sum(seen.values())


@dataclass(frozen=True, slots=True)
class Drafted:
    hcpcs: str
    rule_set_id: UUID | None
    groups: int
    codes: int
    unchanged: bool = False


@dataclass(frozen=True, slots=True)
class Extraction:
    drafted: tuple[Drafted, ...]
    nothing: tuple[str, ...]
    """Item codes no published article names an ICD-10 code for."""


class ListRulesService:
    def __init__(
        self,
        rules: RuleService,
        *,
        levels: LevelStore,
        studio: StudioStore,
        switches: FeatureSwitches,
        lists: PublishedLists | None = None,
        cases: OpenCases | None = None,
        audit: AuditLog | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
    ) -> None:
        self._rules = rules
        self._levels = levels
        self._studio = studio
        self._switches = switches
        self._lists = lists
        self._cases = cases
        self._audit = audit
        self._now = now
        self._new_id = new_id

    async def _line(self, tenant_id: UUID, by: UUID, action: Any, key: str, **detail: Any) -> None:
        await self._studio.add_line(
            StudioLine(
                id=self._new_id(),
                tenant_id=tenant_id,
                at=self._now(),
                action=action,
                check_key=key,
                by_user=by,
                detail=detail,
            )
        )

    async def _audit_entry(self, by: UUID, action: str, target: str, **detail: Any) -> None:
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

    # ---- the list checks -------------------------------------------------------------

    async def list_checks(self, tenant_id: UUID) -> list[ListCheckRow]:
        kept = await self._levels.levels(tenant_id)
        rows: list[ListCheckRow] = []
        for check in LIST_CHECKS:
            published = await self._lists.published(check.source) if self._lists else None
            rows.append(ListCheckRow(check, level_of(check.key, kept), published))
        return rows

    async def set_list_check(self, tenant_id: UUID, by: UUID, key: str, level: str) -> ListCheckRow:
        check = LIST_BY_KEY.get(key.strip())
        if check is None:
            raise ValidationError("that is not a list check")
        value = check_level(check.key, level.strip())
        await self._levels.save_level(tenant_id, check.key, value, by, self._now())
        await self._line(tenant_id, by, "set", check.key, scope="every order", severity=value)
        await self._audit_entry(by, "rules.checks.list_check_set", check.key, level=value)
        return next(r for r in await self.list_checks(tenant_id) if r.check.key == check.key)

    # ---- the payer prescription rules ------------------------------------------------

    async def rx_switch(self, tenant_id: UUID) -> SwitchState:
        return await self._switches.get(tenant_id, RX_SWITCH)

    async def _rx_sets(self, tenant_id: UUID) -> list[RuleSet]:
        return await self._rules.current(tenant_id, OWNER, RX_REQUIREMENTS)

    async def rx_preview(self, tenant_id: UUID) -> RxPreview:
        """What switching the payer prescription rules on would change. Reads only."""
        open_cases = await self._cases.open_by_payer(tenant_id) if self._cases else {}
        sets: list[RxSetPreview] = []
        for rule_set in await self._rx_sets(tenant_id):
            payer = rule_set.scope.get("payer_id", "")
            sets.append(
                RxSetPreview(
                    rule_set_id=rule_set.id,
                    name=rule_set.name,
                    payer_id=payer,
                    plan_id=rule_set.scope.get("plan_id", ""),
                    changes=tuple(
                        RxChange(k, RX_KEY_LABELS[k], before, after)
                        for k, before, after in differences(rule_set.body)
                    ),
                    open_cases=open_cases.get(payer, 0),
                )
            )
        return RxPreview(await self.rx_switch(tenant_id), tuple(sets))

    async def set_rx_switch(
        self, tenant_id: UUID, by: UUID, *, on: bool, previewed: int | None
    ) -> SwitchState:
        """Switching on needs the preview's count of open cases, so a person saw it."""
        before = await self.rx_switch(tenant_id)
        if on and not before.on:
            if previewed is None:
                raise ValidationError("look at the preview first")
            if (await self.rx_preview(tenant_id)).open_cases != previewed:
                raise ConflictError("the open cases changed since the preview: look at it again")
        await self._switches.save(tenant_id, RX_SWITCH, on, by, self._now())
        await self._line(tenant_id, by, "switched", RX_SWITCH, on=on, was=before.on)
        await self._audit_entry(
            by,
            "rules.checks.rx_payer_rules_switched",
            str(tenant_id),
            on=on,
            was=before.on,
            previewed=previewed,
        )
        return await self.rx_switch(tenant_id)

    async def rx_levels(
        self, tenant_id: UUID, payer_id: str, plan_id: str = "", day: date | None = None
    ) -> dict[str, str] | None:
        """Each prescription item's level for the payer (and plan), or None: the switch is
        off or no approved rule set fits, and the fixed checklist applies."""
        if not payer_id or not (await self.rx_switch(tenant_id)).on:
            return None
        found = await self._rules.resolve(
            tenant_id, OWNER, RX_REQUIREMENTS, {"payer_id": payer_id, "plan_id": plan_id}, day
        )
        return levels_of(found.body) if found is not None else None

    # ---- the diagnosis mapping ---------------------------------------------------------

    async def mappings(self, tenant_id: UUID) -> list[RuleSet]:
        found, _ = await self._rules.page(tenant_id, owner=OWNER, kind=DIAGNOSIS_MAPPING, limit=200)
        return found

    async def extract_mappings(self, tenant_id: UUID, by: UUID, hcpcs: Sequence[str]) -> Extraction:
        """Draft a mapping for each item code from the published policy articles. Never
        approves; a draft the same as the newest one for the code is not made again."""
        codes = clean_hcpcs(hcpcs)
        if self._lists is None:
            raise ServiceUnavailableError("the knowledge library is not connected here")
        articles = await self._lists.articles(codes)
        if articles is None:
            raise ConflictError("no policy article release is published in the library yet")
        drafted: list[Drafted] = []
        nothing: list[str] = []
        existing: dict[str, RuleSet] = {}
        for kept in await self.mappings(tenant_id):
            key = kept.scope.get("hcpcs", "")
            if key not in existing or kept.version > existing[key].version:
                existing[key] = kept
        for code in codes:
            body = draft_body(code, articles)
            if body is None:
                nothing.append(code)
                continue
            groups = len(body["groups"])
            count = sum(len(g["icd10"]) for g in body["groups"])
            newest = existing.get(code)
            if newest is not None and newest.state == "draft" and dict(newest.body) == body:
                drafted.append(Drafted(code, newest.id, groups, count, unchanged=True))
                continue
            made = await self._rules.draft(
                tenant_id,
                Actor.person(by),
                OWNER,
                DIAGNOSIS_MAPPING,
                {"hcpcs": code},
                body,
                name=f"Diagnosis codes for {code} (from policy articles)",
                note="Drafted from the published Medicare policy articles: needs your review.",
            )
            drafted.append(Drafted(code, made.id, groups, count))
        return Extraction(tuple(drafted), tuple(nothing))
