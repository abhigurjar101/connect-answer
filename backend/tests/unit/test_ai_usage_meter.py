"""The AI usage meter without a database: prices by day and by model name, cost, the
monthly report and its limit, and the wrapper every AI employee's model goes through (the
organization it counts for, a held limit refusing new work only, a failed turn counted,
a meter that cannot write never breaking the answer). Each vendor adapter reports its
tokens, never any text."""

from collections.abc import Generator, Sequence
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import httpx
import pytest

from connect.ai.metering.application import (
    AiFeatureSwitchedOff,
    AiLimitReached,
    MeteredLanguageModel,
)
from connect.ai.metering.domain import (
    Limit,
    Price,
    UsageCall,
    UsageGroup,
    clean_limit,
    cost_of,
    month_of,
    pauses_new_work,
    price_for,
    report_of,
)
from connect.ai.metering.infrastructure import UsageMeter
from connect.integrations.llm.azure.client import AzureOpenAiLanguageModel
from connect.integrations.ports import (
    LlmConversation,
    LlmError,
    LlmMessage,
    LlmTextDelta,
    LlmToolResult,
    LlmToolSpec,
    LlmTurnEnd,
    LlmUsage,
)
from connect.platform.common.errors import ValidationError
from connect.platform.tenancy.scope import current_tenant, working_for

ORG = UUID("a1a1a1a1-0000-4000-8000-000000000001")
NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)


def _price(model: str, day: str, inp: str, cached: str, out: str, *, starter: bool = False):
    return Price(
        id=uuid4(),
        provider="anthropic",
        model=model,
        effective_from=date.fromisoformat(day),
        input_per_million=Decimal(inp),
        cached_input_per_million=Decimal(cached),
        output_per_million=Decimal(out),
        starter=starter,
    )


PRICES = (
    _price("claude-sonnet", "2026-01-01", "3", "0.3", "15", starter=True),
    _price("claude-sonnet", "2026-12-10", "2", "0.2", "10"),
    _price("claude-sonnet-5-5", "2026-06-01", "4", "0.4", "20"),
)


def test_the_longest_model_name_then_the_newest_day_in_force_prices_a_call() -> None:
    assert price_for(PRICES, "anthropic", "claude-sonnet-5-5", date(2026, 12, 2)) is PRICES[2]
    assert price_for(PRICES, "anthropic", "claude-sonnet-4", date(2026, 12, 2)) is PRICES[0]
    assert price_for(PRICES, "anthropic", "claude-sonnet-4", date(2026, 12, 11)) is PRICES[1]
    assert price_for(PRICES, "anthropic", "claude-sonnetx", date(2026, 12, 11)) is None
    assert price_for(PRICES, "azure", "claude-sonnet", date(2026, 12, 11)) is None
    assert price_for(PRICES, "anthropic", "claude-sonnet", date(2025, 12, 31)) is None


def test_cached_input_is_priced_apart_from_fresh_input() -> None:
    cost = cost_of(PRICES[0], input_tokens=1_000_000, cached_tokens=400_000, output_tokens=10_000)
    assert cost == Decimal("0.6") * 3 + Decimal("0.4") * Decimal("0.3") + Decimal("0.15")


def _group(day: int, model: str, calls: int = 1, *, tenant: UUID | None = ORG) -> UsageGroup:
    return UsageGroup(
        day=date(2026, 12, day),
        tenant_id=tenant,
        employee="intake",
        feature="documents",
        provider="anthropic",
        model=model,
        calls=calls,
        input_tokens=1_000_000 * calls,
        cached_tokens=0,
        output_tokens=0,
    )


def test_a_month_is_priced_day_by_day_and_an_unpriced_model_is_never_free() -> None:
    report = report_of(
        ORG,
        date(2026, 12, 1),
        [_group(2, "claude-sonnet-4"), _group(11, "claude-sonnet-4"), _group(3, "mystery", 2)],
        PRICES,
        None,
    )
    by_model = {line.model: line for line in report.lines}
    assert by_model["claude-sonnet-4"].cost == Decimal(5)
    assert by_model["claude-sonnet-4"].calls == 2
    assert by_model["claude-sonnet-4"].starter_priced
    assert by_model["mystery"].unpriced_calls == 2
    assert by_model["mystery"].cost == 0
    assert report.unpriced_calls == 2
    assert report.cost == Decimal(5)
    assert report.state == "no_limit"


def test_the_limit_warns_at_80_percent_and_holds_new_work_only_when_a_person_chose_it() -> None:
    def state(spent_calls: int, at_limit: str = "warn") -> tuple[str, bool]:
        limit = Limit(ORG, Decimal(10), at_limit)  # type: ignore[arg-type]
        found = report_of(
            ORG, date(2026, 12, 1), [_group(2, "claude-sonnet-4", spent_calls)], PRICES, limit
        )
        return found.state, pauses_new_work(found)

    assert state(2) == ("under", False)  # $6
    assert state(3) == ("near", False)  # $9
    assert state(4) == ("reached", False)  # $12, warn only
    assert state(4, "pause_new_work") == ("reached", True)
    assert state(3, "pause_new_work") == ("near", False)


def test_a_limit_and_a_month_are_checked() -> None:
    assert clean_limit(None, "warn") == (None, "warn")
    assert clean_limit(Decimal("12.345"), "pause_new_work") == (Decimal("12.35"), "pause_new_work")
    with pytest.raises(ValidationError):
        clean_limit(Decimal(0), "warn")
    with pytest.raises(ValidationError):
        clean_limit(Decimal(5), "stop")
    assert month_of("", date(2026, 12, 2)) == date(2026, 12, 1)
    assert month_of("2026-07", date(2026, 12, 2)) == date(2026, 7, 1)
    with pytest.raises(ValidationError):
        month_of("July", date(2026, 12, 2))


# ---- the wrapper ------------------------------------------------------------------------


class _Conversation:
    def __init__(self, end: LlmTurnEnd | None) -> None:
        self._end = end

    def stream_turn(self) -> Generator[LlmTextDelta | LlmTurnEnd]:
        if self._end is None:
            raise LlmError("down")
        yield LlmTextDelta(text="A fictional answer.")
        yield self._end

    def add_tool_results(self, results: Sequence[LlmToolResult]) -> None:
        return None


class _Model:
    def __init__(self, end: LlmTurnEnd | None) -> None:
        self.end = end
        self.started = 0

    def start(
        self, *, system: str, tools: Sequence[LlmToolSpec], messages: Sequence[LlmMessage]
    ) -> LlmConversation:
        self.started += 1
        return _Conversation(self.end)


class _Recorder:
    def __init__(self, *, broken: bool = False) -> None:
        self.calls: list[UsageCall] = []
        self.broken = broken

    def record(self, call: UsageCall) -> None:
        if self.broken:
            raise RuntimeError("database down")
        self.calls.append(call)


class _Gate:
    def __init__(self, held: set[UUID], off: set[str] | None = None) -> None:
        self.held = held
        self.off = off or set()

    def holds_new_work(self, tenant_id: UUID) -> bool:
        return tenant_id in self.held

    def switched_off(self, tenant_id: UUID | None, feature: str) -> bool:
        return feature in self.off


def _wrapped(
    end: LlmTurnEnd | None,
    recorder: _Recorder,
    held: set[UUID] | None = None,
    off: set[str] | None = None,
):
    inner = _Model(end)
    model = MeteredLanguageModel(
        inner,
        recorder=recorder,
        gate=_Gate(held if held is not None else set(), off),
        provider="anthropic",
        employee="intake",
        feature="documents",
        model_name="claude-sonnet-5-5",
        prompt_version="documents-2026-12-15.1",
        now=lambda: NOW,
    )
    return model, inner


def _talk(model: MeteredLanguageModel) -> list[object]:
    conversation = model.start(system="Be brief.", tools=[], messages=[])
    return list(conversation.stream_turn())


USAGE = LlmUsage(
    model="claude-sonnet-5-5-20261101", input_tokens=900, output_tokens=50, cached_tokens=600
)


def test_each_turn_is_counted_for_the_organization_being_worked_for_with_no_text() -> None:
    recorder = _Recorder()
    model, _inner = _wrapped(LlmTurnEnd(stop_reason="end", usage=USAGE), recorder)
    with working_for(ORG):
        _talk(model)
    assert current_tenant() is None
    _talk(model)
    first, second = recorder.calls
    assert (first.tenant_id, second.tenant_id) == (ORG, None)
    assert first.model == "claude-sonnet-5-5-20261101"
    assert (first.input_tokens, first.cached_tokens, first.output_tokens) == (900, 600, 50)
    assert (first.employee, first.feature, first.outcome, first.measured) == (
        "intake",
        "documents",
        "answered",
        True,
    )
    assert "fictional" not in repr(first).lower()
    assert first.prompt_version == "documents-2026-12-15.1"


def test_a_turn_without_counts_or_a_failed_turn_is_still_counted() -> None:
    recorder = _Recorder()
    model, _inner = _wrapped(LlmTurnEnd(stop_reason="refusal"), recorder)
    _talk(model)
    failing, _ = _wrapped(None, recorder)
    with pytest.raises(LlmError):
        _talk(failing)
    refused, failed = recorder.calls
    assert (refused.outcome, refused.measured, refused.model) == (
        "refused",
        False,
        "claude-sonnet-5-5",
    )
    assert failed.outcome == "failed"


def test_a_meter_that_cannot_write_never_breaks_the_answer() -> None:
    model, _inner = _wrapped(LlmTurnEnd(stop_reason="end", usage=USAGE), _Recorder(broken=True))
    assert any(isinstance(item, LlmTextDelta) for item in _talk(model))


def test_a_held_limit_refuses_new_work_but_lets_a_started_conversation_finish() -> None:
    recorder = _Recorder()
    held: set[UUID] = set()
    model, inner = _wrapped(LlmTurnEnd(stop_reason="end", usage=USAGE), recorder, held)
    with working_for(ORG):
        conversation = model.start(system="", tools=[], messages=[])
        held.add(ORG)
        assert list(conversation.stream_turn())  # already started: finishes
        with pytest.raises(AiLimitReached):
            model.start(system="", tools=[], messages=[])
    assert inner.started == 1
    _talk(model)  # the public website belongs to no organization
    assert len(recorder.calls) == 2


def test_azure_reports_its_tokens_with_the_cached_part() -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "gpt-4.1-2025-04-14",
                "choices": [{"message": {"content": "Hello."}, "finish_reason": "stop"}],
                "usage": {
                    "prompt_tokens": 120,
                    "completion_tokens": 7,
                    "prompt_tokens_details": {"cached_tokens": 100},
                },
            },
        )

    model = AzureOpenAiLanguageModel(
        endpoint="https://example.openai.azure.com",
        api_key="test-key-not-real",
        deployment="gpt-4-1",
        client=httpx.Client(transport=httpx.MockTransport(respond)),
    )
    items = list(model.start(system="s", tools=[], messages=[]).stream_turn())
    end = items[-1]
    assert isinstance(end, LlmTurnEnd)
    assert end.usage == LlmUsage(
        model="gpt-4.1-2025-04-14", input_tokens=120, output_tokens=7, cached_tokens=100
    )


def test_a_switched_off_feature_refuses_new_work_for_every_organization_and_counts_nothing() -> (
    None
):
    recorder = _Recorder()
    model, _inner = _wrapped(
        LlmTurnEnd(stop_reason="end", usage=USAGE), recorder, off={"documents"}
    )
    with working_for(ORG), pytest.raises(AiFeatureSwitchedOff):
        _talk(model)
    with pytest.raises(AiFeatureSwitchedOff):
        _talk(model)
    assert recorder.calls == []


def test_the_meter_switches_a_feature_off_for_one_organization_or_for_all() -> None:
    meter = UsageMeter(lambda: None)  # pyright: ignore[reportArgumentType]
    other = UUID("00000000-0000-4000-8000-0000000000aa")
    meter._off = frozenset({("documents", ORG), ("questions", None)})  # pyright: ignore[reportPrivateUsage]
    assert meter.switched_off(ORG, "documents")
    assert not meter.switched_off(other, "documents")
    assert meter.switched_off(other, "questions") and meter.switched_off(None, "questions")
    assert not meter.switched_off(ORG, "writing")
