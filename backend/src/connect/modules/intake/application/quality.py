"""Quality: accuracy per field, learning from corrections, audits at Automatic, the Shadow
comparison and sales opportunities.

The model proposes and code decides; here code also only proposes. A suggestion, a reader
hint, a rule draft, a warning about a team member and a "ready" mark each wait for a person.
The only thing that changes a client's live behaviour is a person approving it: an approved
reader hint is given to the readers, a rule draft is approved on the Rules screen, and a team
member is moved back to Suggest by a person's click.
"""

from __future__ import annotations

import secrets
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any, cast
from uuid import UUID

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.engine import Engine, words_from_json
from connect.modules.intake.application.learning import (
    LearningStore,
    hint_of,
    record,
)
from connect.modules.intake.application.ports import Files, Rules, Store
from connect.modules.intake.domain.case import Activity, Case, Choice, NeedsYou
from connect.modules.intake.domain.golden import TextLine, TextPage, anonymise, stored
from connect.modules.intake.domain.opportunities import (
    BY_KEY,
    FAMILIES,
    PatientFacts,
    SalesOpportunity,
    Verified,
    find,
    plain_code,
)
from connect.modules.intake.domain.orders import Order, OrderExtras
from connect.modules.intake.domain.oversight import (
    MEMBER_NAME,
    AuditResult,
    LabelSuggestion,
    MemberAudit,
    RuleSuggestion,
    ShadowRow,
    at_automatic,
    label_suggestions,
    member_audits,
    rule_suggestions,
    sampled,
    shadow_cases,
    shadow_report,
)
from connect.modules.intake.domain.quality import (
    AccuracyReport,
    LearningItem,
    QualitySettings,
    accuracy_of,
    audited,
    clean_quality,
    field_label,
    quality_json,
    quality_of,
)
from connect.modules.intake.domain.rules import RULES_OWNER
from connect.modules.intake.domain.workflow import TEAM, SubEmployee
from connect.modules.rules.domain.rules import Actor as RuleActor
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)
from connect.platform.common.ids import new_id
from connect.platform.common.time import utcnow

AUDIT_REASON = "audit_check"
AUDIT_WINDOW = timedelta(days=30)
"""Finished orders from this far back are considered for the audit sample."""
LEARN_WINDOW = timedelta(days=180)
"""Corrections from this far back count towards a suggestion."""
MAX_RANGE_DAYS = 366


def _administrator(actor: Actor) -> None:
    if not actor.administrator:
        raise PermissionDeniedError("only an owner or admin can change this")


@dataclass(frozen=True, slots=True)
class Suggestion:
    key: str
    kind: str
    """`label` (a reader hint) or `rule` (a draft of a rule set)."""
    text: str
    field: str
    count: int
    cases: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class AuditField:
    name: str
    label: str
    value: str


@dataclass(frozen=True, slots=True)
class AuditView:
    item_id: UUID
    case_id: UUID
    number: str
    state: str
    members: tuple[SubEmployee, ...]
    fields: tuple[AuditField, ...]
    activity: tuple[str, ...]
    """What the AI did on the order, from its activity, newest first."""


@dataclass(frozen=True, slots=True)
class WeekSummary:
    week: str
    data: Mapping[str, Any]
    created_at: datetime


class QualityDesk:
    def __init__(
        self,
        store: Store,
        learning: LearningStore,
        *,
        files: Files,
        rules: Rules | None = None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._learning = learning
        self._files = files
        self._rules = rules
        self._now = now

    async def _agent(self, tenant_id: UUID):
        agent = await self._store.agent(tenant_id)
        if agent is None:
            raise NotFoundError("Intake is not hired yet")
        return agent

    # ---- settings ----------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> QualitySettings:
        """The client's settings. The secret the audit sample is drawn with is made the
        first time and kept."""
        item = await self._learning.item_by_key(tenant_id, "settings", "quality")
        if item is not None and item.sealed.get("seed"):
            return replace(quality_of(item.data), seed=str(item.sealed["seed"]))
        settings = quality_of(item.data) if item is not None else QualitySettings()
        settings = replace(settings, seed=secrets.token_hex(16))
        await self._keep_settings(tenant_id, settings, item, None)
        return settings

    async def _keep_settings(
        self,
        tenant_id: UUID,
        settings: QualitySettings,
        item: LearningItem | None,
        by: UUID | None,
    ) -> None:
        now = self._now()
        data = quality_json(settings)
        seed = data.pop("seed")
        if item is None:
            await self._learning.add_item(
                LearningItem(
                    new_id(),
                    tenant_id,
                    "settings",
                    "quality",
                    "approved",
                    now,
                    now,
                    by=by,
                    data=data,
                    sealed={"seed": seed},
                )
            )
        else:
            await self._learning.save_item(
                replace(item, data=data, sealed={"seed": seed}, updated_at=now, by=by)
            )

    async def save_settings(
        self, tenant_id: UUID, actor: Actor, settings: QualitySettings
    ) -> QualitySettings:
        _administrator(actor)
        before = await self.settings(tenant_id)
        cleaned = clean_quality(
            replace(settings, seed=before.seed), (family.key for family in FAMILIES)
        )
        item = await self._learning.item_by_key(tenant_id, "settings", "quality")
        await self._keep_settings(tenant_id, cleaned, item, actor.user_id)
        return cleaned

    # ---- accuracy ----------------------------------------------------------------

    async def accuracy(self, tenant_id: UUID, since: datetime, until: datetime) -> AccuracyReport:
        if until <= since:
            raise ValidationError("the end of the period must be after its start")
        if until - since > timedelta(days=MAX_RANGE_DAYS):
            raise ValidationError(f"choose a period of at most {MAX_RANGE_DAYS} days")
        # Counted by the database, by field, document, method, level and source: a month of
        # checks at 1,000 faxes a day is about 48,000 (volume test, 1 December 2026).
        counts = await self._learning.check_counts(tenant_id, since=since, until=until)
        return accuracy_of(counts, since, until)

    # ---- suggestions from corrections ------------------------------------------------

    async def _candidates(
        self, tenant_id: UUID
    ) -> tuple[tuple[LabelSuggestion, ...], tuple[RuleSuggestion, ...]]:
        settings = await self.settings(tenant_id)
        now = self._now()
        checks = await self._learning.checks(
            tenant_id, since=now - LEARN_WINDOW, until=now + timedelta(seconds=1)
        )
        senders: dict[UUID, str] = {}
        for fax_id in {check.fax_id for check in checks if check.fax_id is not None}:
            fax = await self._store.get_fax(tenant_id, fax_id)
            if fax is not None:
                senders[fax_id] = fax.sender
        cases = await self._store.list_cases(tenant_id, limit=5000, since=now - LEARN_WINDOW)
        return (
            label_suggestions(checks, senders, settings.learn_after),
            rule_suggestions(cases, settings.learn_after),
        )

    async def _decided(self, tenant_id: UUID) -> set[str]:
        return {
            item.key
            for item in await self._learning.items(tenant_id, "suggestion", limit=5000)
            if item.state in ("approved", "dismissed")
        }

    async def suggestions(self, tenant_id: UUID) -> list[Suggestion]:
        """Recurring corrections a person has not decided yet. Worked out each time from
        the field checks and the rule marks; only a decision is kept."""
        labels, rules = await self._candidates(tenant_id)
        decided = await self._decided(tenant_id)
        found = [
            Suggestion(item.key, "label", item.text, item.field, item.count, item.cases)
            for item in labels
            if item.key not in decided
        ]
        found.extend(
            Suggestion(item.key, "rule", item.text, item.requirement, item.count, item.cases)
            for item in rules
            if item.key not in decided
        )
        return found

    async def approve_suggestion(self, tenant_id: UUID, actor: Actor, key: str) -> str:
        """A person approves one suggestion. A label becomes a reader hint for this
        client; a rule suggestion becomes a DRAFT of the rule set, which a person reviews
        and approves on the Rules screen. Nothing is approved for them."""
        _administrator(actor)
        labels, rules = await self._candidates(tenant_id)
        if key in await self._decided(tenant_id):
            raise ConflictError("this suggestion was already decided")
        now = self._now()
        label = next((item for item in labels if item.key == key), None)
        if label is not None:
            await self._learning.add_item(
                LearningItem(
                    new_id(),
                    tenant_id,
                    "reader_hint",
                    key,
                    "approved",
                    now,
                    now,
                    by=actor.user_id,
                    data={"field": label.field, "sender": label.sender, "count": label.count},
                    sealed={"label": label.label},
                )
            )
            done = (
                f"The readers now get a hint for faxes from {label.sender}: the "
                f"{field_label(label.field).lower()} is usually after '{label.label}'."
            )
        else:
            rule = next((item for item in rules if item.key == key), None)
            if rule is None:
                raise NotFoundError("that suggestion is no longer there")
            done = await self._draft_rule(tenant_id, actor, rule)
        await self._learning.add_item(
            LearningItem(
                new_id(),
                tenant_id,
                "suggestion",
                key,
                "approved",
                now,
                now,
                by=actor.user_id,
                data={"result": done},
            )
        )
        await self._say(tenant_id, None, "intake", f"A person approved a suggestion. {done}")
        return done

    async def _draft_rule(self, tenant_id: UUID, actor: Actor, rule: RuleSuggestion) -> str:
        if self._rules is None:
            raise ServiceUnavailableError("the rules are not connected here")
        if rule.rule_set_id is None:
            raise ValidationError(
                "Intake does not know which rule set judged this requirement. Change it on "
                "the Rules screen."
            )
        current = await self._rules.get(tenant_id, rule.rule_set_id)
        if current is None:
            raise NotFoundError("that rule set is no longer there")
        body = dict(current.body)
        note = (
            f"Drafted from corrections: {rule.text} Check the requirement '{rule.label}' "
            "before approving."
        )
        body["notice"] = note[:500]
        draft = await self._rules.draft(
            tenant_id,
            RuleActor.person(actor.user_id),
            RULES_OWNER,
            current.kind,
            dict(current.scope),
            body,
            name=current.name,
            note=note[:500],
        )
        return (
            f"A draft of '{current.name or rule.hcpcs}' was made (version {draft.version}). "
            "Review and approve it on the Rules screen."
        )

    async def dismiss_suggestion(
        self, tenant_id: UUID, actor: Actor, key: str, reason: str
    ) -> None:
        if key in await self._decided(tenant_id):
            raise ConflictError("this suggestion was already decided")
        now = self._now()
        await self._learning.add_item(
            LearningItem(
                new_id(),
                tenant_id,
                "suggestion",
                key,
                "dismissed",
                now,
                now,
                by=actor.user_id,
                sealed={"reason": reason.strip()[:500]},
            )
        )

    async def hints(self, tenant_id: UUID) -> list[LearningItem]:
        return [
            item
            for item in await self._learning.items(tenant_id, "reader_hint", state="approved")
            if hint_of(item) is not None
        ]

    async def remove_hint(self, tenant_id: UUID, actor: Actor, item_id: UUID) -> None:
        _administrator(actor)
        item = await self._learning.get_item(tenant_id, item_id)
        if item is None or item.kind != "reader_hint":
            raise NotFoundError("hint not found")
        await self._learning.save_item(
            replace(item, state="removed", updated_at=self._now(), by=actor.user_id)
        )

    # ---- golden cases ------------------------------------------------------------

    async def make_golden(self, tenant_id: UUID, actor: Actor, case_id: UUID) -> LearningItem:
        """Turn a corrected order into an anonymised test case: text only (see
        `domain/golden.py`). Refused when no field was corrected or the text cannot be made
        anonymous safely."""
        case = await self._store.get_case(tenant_id, case_id)
        if case is None:
            raise NotFoundError("case not found")
        if not any(item.source == "person" and item.changed for item in case.values):
            raise ValidationError("only an order with a corrected field becomes a test case")
        if await self._learning.item_by_key(tenant_id, "golden_case", str(case.id)) is not None:
            raise ConflictError("this order is already a test case")
        fax = await self._store.get_fax(tenant_id, case.fax_id)
        if fax is None:
            raise NotFoundError("fax not found")
        try:
            text = words_from_json(await self._files.get(key=f"{fax.file_key}.words.json"))
        except Exception as error:
            raise ValidationError("the words of this fax are not kept") from error
        pages = tuple(
            TextPage(
                page.number,
                tuple(
                    TextLine(
                        line.text,
                        (line.box.left, line.box.top, line.box.right, line.box.bottom),
                    )
                    for line in page.lines
                ),
            )
            for page in text.pages
            if any(page.number in document.pages for document in case.documents)
            or not case.documents
        )
        made = stored(anonymise(case, pages))
        now = self._now()
        item = LearningItem(
            new_id(),
            tenant_id,
            "golden_case",
            str(case.id),
            "approved",
            now,
            now,
            case_id=case.id,
            by=actor.user_id,
            data={"name": made["name"], "fields": len(made["expected"]), "text_only": True},
            sealed={"case": made},
        )
        await self._learning.add_item(item)
        return item

    async def golden(self, tenant_id: UUID) -> list[LearningItem]:
        return await self._learning.items(tenant_id, "golden_case", state="approved")

    async def remove_golden(self, tenant_id: UUID, actor: Actor, item_id: UUID) -> None:
        item = await self._learning.get_item(tenant_id, item_id)
        if item is None or item.kind != "golden_case":
            raise NotFoundError("test case not found")
        await self._learning.save_item(
            replace(item, state="removed", updated_at=self._now(), by=actor.user_id)
        )

    # ---- audits at Automatic -----------------------------------------------------

    async def sample_audits(self, tenant_id: UUID) -> int:
        """Draw this client's audit sample from finished orders done at Automatic. Each
        sampled order gets an "Audit" item for a person. Returns how many were raised."""
        agent = await self._store.agent(tenant_id)
        if agent is None:
            return 0
        settings = await self.settings(tenant_id)
        now = self._now()
        raised = 0
        for case in await self._store.list_cases(tenant_id, limit=5000, since=now - AUDIT_WINDOW):
            members = at_automatic(case, agent.settings)
            if not members or not sampled(case.id, settings.audit_percent, settings.seed):
                continue
            if await self._learning.item_by_key(tenant_id, "audit", str(case.id)) is not None:
                continue
            names = ", ".join(MEMBER_NAME[member] for member in members)
            item = NeedsYou(
                id=new_id(),
                tenant_id=tenant_id,
                case_id=case.id,
                reason=AUDIT_REASON,
                sub="intake",
                stage=case.stage,
                detail=(
                    f"Audit: check this finished order after the fact. Done at Automatic by "
                    f"{names}."
                )[:1000],
                choices=(Choice("checked", "Checked"),),
                created_at=now,
            )
            await self._store.add_item(item)
            await self._learning.add_item(
                LearningItem(
                    new_id(),
                    tenant_id,
                    "audit",
                    str(case.id),
                    "open",
                    now,
                    now,
                    case_id=case.id,
                    data={"members": list(members), "item_id": str(item.id)},
                )
            )
            raised += 1
        return raised

    async def _audit_of(self, tenant_id: UUID, item_id: UUID) -> tuple[NeedsYou, LearningItem]:
        item = await self._store.get_item(tenant_id, item_id)
        if item is None or item.reason != AUDIT_REASON:
            raise NotFoundError("audit not found")
        kept = await self._learning.item_by_key(tenant_id, "audit", str(item.case_id))
        if kept is None:
            raise NotFoundError("audit not found")
        return item, kept

    async def audit(self, tenant_id: UUID, item_id: UUID) -> AuditView:
        item, kept = await self._audit_of(tenant_id, item_id)
        case = await self._store.get_case(tenant_id, item.case_id)
        if case is None:
            raise NotFoundError("case not found")
        names = dict.fromkeys(value.name for value in case.values)
        fields = tuple(
            AuditField(name, field_label(name), ", ".join(case.all(name))) for name in names
        )
        lines = await self._store.activity(tenant_id, limit=50, case_id=case.id)
        return AuditView(
            item_id=item.id,
            case_id=case.id,
            number=case.number,
            state=kept.state,
            members=_members(kept),
            fields=fields,
            activity=tuple(line.text for line in lines),
        )

    async def record_audit(
        self,
        tenant_id: UUID,
        actor: Actor,
        item_id: UUID,
        *,
        wrong_fields: Sequence[str],
        wrong_members: Sequence[str],
        note: str = "",
    ) -> AuditView:
        """A person's audit: right, or wrong with which fields and which team members. The
        fields feed the accuracy numbers; the members feed their audited accuracy."""
        item, kept = await self._audit_of(tenant_id, item_id)
        if kept.state != "open" or item.state != "open":
            raise ConflictError("this audit was already recorded")
        case = await self._store.get_case(tenant_id, item.case_id)
        if case is None:
            raise NotFoundError("case not found")
        members = _members(kept)
        known_fields = {value.name for value in case.values}
        bad_fields = [name for name in wrong_fields if name not in known_fields]
        if bad_fields:
            raise ValidationError(f"{bad_fields[0]} is not a field on this order")
        bad_members = [name for name in wrong_members if name not in members]
        if bad_members:
            raise ValidationError(f"{bad_members[0]} did not work on this order at Automatic")
        now = self._now()
        await record(
            self._learning,
            self._store,
            self._files,
            case,
            audited(case, wrong_fields),
            source="audit",
            by=actor.user_id,
            now=now,
        )
        right = not wrong_fields and not wrong_members
        await self._learning.save_item(
            replace(
                kept,
                state="done",
                updated_at=now,
                by=actor.user_id,
                data={
                    **kept.data,
                    "right": right,
                    "wrong_fields": list(dict.fromkeys(wrong_fields)),
                    "wrong_members": list(dict.fromkeys(wrong_members)),
                },
                sealed={"note": note.strip()[:1000]} if note.strip() else {},
            )
        )
        await self._store.save_item(
            replace(
                item,
                state="resolved",
                resolved_at=now,
                resolved_by=actor.user_id,
                resolution="right" if right else "wrong",
            )
        )
        await self._say(
            tenant_id,
            case.id,
            "intake",
            "A person audited the order: "
            + ("everything was right." if right else "something was wrong."),
        )
        return await self.audit(tenant_id, item_id)

    async def _results(self, tenant_id: UUID) -> list[AuditResult]:
        found: list[AuditResult] = []
        for item in await self._learning.items(tenant_id, "audit", state="done", limit=5000):
            if item.case_id is None:
                continue
            found.append(
                AuditResult(
                    item.case_id,
                    _members(item),
                    _members(item, "wrong_members"),
                    tuple(str(name) for name in cast(list[Any], item.data.get("wrong_fields", []))),
                )
            )
        return found

    async def team(self, tenant_id: UUID) -> tuple[MemberAudit, ...]:
        agent = await self._agent(tenant_id)
        settings = await self.settings(tenant_id)
        return member_audits(await self._results(tenant_id), agent.settings, settings.audit_floor)

    async def move_back(
        self, tenant_id: UUID, actor: Actor, member: str
    ) -> tuple[MemberAudit, ...]:
        """A person moves a team member from Automatic back to Suggest. Never done by code."""
        _administrator(actor)
        known: dict[str, SubEmployee] = {item.key: item.key for item in TEAM}
        key = known.get(member)
        if key is None:
            raise ValidationError(f"unknown team member: {member}")
        agent = await self._agent(tenant_id)
        if agent.settings.level(key) != "automatic":
            raise ConflictError(f"{MEMBER_NAME[key]} is not at Automatic")
        autonomy = {**agent.settings.autonomy, key: "suggest"}
        await self._store.save_agent(
            replace(agent, settings=replace(agent.settings, autonomy=autonomy))
        )
        await self._say(
            tenant_id,
            None,
            key,
            f"A person moved {MEMBER_NAME[key]} back to Suggest after its audits.",
        )
        return await self.team(tenant_id)

    # ---- the Shadow comparison ---------------------------------------------------

    async def shadow(self, tenant_id: UUID, days: int = 90) -> tuple[ShadowRow, ...]:
        if not 1 <= days <= 365:
            raise ValidationError("days must be between 1 and 365")
        agent = await self._agent(tenant_id)
        cases = await self._store.list_cases(
            tenant_id, limit=5000, since=self._now() - timedelta(days=days)
        )
        activity = await self._store.activity(tenant_id, limit=20000)
        return shadow_report(cases, shadow_cases(cases, activity), agent.settings)

    # ---- the weekly summary ------------------------------------------------------

    async def summarise_week(self, tenant_id: UUID) -> WeekSummary:
        """This week's accuracy against last week's, the open suggestions and audits, and
        the team members with a warning. Kept to show on screen; nothing is sent."""
        now = self._now()
        week = (now - timedelta(days=now.weekday())).date().isoformat()
        this = await self.accuracy(tenant_id, now - timedelta(days=7), now)
        last = await self.accuracy(tenant_id, now - timedelta(days=14), now - timedelta(days=7))
        before = {row.key: row for row in last.by_field}
        changes: list[dict[str, Any]] = []
        for row in this.by_field:
            old = before.get(row.key)
            if old is None or row.percent is None or old.percent is None:
                continue
            if abs(row.percent - old.percent) >= 1:
                changes.append(
                    {
                        "field": row.label,
                        "from": old.percent,
                        "to": row.percent,
                        "checked": row.checked,
                    }
                )
        open_audits = len(await self._learning.items(tenant_id, "audit", state="open"))
        warned = [m.name for m in await self.team(tenant_id) if m.warning]
        data: dict[str, Any] = {
            "checked": this.overall.checked,
            "accuracy": this.overall.percent,
            "last_week_accuracy": last.overall.percent,
            "changes": changes,
            "open_suggestions": len(await self.suggestions(tenant_id)),
            "open_audits": open_audits,
            "warnings": warned,
        }
        existing = await self._learning.item_by_key(tenant_id, "summary", week)
        if existing is None:
            await self._learning.add_item(
                LearningItem(new_id(), tenant_id, "summary", week, "done", now, now, data=data)
            )
        else:
            await self._learning.save_item(replace(existing, data=data, updated_at=now))
        return WeekSummary(week, data, now)

    async def summaries(self, tenant_id: UUID, limit: int = 8) -> list[WeekSummary]:
        return [
            WeekSummary(item.key, item.data, item.updated_at)
            for item in await self._learning.items(tenant_id, "summary", limit=limit)
        ]

    async def _say(
        self, tenant_id: UUID, case_id: UUID | None, sub: SubEmployee, text: str
    ) -> None:
        await self._store.add_activity(
            Activity(new_id(), tenant_id, case_id, self._now(), sub, "info", text[:500])
        )


def _members(item: LearningItem, key: str = "members") -> tuple[SubEmployee, ...]:
    known: dict[str, SubEmployee] = {member.key: member.key for member in TEAM}
    return tuple(
        known[str(name)] for name in cast(list[Any], item.data.get(key, [])) if str(name) in known
    )


# ---- sales opportunities -------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class OpportunityList:
    found: tuple[SalesOpportunity, ...]
    patients: int
    total: int
    """Before the filters."""


class OpportunityDesk:
    def __init__(
        self,
        store: Store,
        learning: LearningStore,
        engine: Engine,
        quality: QualityDesk,
        *,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._store = store
        self._learning = learning
        self._engine = engine
        self._quality = quality
        self._now = now

    async def _facts(self, tenant_id: UUID) -> list[PatientFacts]:
        cases = await self._store.list_cases(tenant_id, limit=5000)
        newest: dict[UUID, Case] = {}
        coverage: dict[UUID, Case] = {}
        for case in cases:  # Newest first.
            if case.patient_id is None:
                continue
            newest.setdefault(case.patient_id, case)
            if case.coverage is not None:
                coverage.setdefault(case.patient_id, case)
        payers = {payer.payer_id: payer.name for payer in await self._engine.payers.all(tenant_id)}
        found: list[PatientFacts] = []
        for patient_id in list(newest)[:1000]:
            orders = [
                order
                for order in await self._store.orders_of(tenant_id, patient_id)
                if order.state != "cancelled"
            ]
            if not orders:
                continue
            diagnoses = [
                code for order in orders for item in order.items for code in item.diagnoses
            ]
            for case in cases:
                if case.patient_id == patient_id:
                    diagnoses.extend(
                        value.value
                        for value in case.values
                        if value.name == "icd10_codes" and value.confidence in ("high", "confirmed")
                    )
            checked = coverage.get(patient_id)
            verified: Verified = "not_checked"
            payer_id = newest[patient_id].payer_id or next(
                (order.payer_id for order in orders if order.payer_id), ""
            )
            if checked is not None and checked.coverage is not None:
                payer_id = checked.coverage.payer_id or payer_id
                verified = (
                    "active"
                    if checked.coverage.active and checked.coverage.covered is not False
                    else "inactive"
                )
            patient = await self._engine.patients.get(tenant_id, patient_id)
            name = (
                f"{patient.details.first_name} {patient.details.last_name}".strip()
                if patient is not None
                else ""
            )
            found.append(
                PatientFacts(
                    patient_id=patient_id,
                    name=name,
                    diagnoses=tuple(dict.fromkeys(plain_code(code) for code in diagnoses)),
                    ordered=frozenset(item.hcpcs for order in orders for item in order.items),
                    case_id=newest[patient_id].id,
                    payer_id=payer_id,
                    payer_name=payers.get(payer_id, ""),
                    verified=verified,
                )
            )
        return found

    async def list(
        self, tenant_id: UUID, *, family: str = "", diagnosis: str = "", payer: str = ""
    ) -> OpportunityList:
        settings = await self._quality.settings(tenant_id)
        decided = {
            item.key
            for item in await self._learning.items(tenant_id, "opportunity", limit=10000)
            if item.state in ("dismissed", "done")
        }
        everything = find(await self._facts(tenant_id), off=settings.families_off, decided=decided)
        wanted = plain_code(diagnosis)
        shown = tuple(
            item
            for item in everything
            if (not family or item.family == family)
            and (not wanted or plain_code(item.diagnosis).startswith(wanted))
            and (not payer or item.payer_id == payer)
        )
        return OpportunityList(shown, len({item.patient_id for item in shown}), len(everything))

    async def _one(self, tenant_id: UUID, key: str) -> SalesOpportunity:
        found = next((item for item in (await self.list(tenant_id)).found if item.key == key), None)
        if found is None:
            raise NotFoundError("that opportunity is no longer there")
        return found

    async def dismiss(self, tenant_id: UUID, actor: Actor, key: str, reason: str) -> None:
        if not reason.strip():
            raise ValidationError("say why the opportunity is dismissed")
        found = await self._one(tenant_id, key)
        now = self._now()
        await self._learning.add_item(
            LearningItem(
                new_id(),
                tenant_id,
                "opportunity",
                key,
                "dismissed",
                now,
                now,
                case_id=found.case_id,
                by=actor.user_id,
                data={"family": found.family},
                sealed={"reason": reason.strip()[:500]},
            )
        )

    async def start(self, tenant_id: UUID, actor: Actor, key: str) -> Order:
        """A person starts an order from an opportunity: an empty open order for the
        patient, for a person to complete. No item is added and nobody is contacted."""
        found = await self._one(tenant_id, key)
        family = BY_KEY[found.family]
        now = self._now()
        order = Order(
            id=new_id(),
            tenant_id=tenant_id,
            patient_id=found.patient_id,
            number=await self._store.next_number(tenant_id, "ORD"),
            items=(),
            state="open",
            new_setup=True,
            created_at=now,
            payer_id=found.payer_id,
            extras=OrderExtras(
                type_reason=(
                    f"Started by a person from a sales opportunity for {family.name.lower()} "
                    f"(policy {family.policy_id}). Add the items and check the policy."
                ),
                type_by="person",
            ),
        )
        await self._store.add_order(order)
        await self._learning.add_item(
            LearningItem(
                new_id(),
                tenant_id,
                "opportunity",
                key,
                "done",
                now,
                now,
                case_id=found.case_id,
                by=actor.user_id,
                data={"family": found.family, "order_id": str(order.id)},
            )
        )
        await self._store.add_activity(
            Activity(
                new_id(),
                tenant_id,
                found.case_id,
                now,
                "opportunity_finder",
                "info",
                f"A person started order {order.number} from a sales opportunity.",
            )
        )
        return order
