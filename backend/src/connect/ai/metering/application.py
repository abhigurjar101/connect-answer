"""The AI usage meter's use cases: the model wrapper every AI employee's calls go through,
and the reports, prices and limits staff and an organization's owner work with.

`MeteredLanguageModel` wraps any `LanguageModel`. Each turn's tokens are recorded with the
organization the work is for (`current_tenant`, set while that organization's database is
open), the AI employee and the feature. Recording never breaks the call: a meter that cannot
write logs the failure and the answer still goes back. Before a new conversation starts it
asks the gate whether the organization's limit holds new work; a conversation already
started always runs to its end.
"""

from __future__ import annotations

import builtins
from collections.abc import Callable, Generator, Sequence
from datetime import date, datetime
from decimal import Decimal
from typing import Protocol
from uuid import UUID, uuid4

import structlog

from connect.ai.metering.domain import (
    Limit,
    MonthReport,
    Outcome,
    Price,
    UsageCall,
    UsageGroup,
    clean_limit,
    clean_price,
    month_bounds,
    report_of,
)
from connect.integrations.ports import (
    LanguageModel,
    LlmConversation,
    LlmError,
    LlmMessage,
    LlmTextDelta,
    LlmToolResult,
    LlmToolSpec,
    LlmTurnEnd,
)
from connect.platform.common.errors import ConflictError
from connect.platform.common.time import utcnow
from connect.platform.tenancy.scope import current_tenant

log = structlog.get_logger()

_OUTCOMES: dict[str, Outcome] = {
    "end": "answered",
    "tool_use": "answered",
    "refusal": "refused",
    "truncated": "truncated",
}


class UsageRecorder(Protocol):
    """Writes one call. Called from the thread the model runs in; must not raise."""

    def record(self, call: UsageCall) -> None: ...


class LimitGate(Protocol):
    def holds_new_work(self, tenant_id: UUID) -> bool:
        """Whether the organization's limit is reached and a person chose to hold new
        AI work. Must not raise: when unsure, it answers False."""
        ...

    def switched_off(self, tenant_id: UUID | None, feature: str) -> bool:
        """Whether staff turned this feature off for the organization or for every
        organization (D46). Must not raise: when unsure, it answers False."""
        ...


class NoLimits:
    def holds_new_work(self, tenant_id: UUID) -> bool:
        return False

    def switched_off(self, tenant_id: UUID | None, feature: str) -> bool:
        return False


class AiLimitReached(LlmError):
    """The organization's monthly AI limit is reached and a person chose to hold new work.
    The caller treats it as any model that cannot answer: the work goes to a person."""


class AiFeatureSwitchedOff(LlmError):
    """Staff turned this AI feature off (D46). Like `AiLimitReached`, the caller treats it
    as a model that cannot answer: the work goes to a person."""


class MeteredConversation:
    def __init__(
        self,
        inner: LlmConversation,
        *,
        record: Callable[[LlmTurnEnd | None], None],
    ) -> None:
        self._inner = inner
        self._record = record

    def stream_turn(self) -> Generator[LlmTextDelta | LlmTurnEnd]:
        try:
            for item in self._inner.stream_turn():
                if isinstance(item, LlmTurnEnd):
                    self._record(item)
                yield item
        except LlmError:
            self._record(None)
            raise

    def add_tool_results(self, results: Sequence[LlmToolResult]) -> None:
        self._inner.add_tool_results(results)


class MeteredLanguageModel:
    """A language model whose every turn is counted for the AI usage meter."""

    def __init__(
        self,
        inner: LanguageModel,
        *,
        recorder: UsageRecorder,
        provider: str,
        employee: str,
        feature: str,
        model_name: str = "",
        prompt_version: str = "",
        gate: LimitGate | None = None,
        now: Callable[[], datetime] = utcnow,
    ) -> None:
        self._inner = inner
        self._recorder = recorder
        self._provider = provider
        self._employee = employee
        self._feature = feature
        self._model_name = model_name
        self._prompt_version = prompt_version
        self._gate = gate or NoLimits()
        self._now = now

    @property
    def inner(self) -> LanguageModel:
        return self._inner

    def start(
        self,
        *,
        system: str,
        tools: Sequence[LlmToolSpec],
        messages: Sequence[LlmMessage],
    ) -> LlmConversation:
        tenant_id = current_tenant()
        if self._gate.switched_off(tenant_id, self._feature):
            log.info("ai_feature.switched_off", feature=self._feature, employee=self._employee)
            raise AiFeatureSwitchedOff(f"the AI feature {self._feature!r} is switched off")
        if tenant_id is not None and self._gate.holds_new_work(tenant_id):
            log.info("ai_usage.new_work_held", tenant_id=str(tenant_id), employee=self._employee)
            raise AiLimitReached("the organization's monthly AI limit is reached")
        conversation = self._inner.start(system=system, tools=tools, messages=messages)
        return MeteredConversation(conversation, record=lambda end: self._record(tenant_id, end))

    def _record(self, tenant_id: UUID | None, end: LlmTurnEnd | None) -> None:
        usage = end.usage if end is not None else None
        call = UsageCall(
            id=uuid4(),
            called_at=self._now(),
            tenant_id=tenant_id,
            employee=self._employee,
            feature=self._feature,
            provider=self._provider,
            model=(usage.model if usage else "") or self._model_name or "unknown",
            input_tokens=usage.input_tokens if usage else 0,
            output_tokens=usage.output_tokens if usage else 0,
            cached_tokens=min(usage.cached_tokens, usage.input_tokens) if usage else 0,
            outcome=_OUTCOMES.get(end.stop_reason, "answered") if end is not None else "failed",
            measured=usage is not None,
            prompt_version=self._prompt_version,
        )
        try:
            self._recorder.record(call)
        except Exception:
            # The answer matters more than the count; the failure is logged for staff.
            log.exception("ai_usage.record_failed", employee=self._employee)


# ---- reports, prices and limits ---------------------------------------------------------


class UsageStore(Protocol):
    async def groups(
        self, start: datetime, end: datetime, tenant_id: UUID | None, *, every: bool
    ) -> builtins.list[UsageGroup]:
        """Calls between two times added up by day, organization, employee, feature and
        model: one organization's (None: the public website's), or `every` one's."""
        ...

    async def prices(self) -> builtins.list[Price]: ...

    async def add_price(self, price: Price) -> bool:
        """False when the vendor, model and day already have a price."""
        ...

    async def limit(self, tenant_id: UUID) -> Limit | None: ...

    async def limits(self) -> builtins.list[Limit]: ...

    async def save_limit(self, limit: Limit) -> None: ...


class UsageDesk:
    def __init__(self, store: UsageStore, *, now: Callable[[], datetime] = utcnow) -> None:
        self._store = store
        self._now = now

    def today(self) -> date:
        return self._now().date()

    async def report(self, tenant_id: UUID, month: date) -> MonthReport:
        start, end = month_bounds(month)
        groups = await self._store.groups(start, end, tenant_id, every=False)
        return report_of(
            tenant_id, month, groups, await self._store.prices(), await self._store.limit(tenant_id)
        )

    async def reports(self, month: date) -> builtins.list[MonthReport]:
        """Every organization with calls or a limit this month, the public website (no
        organization) included, largest cost first."""
        start, end = month_bounds(month)
        groups = await self._store.groups(start, end, None, every=True)
        prices = await self._store.prices()
        limits = {limit.tenant_id: limit for limit in await self._store.limits()}
        tenants: builtins.set[UUID | None] = {group.tenant_id for group in groups}
        tenants |= set(limits)
        found = [
            report_of(
                tenant_id,
                month,
                [group for group in groups if group.tenant_id == tenant_id],
                prices,
                limits.get(tenant_id) if tenant_id is not None else None,
            )
            for tenant_id in tenants
        ]
        found.sort(key=lambda report: (-report.cost, str(report.tenant_id)))
        return found

    async def prices(self) -> builtins.list[Price]:
        found = await self._store.prices()
        return sorted(found, key=lambda p: (p.provider, p.model, p.effective_from), reverse=False)

    async def add_price(
        self,
        *,
        provider: str,
        model: str,
        effective_from: date,
        input_per_million: Decimal,
        cached_input_per_million: Decimal,
        output_per_million: Decimal,
        note: str,
        by: str,
    ) -> Price:
        """A new price from a day on. Older prices are kept as they were."""
        vendor, name = clean_price(
            provider=provider,
            model=model,
            input_per_million=input_per_million,
            cached_input_per_million=cached_input_per_million,
            output_per_million=output_per_million,
        )
        price = Price(
            id=uuid4(),
            provider=vendor,
            model=name,
            effective_from=effective_from,
            input_per_million=input_per_million,
            cached_input_per_million=cached_input_per_million,
            output_per_million=output_per_million,
            note=" ".join(note.split())[:500],
            created_at=self._now(),
            created_by=by,
        )
        if not await self._store.add_price(price):
            raise ConflictError("that model already has a price from that day")
        return price

    async def set_limit(
        self, tenant_id: UUID, *, monthly_limit: Decimal | None, at_limit: str, by: str
    ) -> Limit:
        amount, chosen = clean_limit(monthly_limit, at_limit)
        limit = Limit(
            tenant_id=tenant_id,
            monthly_limit=amount,
            at_limit=chosen,
            changed_at=self._now(),
            changed_by=by,
        )
        await self._store.save_limit(limit)
        return limit
