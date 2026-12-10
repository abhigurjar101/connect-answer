"""The check runs' ports in memory, for the wave 3 tests. Synthetic data only."""

from __future__ import annotations

import builtins
from collections.abc import Generator, Mapping, Sequence
from dataclasses import replace
from datetime import datetime
from typing import Any
from uuid import UUID

from connect.integrations.ports import (
    LlmMessage,
    LlmTextDelta,
    LlmToolCall,
    LlmToolResult,
    LlmToolSpec,
    LlmTurnEnd,
)
from connect.modules.rules.domain.approval import ApprovalConflict
from connect.modules.rules.domain.effective import ConfigLine, OrderScope
from connect.modules.rules.domain.rules import RuleSet
from connect.modules.rules.domain.runs import (
    CheckRun,
    PinnedSet,
    Pins,
    PolicyCheckResult,
    Reevaluation,
    RunLine,
)


class MemoryRunStore:
    def __init__(self) -> None:
        self.kept: list[CheckRun] = []
        self.jobs: dict[UUID, Reevaluation] = {}

    async def add_run(self, run: CheckRun) -> None:
        self.kept.append(run)

    async def runs(
        self,
        tenant_id: UUID,
        *,
        order_id: UUID | None = None,
        since: datetime | None = None,
        limit: int = 100,
    ) -> builtins.list[CheckRun]:
        found = [
            r
            for r in self.kept
            if r.tenant_id == tenant_id
            and (order_id is None or r.order_id == order_id)
            and (since is None or r.at >= since)
        ]
        return sorted(found, key=lambda r: r.at, reverse=True)[:limit]

    async def add_reevaluation(self, job: Reevaluation) -> None:
        self.jobs[job.id] = job

    async def save_reevaluation(self, job: Reevaluation) -> None:
        self.jobs[job.id] = job

    async def reevaluation(self, tenant_id: UUID, job_id: UUID) -> Reevaluation | None:
        found = self.jobs.get(job_id)
        return found if found is not None and found.tenant_id == tenant_id else None

    async def reevaluations(self, tenant_id: UUID, limit: int = 50) -> builtins.list[Reevaluation]:
        found = [j for j in self.jobs.values() if j.tenant_id == tenant_id]
        return sorted(found, key=lambda j: j.started_at, reverse=True)[:limit]


class FakeChecking:
    """Each order's lines as orders would run them, and the versions in force."""

    def __init__(self) -> None:
        self.by_order: dict[UUID, list[RunLine]] = {}
        self.preview: list[ConfigLine] = []
        self.read: list[UUID] = []

    async def lines(self, tenant_id: UUID, order_id: UUID) -> builtins.list[RunLine]:
        del tenant_id
        self.read.append(order_id)
        return list(self.by_order.get(order_id, []))

    async def pins(self, tenant_id: UUID, order_id: UUID) -> Pins:
        del tenant_id, order_id
        return Pins(
            rule_sets=(PinnedSet("orders", "payer_checks", "set-1", 2),),
            settings={"order_checks": "every type@2026-12-01T00:00:00+00:00"},
            fee={"fee_schedule_id": "fee-1", "contract_id": "contract-1", "contract_version": "3"},
            route={"id": "route-1", "version": "4"},
        )

    async def preview_lines(self, tenant_id: UUID, scope: OrderScope) -> builtins.list[ConfigLine]:
        del tenant_id, scope
        return list(self.preview)


class FakePolicies:
    def __init__(self, verdict: str = "review") -> None:
        self.verdict = verdict
        self.asked: list[tuple[UUID, tuple[str, ...]]] = []

    async def evaluate(
        self, tenant_id: UUID, order_id: UUID, sets: Sequence[RuleSet]
    ) -> builtins.list[PolicyCheckResult]:
        del tenant_id
        self.asked.append((order_id, tuple(str(s.id) for s in sets)))
        result = {"pass": "pass", "fail": "fail"}.get(self.verdict, "review")
        return [
            PolicyCheckResult(
                rule_set_id=str(s.id),
                version=s.version,
                title=s.name or "Sample policy",
                verdict=self.verdict,
                result=result,  # type: ignore[arg-type]
                failing=("Sample requirement",) if self.verdict == "fail" else (),
            )
            for s in sets
        ]


class FakeFailures:
    def __init__(self) -> None:
        self.raised: list[tuple[UUID, UUID, str, str]] = []

    async def open_fingerprints(self, tenant_id: UUID, order_id: UUID) -> frozenset[str]:
        return frozenset(f for t, o, f, _ in self.raised if (t, o) == (tenant_id, order_id))

    async def raise_failure(
        self, tenant_id: UUID, order_id: UUID, fingerprint: str, summary: str
    ) -> None:
        self.raised.append((tenant_id, order_id, fingerprint, summary))


class FakeInbox:
    def __init__(self) -> None:
        self.raised: list[tuple[UUID, str, ApprovalConflict]] = []

    async def raise_conflict(
        self, tenant_id: UUID, rule_set: RuleSet, conflict: ApprovalConflict
    ) -> None:
        self.raised.append((tenant_id, str(rule_set.id), conflict))


class FakeWriter:
    """A check writer that answers what it is given, as a model might."""

    kind = "model"

    def __init__(self, answer: Mapping[str, Any]) -> None:
        self.answer = dict(answer)
        self.seen: list[str] = []

    async def write(self, words: str, fields: Mapping[str, tuple[str, str]]) -> Mapping[str, Any]:
        del fields
        self.seen.append(words)
        return dict(self.answer)


class _Conversation:
    def __init__(self, arguments: Mapping[str, object]) -> None:
        self._arguments = arguments

    def stream_turn(self) -> Generator[LlmTextDelta | LlmTurnEnd]:
        yield LlmTurnEnd(
            "tool_use", (LlmToolCall("call-1", "draft_custom_check", self._arguments),)
        )

    def add_tool_results(self, results: Sequence[LlmToolResult]) -> None:
        del results


class ScriptedModel:
    """A `LanguageModel` that answers one tool call; it keeps what it was sent."""

    def __init__(self, arguments: Mapping[str, object]) -> None:
        self._arguments = arguments
        self.sent: list[str] = []

    def start(
        self, *, system: str, tools: Sequence[LlmToolSpec], messages: Sequence[LlmMessage]
    ) -> _Conversation:
        del system, tools
        self.sent.extend(m.content for m in messages)
        return _Conversation(self._arguments)


def with_status(scope: OrderScope, status: str) -> OrderScope:
    return replace(scope, status=status)
