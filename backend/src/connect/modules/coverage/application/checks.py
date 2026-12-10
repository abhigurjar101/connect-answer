"""Eligibility checks: asking a payer whether a person is covered, through the one provider
port, and deciding by code what the answer means.

`request` takes the person (a contact, a policy, or loose member details), the payer, the
service types and the day of service, and the provider NPI (from the branch's billing
identity when not given). The same member, payer, service types and day asked within the
freshness window reuse the stored check unless forced. The request is checked against the
payer's requirements before anything is sent: what is missing is said exactly, and the
check waits for the details. Otherwise it is queued.

`advance` moves one check on within the call budget: send it, look again while the payer
works on it (every couple of seconds, then less often), and keep the final answer. A
communication error or the payer's maintenance is tried again later with growing waits, up
to the organization's tries; then a person checks by hand. A rejected request is never sent
again unchanged. When no provider call may be made now (the platform's per-second or daily
budget, or the organization's daily cap) the check waits: nothing is dropped.

The final answer is normalised, scored, and decided by code against the organization's
threshold: clear answers are used by themselves, unclear ones raise a "Needs you" item with
the reasons and what to check. The change since the last answer is listed, other plans
found are put in a proposed order for a person to confirm, and the patient's share of the
order is estimated by billing.

Every check, answer, decision and move is kept. Logs carry ids, the payer's id, states and
counts; never a name, birth date or member id.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time, timedelta
from typing import Literal
from uuid import UUID, uuid4

import structlog

from connect.integrations.ports import (
    CoverageAsk,
    CoverageReply,
    EligibilitySource,
    NotConnected,
    OutsideSystemError,
    OverBudget,
)
from connect.modules.coverage.application.catalogue import load_rules
from connect.modules.coverage.application.check_ports import (
    Batch,
    BatchSort,
    CataloguePayer,
    CheckSort,
    CheckStore,
    ContactCorrections,
    LineEstimator,
    NeedsYou,
    OrderLines,
    OrderNotes,
    PayerCatalogue,
    PeopleNames,
    PersonDetails,
    ProviderIdentity,
    ShareEstimates,
    ShareSummary,
    UpcomingWork,
    UsageRow,
)
from connect.modules.coverage.application.ports import PayerStore, PolicyStore, ResultStore
from connect.modules.coverage.application.verification import (
    VerificationNoteView,
    checked_by,
    clean_text,
    marked,
    name_of,
    note_target,
    too_long,
    view_of,
    why_not_saved,
)
from connect.modules.coverage.domain.answer import (
    MANUAL,
    Amount,
    NormalisedAnswer,
    Traced,
)
from connect.modules.coverage.domain.checks import (
    BUDGET_WAIT,
    MANUAL_HOWS,
    MAX_POLLS,
    SENDABLE,
    Check,
    CheckMove,
    CheckState,
    Decision,
    EligibilitySettings,
    LinePick,
    ManualCheck,
    ManualHow,
    MemberAsk,
    Missing,
    Reason,
    Requirements,
    check_material,
    clean_service_types,
    clean_settings,
    current_picks,
    decide,
    default_requirements,
    differences,
    identifier_key,
    may_move,
    member_material,
    moved,
    next_poll,
    next_retry,
    propose_order,
    validate_request,
)
from connect.modules.coverage.domain.document import CoverageDocument, document_of
from connect.modules.coverage.domain.eligibility import EligibilityResult
from connect.modules.coverage.domain.facts import FactValue, facts_of
from connect.modules.coverage.domain.policies import SELF, Policy
from connect.modules.coverage.domain.summary import summary_of
from connect.modules.coverage.domain.verdict import (
    EstimateAnswer,
    OrderLine,
    Suggestion,
    Verdict,
    VerdictInput,
    estimate_asks,
    manual_verdict,
    read_verdict,
    scored,
    service_types_for,
    with_estimates,
)
from connect.modules.coverage.domain.verification_note import (
    MAX_TEXT,
    check_marker,
    edited_line,
    verification_note,
)
from connect.platform.common.errors import (
    ConflictError,
    IntegrationNotConfigured,
    NotFoundError,
    ValidationError,
)
from connect.platform.common.time import utcnow

log = structlog.get_logger(__name__)

NOT_CONNECTED = "Eligibility is not connected yet"


class EligibilityNotConnected(IntegrationNotConfigured):
    """No eligibility provider is connected. Its code lets a screen tell it apart."""

    code = "eligibility_not_connected"


INTAKE_CASE = "intake_case"
MAX_PAGE = 200
MAX_BATCH = 500
RUN_ROUNDS = 12
RUN_DEADLINE = timedelta(seconds=40)
INLINE_POLLS = 3
INLINE_WAIT_SECONDS = 5.0
CATALOGUE_RULES_DAYS = 7
RULES_RETRY = timedelta(minutes=5)
"""How long a check waits when the provider could not give a payer's rules."""

# The kinds of "Needs you" item a check raises, most important first.
ITEM_MISSING = "eligibility_missing_details"
ITEM_MANUAL = "eligibility_manual_check"
ITEM_REJECTED = "eligibility_rejected"
ITEM_UNCLEAR = "eligibility_unclear"
ITEM_CHANGED = "eligibility_changed"
ITEM_COORDINATION = "eligibility_coordination"


@dataclass(frozen=True, slots=True)
class CheckAsk:
    """What a check is asked for. A policy fills the payer, the member id, the group and
    the subscriber; a contact fills the name, birth date and gender. Values given here win
    over both."""

    payer_id: str = ""
    contact_id: UUID | None = None
    policy_id: UUID | None = None
    member: MemberAsk = field(default_factory=MemberAsk)
    service_types: tuple[str, ...] = ()
    service_date: date | None = None
    provider_npi: str = ""
    branch_id: UUID | None = None
    order_id: UUID | None = None
    asked_for_type: str = ""
    asked_for_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class Requested:
    check: Check
    reused: bool = False
    """True when a fresh stored check of the same request was given back."""


@dataclass(frozen=True, slots=True)
class BatchRow:
    index: int
    check: Check | None = None
    reused: bool = False
    error: str = ""


@dataclass(frozen=True, slots=True)
class ManualValues:
    how: ManualHow
    checked_on: date
    active: bool
    spoke_to: str = ""
    reference: str = ""
    plan_name: str = ""
    copay_cents: int | None = None
    coinsurance_percent: float | None = None
    deductible_remaining_cents: int | None = None
    out_of_pocket_remaining_cents: int | None = None
    authorization_required: bool | None = None
    note: str = ""


@dataclass(frozen=True, slots=True)
class UsageReport:
    rows: tuple[UsageRow, ...]
    calls_today: int
    daily_cap: int


@dataclass(frozen=True, slots=True)
class PayerRequirements:
    payer_id: str
    source_payer_id: str
    requirements: Requirements
    listed: CataloguePayer | None


def _clean_words(text: str, most: int) -> str:
    return " ".join(text.split())[:most]


class EligibilityChecks:
    def __init__(
        self,
        store: CheckStore,
        payers: PayerStore,
        policies: PolicyStore,
        results: ResultStore,
        *,
        source: EligibilitySource | None,
        catalogue: PayerCatalogue | None = None,
        queue: NeedsYou | None = None,
        shares: ShareEstimates | None = None,
        people: PersonDetails | None = None,
        provider: ProviderIdentity | None = None,
        upcoming: UpcomingWork | None = None,
        lines: OrderLines | None = None,
        estimator: LineEstimator | None = None,
        corrections: ContactCorrections | None = None,
        notes: OrderNotes | None = None,
        names: PeopleNames | None = None,
        now: Callable[[], datetime] = utcnow,
        new_id: Callable[[], UUID] = uuid4,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._store = store
        self._payers = payers
        self._policies = policies
        self._results = results
        self._source = source
        self._catalogue = catalogue
        self._queue = queue
        self._shares = shares
        self._people = people
        self._provider = provider
        self._upcoming = upcoming
        self._lines = lines
        self._estimator = estimator
        self._corrections = corrections
        self._notes = notes
        self._names = names
        self._now = now
        self._new_id = new_id
        self._sleep = sleep

    @property
    def connected(self) -> bool:
        return self._source is not None and self._source.configured

    def _need_source(self) -> EligibilitySource:
        if self._source is None or not self._source.configured:
            raise EligibilityNotConnected(NOT_CONNECTED)
        return self._source

    # ---- settings and usage --------------------------------------------------------------

    async def settings(self, tenant_id: UUID) -> EligibilitySettings:
        return await self._store.settings(tenant_id) or EligibilitySettings(tenant_id=tenant_id)

    async def save_settings(
        self, tenant_id: UUID, by: UUID, settings: EligibilitySettings
    ) -> EligibilitySettings:
        cleaned = clean_settings(
            replace(settings, tenant_id=tenant_id, updated_at=self._now(), updated_by=by)
        )
        await self._store.save_settings(cleaned)
        return cleaned

    async def usage(self, tenant_id: UUID, since: date, until: date) -> UsageReport:
        if until < since or (until - since).days > 366:
            raise ValidationError("ask for at most a year of usage, the end after the start")
        rows = await self._store.usage(tenant_id, since, until)
        settings = await self.settings(tenant_id)
        today = self._now().date()
        return UsageReport(
            rows=tuple(rows),
            calls_today=await self._store.calls_on(tenant_id, today),
            daily_cap=settings.daily_cap,
        )

    async def _count(self, check: Check, kind: str, outcome: str, n: int) -> None:
        if n <= 0:
            return
        await self._store.count(
            check.tenant_id,
            self._now().date(),
            check.source_payer_id,
            "check_started" if kind == "check_started" else "provider_call",
            outcome,
            n,
        )

    # ---- the payer catalogue -------------------------------------------------------------

    async def catalogue(
        self, *, q: str = "", limit: int = 50, offset: int = 0
    ) -> tuple[list[CataloguePayer], int]:
        if self._catalogue is None or self._source is None:
            return [], 0
        return await self._catalogue.page(
            self._source.name, q=q, limit=max(1, min(limit, MAX_PAGE)), offset=max(0, offset)
        )

    async def requirements(self, tenant_id: UUID, payer_id: str) -> PayerRequirements:
        """A client's payer's requirements, by the provider's id it is mapped to."""
        payer = await self._payers.get(tenant_id, payer_id.strip())
        if payer is None:
            raise NotFoundError("that payer is not in your payers")
        source_payer = payer.source_payer_id
        listed: CataloguePayer | None = None
        rules: Requirements | None = None
        if self._catalogue is not None and self._source is not None:
            listed = await self._catalogue.payer(self._source.name, source_payer)
            rules = await self._catalogue.rules(self._source.name, source_payer)
            if rules is None:
                await self._catalogue.want(self._source.name, source_payer, self._now())
        return PayerRequirements(
            payer_id=payer.payer_id,
            source_payer_id=source_payer,
            requirements=rules or default_requirements(source_payer),
            listed=listed,
        )

    # ---- asking --------------------------------------------------------------------------

    async def _order_policy(self, tenant_id: UUID, contact_id: UUID, day: date) -> Policy | None:
        """The order's policy: the contact's primary policy in force on the day of service,
        else the first in force."""
        found = await self._in_force(tenant_id, contact_id, day)
        found.sort(key=lambda p: (p.level != "P", p.level, p.created_at))
        return found[0] if found else None

    async def _filled(self, tenant_id: UUID, ask: CheckAsk) -> tuple[CheckAsk, Policy | None]:
        """The ask with what the policy and the contact know filled in."""
        policy: Policy | None = None
        member = ask.member
        payer_id = ask.payer_id.strip()
        contact_id = ask.contact_id
        if ask.policy_id is not None:
            policy = await self._policies.get(tenant_id, ask.policy_id)
            if policy is None or policy.tenant_id != tenant_id:
                raise NotFoundError("that policy is not in your records")
            if contact_id is not None and contact_id != policy.contact_id:
                raise ValidationError("the policy is not this person's")
            contact_id = policy.contact_id
            payer_id = payer_id or policy.payer_id
            subscriber = policy.subscriber
            not_self = policy.relationship != SELF
            member = replace(
                member,
                member_id=member.member_id or policy.member_id,
                group_number=member.group_number or policy.group_number,
                subscriber_member_id=member.subscriber_member_id
                or (policy.member_id if not_self else ""),
                subscriber_first_name=member.subscriber_first_name
                or (subscriber.first_name if not_self else ""),
                subscriber_last_name=member.subscriber_last_name
                or (subscriber.last_name if not_self else ""),
                subscriber_birth_date=member.subscriber_birth_date
                or (subscriber.dob if not_self else ""),
                subscriber_relationship=member.subscriber_relationship
                or (policy.relationship if not_self else ""),
            )
        if ask.order_id is not None and self._people is not None:
            owner = await self._people.order_contact(tenant_id, ask.order_id)
            if owner is None:
                raise NotFoundError("that order is not in your records")
            if contact_id is not None and owner != contact_id:
                raise ValidationError("the order is not this person's")
            contact_id = owner
            if ask.policy_id is None and not payer_id:
                policy = await self._order_policy(
                    tenant_id, owner, ask.service_date or self._now().date()
                )
                if policy is not None:
                    return await self._filled(tenant_id, replace(ask, policy_id=policy.id))
        if contact_id is not None and self._people is not None:
            person = await self._people.identity(tenant_id, contact_id)
            if person is None:
                raise NotFoundError("that person is not in your contacts")
            member = replace(
                member,
                first_name=member.first_name or person.first_name,
                last_name=member.last_name or person.last_name,
                birth_date=member.birth_date or person.birth_date,
                gender=member.gender or person.gender,
            )
        if not payer_id:
            raise ValidationError("name the payer or the policy")
        return (
            replace(
                ask,
                payer_id=payer_id,
                contact_id=contact_id,
                member=member,
                policy_id=policy.id if policy is not None else ask.policy_id,
            ),
            policy,
        )

    async def request(
        self,
        tenant_id: UUID,
        by: UUID | None,
        ask: CheckAsk,
        *,
        reason: Reason = "asked",
        force: bool = False,
        raise_items: bool = True,
        batch_id: UUID | None = None,
    ) -> Requested:
        source = self._need_source()
        settings = await self.settings(tenant_id)
        ask, _policy = await self._filled(tenant_id, ask)
        payer = await self._payers.get(tenant_id, ask.payer_id)
        if payer is None:
            raise NotFoundError("that payer is not in your payers")
        if not payer.offered_at(ask.branch_id):
            raise ValidationError(f"{payer.name} is not used at that branch")
        now = self._now()
        wanted = ask.service_types
        if not wanted and ask.order_id is not None and self._lines is not None:
            # The job decides: the plan's type and the equipment types of the order's items.
            wanted = service_types_for(
                await self._lines.lines(tenant_id, ask.order_id), settings.rules()
            )
        service_types = clean_service_types(wanted or settings.service_types)
        service_date = ask.service_date or now.date()
        if abs((service_date - now.date()).days) > 400:
            raise ValidationError("the date of service is more than a year away")
        npi, provider_name = ask.provider_npi.strip(), ""
        if self._provider is not None and (not npi or ask.branch_id is not None):
            found = await self._provider.billing(tenant_id, ask.branch_id)
            if found is None and ask.branch_id is not None:
                raise NotFoundError("that branch is not one of yours, or it has no NPI")
            if found is not None:
                npi = npi or found.npi
                provider_name = found.name
        identity = payer.eligibility_identity
        if identity.given and not ask.provider_npi.strip():
            # This payer knows the client by another identity than the branch's.
            npi = identity.npi or npi
            provider_name = identity.name or provider_name
        material = check_material(
            payer.source_payer_id, ask.member.member_id, service_types, service_date
        )
        if not force:
            fresh = await self._store.fresh(
                tenant_id, material, now - timedelta(hours=settings.freshness_hours)
            )
            if fresh is not None:
                return Requested(fresh, reused=True)
        check = Check(
            id=self._new_id(),
            tenant_id=tenant_id,
            state="requested",
            payer_id=payer.payer_id,
            source_payer_id=payer.source_payer_id,
            source=source.name,
            service_types=service_types,
            service_date=service_date,
            requested_at=now,
            updated_at=now,
            member=ask.member,
            provider_npi=npi,
            provider_name=provider_name,
            contact_id=ask.contact_id,
            policy_id=ask.policy_id,
            order_id=ask.order_id,
            branch_id=ask.branch_id,
            batch_id=batch_id,
            asked_for_type=ask.asked_for_type,
            asked_for_id=ask.asked_for_id,
            reason=reason,
            requested_by=by,
            forced=force,
        )
        await self._store.add(check, self._move(check, None, by, f"asked: {reason}"))
        await self._count(check, "check_started", "started", 1)
        log.info(
            "eligibility.requested",
            check_id=str(check.id),
            payer_id=check.source_payer_id,
            reason=reason,
        )
        return Requested(await self._validated(check, by, raise_items=raise_items))

    def _fields(self, check: Check, extra: Mapping[str, str] | None = None) -> dict[str, str]:
        fields = check.member.fields()
        for name, value in (
            ("provider_npi", check.provider_npi),
            ("provider_name", check.provider_name),
            ("service_date", check.service_date.isoformat()),
            *(extra or {}).items(),
        ):
            if value:
                fields[name] = value
        return fields

    async def _asked_for(self, check: Check, rules: Requirements | None) -> dict[str, str]:
        """The provider tax id and the submitter id, only when the payer's rules name them:
        the tax id from the branch's billing identity, the submitter id from the settings.
        Never kept on the check."""
        names = {f.name for f in rules.fields} if rules is not None else set[str]()
        found: dict[str, str] = {}
        if "provider_tax_id" in names:
            payer = await self._payers.get(check.tenant_id, check.payer_id)
            if payer is not None and payer.eligibility_identity.tax_id:
                found["provider_tax_id"] = payer.eligibility_identity.tax_id
            elif self._provider is not None:
                billing = await self._provider.billing(check.tenant_id, check.branch_id)
                if billing is not None and billing.tax_id:
                    found["provider_tax_id"] = billing.tax_id
        if "submitter_id" in names:
            submitter = (await self.settings(check.tenant_id)).submitter_id
            if submitter:
                found["submitter_id"] = submitter
        return found

    async def _rules(self, check: Check) -> Requirements | None:
        if self._catalogue is None:
            return None
        return await self._catalogue.rules(check.source, check.source_payer_id)

    async def _validated(self, check: Check, by: UUID | None, *, raise_items: bool) -> Check:
        """Queue the check, or say exactly what is missing, or send it to a person when the
        provider cannot ask this payer."""
        listed: CataloguePayer | None = None
        rules: Requirements | None = None
        if self._catalogue is not None:
            listed = await self._catalogue.payer(check.source, check.source_payer_id)
            rules = await self._catalogue.rules(check.source, check.source_payer_id)
            if rules is None:
                # Recorded even when the payer list has never been fetched, so its rules are.
                await self._catalogue.want(check.source, check.source_payer_id, self._now())
        # A payer the provider says it does not reach goes to a person. One missing from the
        # catalogue is still sent: the catalogue may be behind, and the provider says no.
        if listed is not None and listed.eligibility is False:
            why = "The eligibility provider does not reach this payer."
            return await self._to_person(check, by, why, raise_items=raise_items)
        missing = validate_request(
            self._fields(check, await self._asked_for(check, rules)),
            check.service_types,
            rules or default_requirements(check.source_payer_id),
        )
        if any(m.why == "unsupported" for m in missing):
            return await self._to_person(
                check,
                by,
                f"{'; '.join(m.words() for m in missing if m.why == 'unsupported')}.",
                raise_items=raise_items,
                missing=missing,
            )
        if missing:
            waiting = replace(
                moved(check, "waiting_for_details", self._now()),
                missing=missing,
                note=_clean_words("; ".join(m.words() for m in missing), 500),
            )
            if raise_items:
                waiting = await self._raise(
                    waiting,
                    ITEM_MISSING,
                    "Eligibility check waits for details: " + ", ".join(m.label for m in missing),
                    {"missing": [{"field": m.field, "why": m.why} for m in missing]},
                )
            await self._store.save(waiting, self._move(waiting, check.state, by, waiting.note))
            return waiting
        queued = replace(
            moved(check, "queued", self._now()),
            missing=(),
            next_try_at=self._now(),
            note="",
        )
        await self._store.save(queued, self._move(queued, check.state, by, "ready to send"))
        return queued

    async def _to_person(
        self,
        check: Check,
        by: UUID | None,
        why: str,
        *,
        raise_items: bool,
        missing: tuple[Missing, ...] = (),
    ) -> Check:
        if check.state != "needs_person" and not may_move(check.state, "needs_person"):
            return check
        found = replace(
            moved(check, "needs_person", self._now()),
            decision="manual_needed",
            missing=missing or check.missing,
            next_try_at=None,
            note=_clean_words(why, 500),
        )
        if raise_items:
            found = await self._raise(
                found,
                ITEM_MANUAL,
                f"Check eligibility by hand: {why}"[:500],
                {"why": why[:500], "payer_id": check.payer_id},
                severity="high",
            )
        await self._store.save(found, self._move(found, check.state, by, found.note))
        log.info("eligibility.needs_person", check_id=str(check.id), payer_id=check.source_payer_id)
        return found

    def _move(
        self, check: Check, before: CheckState | None, by: UUID | None, why: str
    ) -> CheckMove:
        return CheckMove(
            id=self._new_id(),
            tenant_id=check.tenant_id,
            check_id=check.id,
            at=self._now(),
            to_state=check.state,
            from_state=before,
            by=by,
            why=_clean_words(why, 500),
        )

    async def _raise(
        self,
        check: Check,
        kind: str,
        summary: str,
        details: Mapping[str, object],
        *,
        severity: str = "normal",
    ) -> Check:
        if self._queue is None:
            return check
        if check.work_item_id is not None:
            await self._queue.settle(
                check.tenant_id,
                check.work_item_id,
                resolved=False,
                words="Replaced by a newer item.",
            )
        item = await self._queue.raise_item(
            check.tenant_id,
            check.id,
            kind=kind,
            summary=summary[:500],
            details={"check_id": str(check.id), **details},
            severity=severity,
        )
        return replace(check, work_item_id=item)

    async def _settle(self, check: Check, *, resolved: bool, words: str) -> Check:
        if self._queue is not None and check.work_item_id is not None:
            await self._queue.settle(
                check.tenant_id, check.work_item_id, resolved=resolved, words=words[:500]
            )
        return replace(check, work_item_id=None)

    # ---- moving a check on ---------------------------------------------------------------

    async def _ask(self, check: Check) -> CoverageAsk:
        return CoverageAsk(
            payer_id=check.source_payer_id,
            fields=self._fields(check, await self._asked_for(check, await self._rules(check))),
            service_types=check.service_types,
            key=str(check.id),
        )

    async def _rules_first(self, check: Check, *, raise_items: bool) -> Check | None:
        """A payer's rules are fetched before its first check goes out, so a check is never
        sent with the default rules and no submitter id. None when they are loaded (or the
        provider has none for this payer) and the check may be sent; otherwise the check as
        it stays: queued and waiting for the budget or for the provider to answer, or, once
        the rules are in and the check needs more, waiting for details. The payer is also
        recorded as wanted, so the scheduled refresh keeps them. The fetch is the platform's
        own catalogue call, taken from the same call budget, and is not the organization's."""
        if self._catalogue is None or self._source is None:
            return None
        name = self._source.name
        listed = await self._catalogue.payer(name, check.source_payer_id)
        if listed is not None and listed.rules_at is not None:
            return None
        if await self._catalogue.rules(name, check.source_payer_id) is not None:
            return None
        now = self._now()
        await self._catalogue.want(name, check.source_payer_id, now)
        listed = await self._catalogue.payer(name, check.source_payer_id)
        try:
            await load_rules(
                self._source,
                self._catalogue,
                listed.payer_id if listed else check.source_payer_id,
                now,
            )
        except OverBudget:
            return await self._rules_wait(check, BUDGET_WAIT, "it waits for the budget")
        except OutsideSystemError as error:
            log.info(
                "eligibility.rules_unreached",
                check_id=str(check.id),
                payer_id=check.source_payer_id,
                error=type(error).__name__,
            )
            return await self._rules_wait(check, RULES_RETRY, "it is tried again later")
        rules = await self._catalogue.rules(name, check.source_payer_id)
        if rules is None:
            return None
        missing = validate_request(
            self._fields(check, await self._asked_for(check, rules)), check.service_types, rules
        )
        if not missing:
            return None
        # The payer's own rules ask for what the check lacks: say exactly what, as at the ask.
        revalidated = await self._validated(check, None, raise_items=raise_items)
        return None if revalidated.state == "queued" else revalidated

    async def _rules_wait(self, check: Check, wait: timedelta, why: str) -> Check:
        waiting = replace(
            check,
            next_try_at=self._now() + wait,
            updated_at=self._now(),
            note=f"The payer's rules are not loaded yet; {why}.",
        )
        await self._store.save(waiting)
        return waiting

    async def advance(self, tenant_id: UUID, check_id: UUID, *, raise_items: bool = True) -> Check:
        """One step for one check, when its time has come and calls may be made."""
        check = await self._store.lock(tenant_id, check_id)
        if check is None:
            found = await self._store.get(tenant_id, check_id)
            if found is None:
                raise NotFoundError("that eligibility check is not in your records")
            return found
        now = self._now()
        if check.state not in SENDABLE or (check.next_try_at and check.next_try_at > now):
            return check
        settings = await self.settings(tenant_id)
        if await self._store.calls_on(tenant_id, now.date()) >= settings.daily_cap:
            tomorrow = datetime.combine(now.date() + timedelta(days=1), time(0, 5), tzinfo=UTC)
            waiting = replace(
                check,
                next_try_at=tomorrow,
                updated_at=now,
                note="The organization's daily eligibility calls are used; it is sent tomorrow.",
            )
            await self._store.save(waiting)
            return waiting
        source = self._need_source()
        if check.state != "in_progress":
            held = await self._rules_first(check, raise_items=raise_items)
            if held is not None:
                return held
        ask = await self._ask(check)
        if (
            check.state == "in_progress"
            and check.provider_expires_at is not None
            and now >= check.provider_expires_at
        ):
            # The provider dropped its copy: ask anew rather than poll a reference it forgot.
            check = replace(check, reference="", polls=0, provider_expires_at=None)
        try:
            if check.state == "in_progress" and check.reference:
                reply = await source.poll(check.reference, ask)
            else:
                reply = await source.start(ask)
        except OverBudget as over:
            await self._count(check, "provider_call", "over_budget", over.calls)
            waiting = replace(
                check,
                calls=check.calls + over.calls,
                next_try_at=now + BUDGET_WAIT,
                updated_at=now,
                note="No eligibility call may be made now; it waits for the budget.",
            )
            await self._store.save(waiting)
            return waiting
        except NotConnected:
            raise
        except OutsideSystemError as error:
            log.info(
                "eligibility.unreached",
                check_id=str(check.id),
                payer_id=check.source_payer_id,
                error=type(error).__name__,
            )
            reply = CoverageReply("communication_error")
        return await self._apply(check, reply, settings, raise_items=raise_items)

    async def _apply(
        self,
        check: Check,
        reply: CoverageReply,
        settings: EligibilitySettings,
        *,
        raise_items: bool,
    ) -> Check:
        now = self._now()
        await self._count(check, "provider_call", reply.state, reply.calls)
        before = check.state
        check = replace(
            check,
            calls=check.calls + reply.calls,
            reference=reply.reference or check.reference,
            status_code=reply.status_code or check.status_code,
            simulated=check.simulated or reply.simulated,
            raw=reply.raw or check.raw,
            provider_expires_at=reply.expires or check.provider_expires_at,
            updated_at=now,
        )
        log.info(
            "eligibility.reply",
            check_id=str(check.id),
            payer_id=check.source_payer_id,
            state=reply.state,
            status_code=reply.status_code,
            calls=reply.calls,
        )
        if reply.state == "in_progress":
            polls = check.polls + 1
            if polls <= MAX_POLLS:
                found = replace(
                    moved(check, "in_progress", now),
                    polls=polls,
                    next_try_at=now + next_poll(polls, reply.eta, now),
                    note="",
                )
                await self._store.save(
                    found,
                    self._move(found, before, None, "the payer is answering")
                    if before != "in_progress"
                    else None,
                )
                return found
            reply = replace(reply, state="payer_error")
        if reply.state == "complete":
            document = document_of(reply.document) or CoverageDocument(reference=reply.reference)
            return await self._complete(
                check, before, None, settings, raise_items=raise_items, document=document
            )
        if reply.state == "rejected":
            problems = tuple(f"{p.field or 'request'}:{p.code}".rstrip(":") for p in reply.problems)
            fields = ", ".join(p.field for p in reply.problems if p.field) or "the request"
            who = "The payer" if reply.rejected_by == "payer" else "The provider"
            found = replace(
                moved(check, "rejected", now),
                problems=problems,
                next_try_at=None,
                note=f"{who} rejected the request ({fields}). It is not sent again unchanged.",
            )
            if raise_items:
                found = await self._raise(
                    found,
                    ITEM_REJECTED,
                    f"Eligibility request rejected: {fields}. Correct it and try again, "
                    "or check by hand.",
                    {"problems": list(problems), "by": reply.rejected_by},
                    severity="high",
                )
            await self._store.save(found, self._move(found, before, None, found.note))
            return found
        attempts = check.attempts + 1
        maintenance = reply.state == "maintenance"
        if attempts >= settings.max_attempts:
            why = (
                f"The payer could not be reached after {attempts} tries"
                f"{' (maintenance)' if maintenance else ''}."
            )
            return await self._to_person(
                replace(check, attempts=attempts), None, why, raise_items=raise_items
            )
        found = replace(
            moved(check, "payer_error", now),
            attempts=attempts,
            polls=0,
            reference="" if before == "in_progress" else check.reference,
            next_try_at=now + next_retry(attempts, maintenance=maintenance),
            note="The payer is down for maintenance; tried again later."
            if maintenance
            else "The payer could not be reached; tried again later.",
        )
        await self._store.save(found, self._move(found, before, None, found.note))
        return found

    async def _verdict(
        self, check: Check, document: CoverageDocument, settings: EligibilitySettings
    ) -> Verdict:
        """The business answers, the estimate by billing's rule, and the score."""
        lines: tuple[OrderLine, ...] = ()
        if check.order_id is not None and self._lines is not None:
            lines = tuple(await self._lines.lines(check.tenant_id, check.order_id))
        payer = await self._payers.get(check.tenant_id, check.payer_id)
        verdict = read_verdict(
            VerdictInput(
                document=document,
                service_date=check.service_date,
                service_types=check.service_types,
                sent=check.member.fields(),
                asked_payer_id=check.source_payer_id,
                asked_payer_name=payer.name if payer else check.payer_id,
                lines=lines,
                rules=settings.rules(),
                picks=current_picks(check.line_picks),
            )
        )
        computed: list[tuple[Literal["in", "out", "any"], EstimateAnswer | None, dict[str, str]]]
        computed = []
        for ask, why in estimate_asks(verdict):
            answer: EstimateAnswer | None = None
            if ask is not None and self._estimator is not None:
                try:
                    answer = await self._estimator.estimate(
                        check.tenant_id, check.payer_id, check.service_date, ask
                    )
                except (ValidationError, NotFoundError) as error:
                    why = {**why, **{line.key: error.message[:200] for line in ask.lines}}
            elif ask is not None:
                why = {**why, **{line.key: "No estimate is wired here." for line in ask.lines}}
            network = ask.network if ask is not None else _network_of(verdict, len(computed))
            computed.append((network, answer, why))
        if computed:
            verdict = with_estimates(verdict, computed)
        return scored(verdict, fresh=True)

    async def _complete(
        self,
        check: Check,
        before: CheckState,
        answer: NormalisedAnswer | None,
        settings: EligibilitySettings,
        *,
        raise_items: bool,
        by: UUID | None = None,
        decision: Decision | None = None,
        manual: ManualCheck | None = None,
        document: CoverageDocument | None = None,
        verdict: Verdict | None = None,
    ) -> Check:
        now = self._now()
        if document is not None:
            verdict = await self._verdict(check, document, settings)
            answer = summary_of(document, verdict, check.member.fields(), check.service_types)
        assert answer is not None
        if verdict is None:
            verdict = scored(
                manual_verdict(
                    answer.coverage == "active",
                    answer.authorization_required.value if answer.authorization_required else None,
                    check.service_date,
                ),
                fresh=True,
            )
        score = verdict.score
        reasons = verdict.reasons
        decided = decision or decide(answer, verdict, settings.threshold)
        previous = await self._store.previous(
            check.tenant_id,
            member_material(check.source_payer_id, check.member.member_id),
            now,
            check.id,
        )
        changed = (
            differences(previous.answer, answer)
            if previous is not None and previous.answer is not None
            else ()
        )
        proposal = propose_order(verdict) if document is not None else None
        result_id = check.result_id
        if check.asked_for_type != INTAKE_CASE:
            # Intake keeps its own result for its case, as before.
            result_id = await self._keep_result(check, answer, manual)
        found = replace(
            moved(check, "complete", now),
            answer=answer,
            result_id=result_id,
            confidence=score,
            reasons=reasons,
            decision=decided,
            previous_check_id=previous.id if previous else None,
            differences=changed,
            proposal=proposal,
            manual=manual,
            completed_at=now,
            next_try_at=None,
            note="",
            document=document,
            verdict=verdict,
        )
        found = await self._estimate_share(found)
        if raise_items:
            found = await self._raise_for_answer(found)
        elif found.work_item_id is not None and decided in ("clear", "manual"):
            found = await self._settle(found, resolved=True, words="The check has an answer.")
        await self._store.save(
            found,
            self._move(
                found,
                before,
                by,
                f"{'recorded by hand' if manual else 'answered'}: {decided}, confidence {score}"
                if score is not None
                else f"{'recorded by hand' if manual else 'answered'}: {decided}",
            ),
        )
        log.info(
            "eligibility.complete",
            check_id=str(found.id),
            payer_id=found.source_payer_id,
            decision=decided,
            confidence=score,
            differences=len(changed),
        )
        if proposal is not None and settings.check_other_policy and found.contact_id:
            await self._check_other_policy(found, raise_items=raise_items)
        return found

    async def _keep_result(
        self, check: Check, answer: NormalisedAnswer, manual: ManualCheck | None
    ) -> UUID:
        result = EligibilityResult(
            id=self._new_id(),
            tenant_id=check.tenant_id,
            payer_id=check.payer_id,
            checked_at=self._now(),
            source=("phone" if manual.how == "phone" else "manual") if manual else "payer",
            status="active" if answer.coverage == "active" else "inactive",
            contact_id=check.contact_id,
            policy_id=check.policy_id,
            asked_for_type="coverage_eligibility_check",
            asked_for_id=check.id,
            check_id=check.id,
            covered=answer.dme_covered.value if answer.dme_covered else None,
            in_network=answer.in_network.value if answer.in_network else None,
            copay_cents=answer.copay_cents.value if answer.copay_cents else None,
            coinsurance_percent=answer.coinsurance_percent.value
            if answer.coinsurance_percent
            else None,
            deductible_remaining_cents=answer.remaining_cents("deductible"),
            out_of_pocket_remaining_cents=answer.remaining_cents("out_of_pocket"),
            plan_name=answer.plan_name.value[:200] if answer.plan_name else "",
            reference=(manual.reference if manual else answer.reference)[:80],
            raw="" if manual else check.raw,
            recorded_by=manual.by if manual else None,
            recorded_at=manual.at if manual else None,
            spoke_to=manual.spoke_to if manual else "",
            call_reference=manual.reference if manual and manual.how == "phone" else "",
            call_date=manual.checked_on.isoformat() if manual and manual.how == "phone" else "",
        )
        await self._results.add(result)
        return result.id

    async def _estimate_share(self, check: Check) -> Check:
        if (
            self._shares is None
            or check.order_id is None
            or check.contact_id is None
            or check.result_id is None
            or check.answer is None
            or check.answer.coverage != "active"
        ):
            return check
        try:
            summary = await self._shares.estimate(
                check.tenant_id,
                contact_id=check.contact_id,
                order_id=check.order_id,
                result_id=check.result_id,
                policy_id=check.policy_id,
            )
        except (ValidationError, NotFoundError) as error:
            return replace(check, note=_clean_words(f"No share estimate: {error.message}", 500))
        return replace(check, share_estimate_id=summary.estimate_id)

    async def _raise_for_answer(self, check: Check) -> Check:
        """One "Needs you" item for what a person must look at, most important first."""
        parts: list[str] = []
        kind = ""
        if check.proposal is not None:
            kind = ITEM_COORDINATION
            parts.append(
                "Another plan was found. Confirm the order the plans pay in: "
                + ", ".join(f"{o.position}. {o.payer}" for o in check.proposal.order)
                + "."
            )
        if check.differences:
            kind = kind or ITEM_CHANGED
            parts.append(
                "Changed since the last answer: "
                + ", ".join(d.code.replace("_", " ") for d in check.differences)
                + "."
            )
        if check.decision == "unclear":
            kind = kind or ITEM_UNCLEAR
            wanted = check.verdict.what_to_check if check.verdict else ()
            parts.append(
                "Check: "
                + (" ".join(wanted) or " ".join(r.words for r in check.reasons if not r.passed))
            )
        if not kind:
            if check.work_item_id is not None:
                return await self._settle(check, resolved=True, words="The check has an answer.")
            return check
        return await self._raise(
            check,
            kind,
            " ".join(parts),
            {
                "reasons": [r.code for r in check.reasons if not r.passed],
                "differences": [d.code for d in check.differences],
                "coordination": check.proposal is not None,
                "what_to_check": list(check.verdict.what_to_check if check.verdict else ()),
                "phone": check.verdict.phone if check.verdict else "",
            },
            severity="high" if check.differences or check.proposal else "normal",
        )

    async def _check_other_policy(self, check: Check, *, raise_items: bool) -> None:
        """When the other plan found is a policy the person has, check it too."""
        assert check.contact_id is not None and check.proposal is not None
        wanted = {o.payer_id.upper() for o in check.proposal.order if o.payer_id}
        wanted.discard(check.source_payer_id.upper())
        if not wanted:
            return
        payers = {p.payer_id: p for p in await self._payers.all(check.tenant_id)}
        for policy in await self._policies.of_contact(check.tenant_id, check.contact_id):
            payer = payers.get(policy.payer_id)
            if policy.id == check.policy_id or payer is None:
                continue
            if payer.source_payer_id.upper() in wanted and policy.in_force(check.service_date):
                try:
                    await self.request(
                        check.tenant_id,
                        None,
                        CheckAsk(
                            policy_id=policy.id,
                            service_types=check.service_types,
                            service_date=check.service_date,
                            branch_id=check.branch_id,
                            order_id=check.order_id,
                        ),
                        reason="other_policy",
                        raise_items=raise_items,
                    )
                except (ValidationError, NotFoundError) as error:
                    log.info(
                        "eligibility.other_policy_skipped",
                        check_id=str(check.id),
                        error=type(error).__name__,
                    )

    # ---- running checks ------------------------------------------------------------------

    async def check_now(
        self,
        tenant_id: UUID,
        by: UUID | None,
        ask: CheckAsk,
        *,
        reason: Reason = "asked",
        force: bool = False,
        raise_items: bool = True,
        polls: int = INLINE_POLLS,
    ) -> Requested:
        """Ask, and send at once with a few looks: the answer when the payer is quick,
        else the check stays queued or in progress for the runner."""
        asked = await self.request(
            tenant_id, by, ask, reason=reason, force=force, raise_items=raise_items
        )
        check = asked.check
        for _ in range(polls + 1):
            if check.state not in SENDABLE:
                break
            if check.next_try_at is not None:
                wait = (check.next_try_at - self._now()).total_seconds()
                if wait > INLINE_WAIT_SECONDS:
                    break
                if wait > 0:
                    await self._sleep(wait)
            check = await self.advance(tenant_id, check.id, raise_items=raise_items)
        return Requested(check, reused=asked.reused)

    async def run_due(
        self,
        tenant_id: UUID,
        *,
        limit: int = 50,
        checkpoint: Callable[[], Awaitable[None]] | None = None,
    ) -> int:
        """Move on every check whose time came, within the budget. Looks again at checks
        in progress for a short while. Each step is kept at once (`checkpoint`), so a
        provider call made is never made again because a later step failed. Counts the
        steps taken."""
        if not self.connected:
            return 0
        started = self._now()
        steps = 0
        for _ in range(RUN_ROUNDS):
            due = await self._store.due(tenant_id, self._now(), limit)
            for check_id in due:
                try:
                    await self.advance(tenant_id, check_id)
                except NotConnected:
                    return steps
                if checkpoint is not None:
                    await checkpoint()
                steps += 1
            soonest = await self._store.soonest(tenant_id)
            if soonest is None:
                break
            wait = (soonest - self._now()).total_seconds()
            if self._now() - started + timedelta(seconds=max(wait, 0)) > RUN_DEADLINE:
                break
            if wait > 0:
                await self._sleep(wait)
        return steps

    # ---- a person's actions --------------------------------------------------------------

    async def get(self, tenant_id: UUID, check_id: UUID) -> Check:
        found = await self._store.get(tenant_id, check_id)
        if found is None or found.tenant_id != tenant_id:
            raise NotFoundError("that eligibility check is not in your records")
        return found

    async def share(self, tenant_id: UUID, check: Check) -> ShareSummary | None:
        """The patient's share estimated for the check's order, when there is one."""
        if self._shares is None or check.share_estimate_id is None:
            return None
        return await self._shares.get(tenant_id, check.share_estimate_id)

    async def history(self, tenant_id: UUID, check_id: UUID) -> list[CheckMove]:
        await self.get(tenant_id, check_id)
        return await self._store.moves(tenant_id, check_id)

    async def page(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        member_id: str = "",
        states: Sequence[CheckState] = (),
        payer_id: str = "",
        contact_id: UUID | None = None,
        policy_id: UUID | None = None,
        batch_id: UUID | None = None,
        order_id: UUID | None = None,
        decisions: Sequence[Decision] = (),
        since: datetime | None = None,
        until: datetime | None = None,
        service_from: date | None = None,
        service_to: date | None = None,
        sort: CheckSort = "-requested_at",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Check], int]:
        return await self._store.page(
            tenant_id,
            q=q.strip()[:80],
            member_key=identifier_key(member_id),
            states=states,
            payer_id=payer_id.strip(),
            contact_id=contact_id,
            policy_id=policy_id,
            batch_id=batch_id,
            order_id=order_id,
            decisions=decisions,
            since=since,
            until=until,
            service_from=service_from,
            service_to=service_to,
            sort=sort,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )

    async def known_on(self, tenant_id: UUID, policy_id: UUID, day: date) -> Check | None:
        """What was known about the policy's coverage at the end of that day."""
        until = datetime.combine(day + timedelta(days=1), time(0), tzinfo=UTC)
        return await self._store.known_on(tenant_id, policy_id, until)

    async def current(
        self, tenant_id: UUID, policy_id: UUID, *, service_date: date | None = None
    ) -> Requested:
        """The policy's answer for something that needs it now: a usable one within the
        freshness window, else a new check (why: the stored answer was stale)."""
        settings = await self.settings(tenant_id)
        since = self._now() - timedelta(hours=settings.freshness_hours)
        found = await self._store.latest_usable(tenant_id, policy_id, since)
        if found is not None:
            return Requested(found, reused=True)
        return await self.request(
            tenant_id,
            None,
            CheckAsk(policy_id=policy_id, service_date=service_date),
            reason="stale",
        )

    async def _locked(self, tenant_id: UUID, check_id: UUID) -> Check:
        found = await self._store.lock(tenant_id, check_id)
        if found is None:
            await self.get(tenant_id, check_id)
            raise ConflictError("the check is being worked on; try again in a moment")
        return found

    async def retry(
        self, tenant_id: UUID, by: UUID, check_id: UUID, member: MemberAsk | None = None
    ) -> Check:
        """Send again now. A rejected request goes again only when what is sent changed;
        a request that waits for details is checked again with what was given."""
        check = await self._locked(tenant_id, check_id)
        if check.state not in (
            "payer_error",
            "needs_person",
            "rejected",
            "waiting_for_details",
            "queued",
        ):
            raise ConflictError(f"a check that is {check.state.replace('_', ' ')} is not retried")
        before_fields = self._fields(check)
        if member is not None:
            merged = MemberAsk(
                **{
                    name: getattr(member, name) or getattr(check.member, name)
                    for name in MemberAsk.__dataclass_fields__
                }
            )
            check = replace(check, member=merged)
        if check.state == "rejected" and self._fields(check) == before_fields:
            raise ConflictError("a rejected request is not sent again unchanged: correct it first")
        check = await self._settle(check, resolved=False, words="Tried again.")
        start = check.state
        if start in ("rejected", "needs_person"):
            check = replace(check, attempts=0, polls=0, decision="", problems=())
        if start in ("rejected", "waiting_for_details"):
            if start == "rejected":
                check = moved(check, "waiting_for_details", self._now())
                await self._store.save(check, self._move(check, start, by, "corrected"))
            return await self._validated(check, by, raise_items=True)
        queued = replace(
            moved(check, "queued", self._now()) if check.state != "queued" else check,
            attempts=0,
            polls=0,
            reference="",
            next_try_at=self._now(),
            note="",
        )
        await self._store.save(queued, self._move(queued, start, by, "tried again by a person"))
        return queued

    async def cancel(self, tenant_id: UUID, by: UUID, check_id: UUID, why: str) -> Check:
        check = await self._locked(tenant_id, check_id)
        if not check.open:
            raise ConflictError("only an open check can be cancelled")
        if check.state == "in_progress" and check.reference and self.connected:
            try:
                calls = await self._need_source().cancel(check.reference)
                await self._count(check, "provider_call", "cancelled", calls)
            except OutsideSystemError as error:
                log.info(
                    "eligibility.cancel_unsent", check_id=str(check.id), error=type(error).__name__
                )
        start = check.state
        check = await self._settle(check, resolved=False, words="The check was cancelled.")
        cancelled = replace(moved(check, "cancelled", self._now()), next_try_at=None)
        await self._store.save(
            cancelled, self._move(cancelled, start, by, why.strip()[:500] or "cancelled")
        )
        return cancelled

    async def record_manual(
        self, tenant_id: UUID, by: UUID, check_id: UUID, values: ManualValues
    ) -> Check:
        """A person checked another way and records what the payer said. It is marked
        manual everywhere it is shown."""
        check = await self._locked(tenant_id, check_id)
        if values.how not in MANUAL_HOWS:
            raise ValidationError("say how it was checked: phone, portal, fax or other")
        today = self._now().date()
        if values.checked_on > today:
            raise ValidationError("the day it was checked cannot be in the future")
        if values.how == "phone" and not values.spoke_to.strip():
            raise ValidationError("say who you spoke to at the payer")
        for amount, what in (
            (values.copay_cents, "the co-payment"),
            (values.deductible_remaining_cents, "the deductible left"),
            (values.out_of_pocket_remaining_cents, "the out of pocket left"),
        ):
            if amount is not None and amount < 0:
                raise ValidationError(f"{what} cannot be negative")
        if values.coinsurance_percent is not None and not 0 <= values.coinsurance_percent <= 100:
            raise ValidationError("the co-insurance is between 0 and 100 percent")
        start = check.state
        if start not in ("needs_person",) and may_move(start, "needs_person"):
            check = moved(check, "needs_person", self._now())
            await self._store.save(check, self._move(check, start, by, "a person checks"))
        elif start != "needs_person" and not may_move(start, "complete"):
            raise ConflictError(f"a check that is {start.replace('_', ' ')} takes no result")
        check = await self._settle(check, resolved=True, words="A person recorded the result.")
        manual = ManualCheck(
            by=by,
            at=self._now(),
            how=values.how,
            checked_on=values.checked_on,
            spoke_to=_clean_words(values.spoke_to, 120),
            reference=_clean_words(values.reference, 80),
            note=values.note.strip()[:2000],
        )
        answer = manual_answer(values, check.service_types)
        settings = await self.settings(tenant_id)
        return await self._complete(
            check,
            check.state,
            answer,
            settings,
            raise_items=False,
            by=by,
            decision="manual",
            manual=manual,
        )

    async def resolve(
        self,
        tenant_id: UUID,
        by: UUID,
        check_id: UUID,
        *,
        usable: bool,
        note: str = "",
        confirmed_order: Sequence[str] = (),
    ) -> Check:
        """A person decides an answer that needed them: use it or not, and, when another
        plan was found, the order the plans pay in. Policies are not reordered here."""
        check = await self._locked(tenant_id, check_id)
        if check.state != "complete":
            raise ConflictError("only an answered check is resolved; record a result instead")
        proposal = check.proposal
        if confirmed_order:
            if proposal is None:
                raise ValidationError("no other plan was found to put in order")
            offered = {o.payer for o in proposal.order} | {
                o.payer_id for o in proposal.order if o.payer_id
            }
            order = tuple(_clean_words(x, 200) for x in confirmed_order)
            if not set(order) <= offered or len(set(order)) != len(order):
                raise ValidationError("put in order only the plans proposed, each once")
            proposal = replace(
                proposal, confirmed_order=order, confirmed_by=by, confirmed_at=self._now()
            )
        decision: Decision = check.decision
        if check.decision in ("unclear", "clear", "accepted", "not_usable"):
            decision = "accepted" if usable else "not_usable"
        resolved = await self._settle(
            replace(check, decision=decision, proposal=proposal, updated_at=self._now()),
            resolved=True,
            words=note.strip()[:500] or ("Usable." if usable else "Not usable."),
        )
        await self._store.save(
            resolved,
            self._move(
                resolved,
                "complete",
                by,
                f"decided by a person: {decision}"
                + (
                    f"; plans in order: {', '.join(proposal.confirmed_order)}"
                    if proposal and confirmed_order
                    else ""
                ),
            ),
        )
        return resolved

    async def facts(
        self,
        tenant_id: UUID,
        *,
        check_id: UUID | None = None,
        order_id: UUID | None = None,
        policy_id: UUID | None = None,
    ) -> tuple[Check | None, dict[str, FactValue]]:
        """The named facts of a check (`domain.facts.FACTS`): the check named, else the
        newest complete check of the order or the policy. None when there is none."""
        if check_id is not None:
            check: Check | None = await self.get(tenant_id, check_id)
        elif order_id is not None or policy_id is not None:
            check = await self._store.latest_complete(
                tenant_id, order_id=order_id, policy_id=policy_id
            )
        else:
            raise ValidationError("name the check, the order or the policy")
        return check, facts_of(check) if check is not None else {}

    # ---- the verification note ------------------------------------------------------------

    async def _note_text(self, check: Check) -> str:
        payer = await self._payers.get(check.tenant_id, check.payer_id)
        return verification_note(
            check,
            payer_name=payer.name if payer is not None else "",
            checked_by=await checked_by(check, self._names),
        )

    async def verification_note(self, tenant_id: UUID, check_id: UUID) -> VerificationNoteView:
        """The verification note code writes from the check, whether and where it can be
        saved, and the newest note already saved from it."""
        check = await self.get(tenant_id, check_id)
        target = note_target(check)
        why_not = why_not_saved(check, target, connected=self._notes is not None)
        saved = None
        if self._notes is not None and target is not None:
            saved = await self._notes.saved(
                tenant_id,
                record_type=target.record_type,
                record_id=target.record_id,
                marker=check_marker(check.id),
            )
        return await view_of(
            check, await self._note_text(check), target, why_not, saved, self._names
        )

    async def save_verification_note(
        self, tenant_id: UUID, by: UUID, check_id: UUID, text: str | None = None
    ) -> VerificationNoteView:
        """Save the note to the order the check was made for. `text` is the person's own
        wording; None saves the note as code wrote it. A changed note says who edited it.
        The check's history says it was saved, with no patient detail."""
        check = await self._locked(tenant_id, check_id)
        target = note_target(check)
        why_not = why_not_saved(check, target, connected=self._notes is not None)
        if why_not or target is None or self._notes is None:
            raise ConflictError(why_not or "the note cannot be saved")
        generated = await self._note_text(check)
        body = clean_text(text) if text is not None else generated
        if not body:
            raise ValidationError("write the note")
        if too_long(body):
            raise ValidationError(f"a verification note can be at most {MAX_TEXT:,} characters")
        edited = body != generated
        if edited:
            who = await name_of(self._names, tenant_id, by)
            body = f"{marked(body, check.id)}\n\n{edited_line(who, self._now())}"
        saved = await self._notes.save(
            tenant_id,
            record_type=target.record_type,
            record_id=target.record_id,
            text=body,
            by=by,
        )
        await self._store.save(
            check,
            self._move(
                check,
                check.state,
                by,
                "verification note saved to the order"
                + (", with wording changed by a person" if edited else ""),
            ),
        )
        log.info("eligibility.note_saved", check_id=str(check.id), edited=edited)
        return await view_of(check, generated, target, "", saved, self._names)

    async def decide_suggestion(
        self, tenant_id: UUID, by: UUID, check_id: UUID, index: int, *, accept: bool
    ) -> Check:
        """A person accepts or dismisses a correction code proposed. Accepted: the policy's
        member id, group or subscriber, or the contact's name or birth date, is changed to
        what the payer has. Code never applies one by itself."""
        check = await self._locked(tenant_id, check_id)
        verdict = check.verdict
        found = (
            next((s for s in verdict.suggestions if s.index == index), None) if verdict else None
        )
        if verdict is None or found is None:
            raise NotFoundError("that suggestion is not on this check")
        if found.state != "open":
            raise ConflictError("that suggestion is already decided")
        if accept:
            await self._apply_suggestion(check, by, found)
        decided = replace(
            found,
            state="accepted" if accept else "dismissed",
            decided_by=str(by),
            decided_at=self._now().isoformat(),
        )
        saved = replace(
            check,
            verdict=replace(
                verdict,
                suggestions=tuple(decided if s.index == index else s for s in verdict.suggestions),
            ),
            updated_at=self._now(),
        )
        await self._store.save(
            saved,
            self._move(
                saved,
                saved.state,
                by,
                f"suggestion {'accepted' if accept else 'dismissed'}: "
                f"{found.field.replace('_', ' ')} on the {found.record}",
            ),
        )
        return saved

    async def pick_line(
        self, tenant_id: UUID, by: UUID, check_id: UUID, line_key: str, where: str
    ) -> Check:
        """A person picks the payer's line for an order line whose lines differed only by
        notes. The pick is kept on the check (a later pick replaces it; the history keeps
        both), the business answers and the patient's estimate are worked out again from
        it, and decided corrections keep their state. Only one of the line's candidates may
        be picked."""
        check = await self._locked(tenant_id, check_id)
        if check.document is None or check.verdict is None:
            raise ConflictError("this check has no payer answer to pick a line from")
        line = next((item for item in check.verdict.lines if item.key == line_key), None)
        if line is None:
            raise NotFoundError("that order line is not on this check")
        if where not in {c.where for c in line.candidates}:
            raise ValidationError("choose one of the payer's lines shown for this item")
        now = self._now()
        picked = replace(
            check,
            line_picks=(*check.line_picks, LinePick(line_key, where, by, now)),
            updated_at=now,
        )
        verdict = await self._verdict(picked, check.document, await self.settings(tenant_id))
        verdict = replace(verdict, suggestions=check.verdict.suggestions)
        saved = await self._estimate_share(replace(picked, verdict=verdict))
        await self._store.save(
            saved,
            self._move(saved, saved.state, by, f"payer line picked by hand for {line.code}"),
        )
        return saved

    async def _apply_suggestion(self, check: Check, by: UUID, found: Suggestion) -> None:
        value = found.proposed.strip()
        if value.isupper() and found.field.endswith(("first_name", "last_name")):
            value = value.title()
        if found.record == "contact":
            if check.contact_id is None or self._corrections is None:
                raise ConflictError("this check names no contact to correct")
            await self._corrections.correct(
                check.tenant_id, by, check.contact_id, found.field, value
            )
            return
        if check.policy_id is None:
            raise ConflictError("this check names no policy to correct")
        policy = await self._policies.get(check.tenant_id, check.policy_id)
        if policy is None:
            raise NotFoundError("that policy is not in your records")
        subscriber = policy.subscriber
        changes: dict[str, object] = {}
        if found.field in ("member_id", "subscriber_member_id"):
            changes["member_id"] = value
        elif found.field == "group_number":
            changes["group_number"] = value
        elif found.field == "subscriber_first_name":
            changes["subscriber"] = replace(subscriber, first_name=value)
        elif found.field == "subscriber_last_name":
            changes["subscriber"] = replace(subscriber, last_name=value)
        elif found.field == "subscriber_birth_date":
            changes["subscriber"] = replace(subscriber, dob=value)
        else:
            raise ValidationError("that suggestion cannot be applied to a policy")
        await self._policies.save(
            replace(policy, updated_at=self._now(), updated_by=by, **changes)  # pyright: ignore[reportArgumentType]
        )

    # ---- many at once --------------------------------------------------------------------

    async def batch(
        self,
        tenant_id: UUID,
        by: UUID | None,
        name: str,
        asks: Sequence[CheckAsk],
        *,
        reason: Reason = "batch",
    ) -> tuple[Batch, list[BatchRow]]:
        """Many checks at once, each tracked on its own. A row that cannot be asked says
        why; the others go on."""
        self._need_source()
        if not asks:
            raise ValidationError("give at least one check")
        if len(asks) > MAX_BATCH:
            raise ValidationError(f"at most {MAX_BATCH} checks at once")
        batch = Batch(
            id=self._new_id(),
            tenant_id=tenant_id,
            name=_clean_words(name, 120) or f"Batch of {len(asks)}",
            created_at=self._now(),
            created_by=by,
            total=len(asks),
            reason=reason,
        )
        await self._store.add_batch(batch)
        rows: list[BatchRow] = []
        for index, ask in enumerate(asks):
            try:
                asked = await self.request(tenant_id, by, ask, reason=reason, batch_id=batch.id)
            except (ValidationError, NotFoundError, ConflictError) as error:
                rows.append(BatchRow(index, error=error.message[:300]))
                continue
            rows.append(BatchRow(index, asked.check, reused=asked.reused))
        return batch, rows

    async def batches(
        self,
        tenant_id: UUID,
        *,
        q: str = "",
        since: datetime | None = None,
        until: datetime | None = None,
        sort: BatchSort = "-created_at",
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[tuple[Batch, dict[str, int]]], int]:
        """The organization's batches, each with its checks by state."""
        found, total = await self._store.batches(
            tenant_id,
            q=q.strip()[:80],
            since=since,
            until=until,
            sort=sort,
            limit=max(1, min(limit, MAX_PAGE)),
            offset=max(0, offset),
        )
        return [(b, await self._store.batch_counts(tenant_id, b.id)) for b in found], total

    async def batch_status(self, tenant_id: UUID, batch_id: UUID) -> tuple[Batch, dict[str, int]]:
        found = await self._store.get_batch(tenant_id, batch_id)
        if found is None:
            raise NotFoundError("that batch is not in your records")
        return found, await self._store.batch_counts(tenant_id, batch_id)

    async def _in_force(self, tenant_id: UUID, contact_id: UUID, day: date) -> list[Policy]:
        return [
            p
            for p in await self._policies.of_contact(tenant_id, contact_id)
            if p.in_force(day) and p.payer_id
        ]

    async def upcoming_batch(
        self, tenant_id: UUID, by: UUID | None, day: date
    ) -> tuple[Batch, list[BatchRow]]:
        """Every delivery and appointment on a day, each policy in force then."""
        if self._upcoming is None:
            raise IntegrationNotConfigured("deliveries and appointments are not connected here")
        asks: list[CheckAsk] = []
        for visit in await self._upcoming.visits(tenant_id, day, day):
            for policy in await self._in_force(tenant_id, visit.contact_id, visit.day):
                asks.append(
                    CheckAsk(policy_id=policy.id, service_date=visit.day, order_id=visit.order_id)
                )
        if not asks:
            raise ValidationError("nothing is due that day with a policy in force")
        return await self.batch(tenant_id, by, f"Deliveries and appointments on {day}", asks)

    # ---- re-checks -----------------------------------------------------------------------

    async def recheck(self, tenant_id: UUID) -> int:
        """The scheduled re-checks: before deliveries and appointments, at the start of the
        month for rentals and resupply, and for policies added or changed. Each records why
        it ran. Counts the checks asked."""
        if not self.connected:
            return 0
        settings = await self.settings(tenant_id)
        today = self._now().date()
        asked = 0

        async def ask(policy: Policy, reason: Reason, day: date, order_id: UUID | None) -> None:
            nonlocal asked
            try:
                found = await self.request(
                    tenant_id,
                    None,
                    CheckAsk(policy_id=policy.id, service_date=day, order_id=order_id),
                    reason=reason,
                )
            except (ValidationError, NotFoundError, ConflictError) as error:
                log.info("eligibility.recheck_skipped", reason=reason, error=type(error).__name__)
                return
            asked += 0 if found.reused else 1

        if self._upcoming is not None and settings.days_before > 0:
            for visit in await self._upcoming.visits(
                tenant_id, today, today + timedelta(days=settings.days_before)
            ):
                why: Reason = (
                    "before_delivery" if visit.kind == "delivery" else "before_appointment"
                )
                for policy in await self._in_force(tenant_id, visit.contact_id, visit.day):
                    if not await self._store.has_reason(
                        tenant_id, policy.id, (why,), service_date=visit.day
                    ):
                        await ask(policy, why, visit.day, visit.order_id)
        if self._upcoming is not None and settings.monthly and today.day <= 7:
            month = datetime.combine(today.replace(day=1), time(0), tzinfo=UTC)
            for kind, rows in (
                ("monthly_rental", await self._upcoming.rentals(tenant_id)),
                ("monthly_resupply", await self._upcoming.enrolments(tenant_id)),
            ):
                reason: Reason = (
                    "monthly_rental" if kind == "monthly_rental" else "monthly_resupply"
                )
                for row in rows:
                    for policy in await self._in_force(tenant_id, row.contact_id, today):
                        if not await self._store.has_reason(
                            tenant_id,
                            policy.id,
                            ("monthly_rental", "monthly_resupply"),
                            since=month,
                        ):
                            await ask(policy, reason, today, row.order_id)
        if settings.on_policy_change:
            since = self._now() - timedelta(days=7)
            for policy_id in await self._store.policies_changed(tenant_id, since):
                policy = await self._policies.get(tenant_id, policy_id)
                if policy is not None and policy.in_force(today) and policy.payer_id:
                    await ask(policy, "policy_changed", today, None)
        return asked


def manual_answer(values: ManualValues, service_types: Sequence[str]) -> NormalisedAnswer:
    """What a person recorded, as an answer whose every value came from them."""

    def traced[T](value: T | None) -> Traced[T] | None:
        return None if value is None else Traced(value, MANUAL)

    amounts: list[Amount] = []
    for kind, cents in (
        ("deductible", values.deductible_remaining_cents),
        ("out_of_pocket", values.out_of_pocket_remaining_cents),
    ):
        if cents is not None:
            amounts.append(
                Amount(
                    kind="deductible" if kind == "deductible" else "out_of_pocket",
                    level="individual",
                    network="in",
                    remaining_cents=Traced(cents, MANUAL),
                )
            )
    return NormalisedAnswer(
        coverage="active" if values.active else "inactive",
        coverage_where=MANUAL,
        reference=values.reference.strip()[:80],
        plan_name=traced(values.plan_name.strip()[:200] or None),
        amounts=tuple(amounts),
        coinsurance_percent=traced(values.coinsurance_percent),
        copay_cents=traced(values.copay_cents),
        benefit_types=tuple(service_types) if values.active else (),
        authorization_required=traced(values.authorization_required),
        notes=(Traced(values.note.strip()[:500], MANUAL),) if values.note.strip() else (),
        manual=True,
    )


def _network_of(verdict: Verdict, index: int) -> Literal["in", "out", "any"]:
    """The network of the n-th estimate asked, as `estimate_asks` lists them."""
    networks: list[Literal["in", "out", "any"]] = []
    for line in verdict.lines:
        for terms in line.terms:
            if terms.network not in networks:
                networks.append(terms.network)
    return networks[index] if index < len(networks) else "any"
