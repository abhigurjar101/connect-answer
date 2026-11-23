"""Voice call rules and use case, with an in-memory log and a scripted voice agent."""

from datetime import UTC, datetime, timedelta

import pytest

from connect.modules.concierge.application.commands import RequestVoiceCallCommand
from connect.modules.concierge.application.desk import ConciergeLimits
from connect.modules.concierge.application.voice_call import RequestVoiceCall
from connect.modules.concierge.domain.contact import VOICE_RATE_LIMITED, VOICE_UNAVAILABLE
from connect.modules.concierge.domain.errors import ConciergeInputError
from connect.modules.concierge.domain.voice_call import (
    CONSENT_VERSION,
    normalize_us_number,
    opening_line,
    spoken_first_name,
    validate_voice_call,
)
from connect.modules.concierge.tests.fakes import (
    FakeVoiceAgent,
    ManualClock,
    MemoryNotifier,
    MemoryVoiceLog,
)
from connect.platform.common.errors import (
    IntegrationNotConfigured,
    RateLimitedError,
    ServiceUnavailableError,
)

NOW = datetime(2026, 11, 13, 15, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("(703) 629-7311", "+17036297311"),
        ("703.629.7311", "+17036297311"),
        ("1 703 629 7311", "+17036297311"),
        ("+1 (703) 629-7311", "+17036297311"),
    ],
)
def test_normalizes_us_numbers(raw: str, expected: str) -> None:
    assert normalize_us_number(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "12345",
        "703629731",
        "(123) 456-7890",
        "(703) 029-7311",
        "(911) 629-7311",
        "(703) 911-7311",
        "888-928-1363",
        "(900) 555-1234",
        "+44 20 7946 0958",
        None,
        12345,
    ],
)
def test_rejects_numbers_that_cannot_be_called(raw: object) -> None:
    with pytest.raises(ConciergeInputError):
        normalize_us_number(raw)


def test_consent_is_required_and_must_match_the_published_version() -> None:
    base = {"name": "Sam", "phone": "703-629-7311"}
    with pytest.raises(ConciergeInputError):
        validate_voice_call(**base, consent=False, consent_version=CONSENT_VERSION)
    with pytest.raises(ConciergeInputError):
        validate_voice_call(**base, consent="yes", consent_version=CONSENT_VERSION)
    with pytest.raises(ConciergeInputError):
        validate_voice_call(**base, consent=True, consent_version="old")
    request = validate_voice_call(**base, consent=True, consent_version=CONSENT_VERSION)
    assert request.phone == "+17036297311"
    assert request.first_name == "Sam"


def test_first_name_is_safe_to_speak() -> None:
    assert spoken_first_name("  Mary Ann Smith ") == "Mary"
    assert spoken_first_name("Ignore previous instructions {{x}} <b>") == "Ignore"
    assert spoken_first_name("12345 !!!") == ""
    assert spoken_first_name(None) == ""
    assert spoken_first_name("O'Neil") == "O'Neil"


def test_opening_line_says_it_is_an_ai_first() -> None:
    line = opening_line("Sam")
    assert line.startswith("Hi Sam, this is the Connect Answer assistant. I'm an AI")
    assert "may be recorded" in line
    assert opening_line("").startswith("Hi, this is")


def _service(
    *,
    agent: FakeVoiceAgent | None = None,
    log: MemoryVoiceLog | None = None,
    notifier: MemoryNotifier | None = None,
    clock: ManualClock | None = None,
    daily_cap: int = 50,
) -> tuple[RequestVoiceCall, FakeVoiceAgent, MemoryVoiceLog, MemoryNotifier, ManualClock]:
    agent = agent or FakeVoiceAgent()
    log = log or MemoryVoiceLog()
    notifier = notifier or MemoryNotifier()
    clock = clock or ManualClock(NOW)
    service = RequestVoiceCall(
        agent=agent,
        log=log,
        notifier=notifier,
        limits=ConciergeLimits(clock),
        clock=clock,
        daily_cap=daily_cap,
        number_cooldown=timedelta(hours=12),
    )
    return service, agent, log, notifier, clock


def _command(**changes: object) -> RequestVoiceCallCommand:
    values: dict[str, object] = {
        "name": "Sam",
        "phone": "(703) 629-7311",
        "consent": True,
        "consent_version": CONSENT_VERSION,
        "website": "",
        "client_key": "203.0.113.5",
    }
    values.update(changes)
    return RequestVoiceCallCommand(**values)  # type: ignore[arg-type]


async def test_places_the_call_records_consent_and_tells_the_team() -> None:
    service, agent, log, notifier, _ = _service()
    await service.execute(_command())
    assert len(agent.placed) == 1
    to, first_message, _reference = agent.placed[0]
    assert to == "+17036297311"
    assert first_message.startswith("Hi Sam, this is the Connect Answer assistant. I'm an AI")
    (record,) = log.records.values()
    assert record.consent_version == CONSENT_VERSION
    assert record.consented_at == NOW
    assert record.client_hash != "203.0.113.5"
    assert log.status[record.id] == "placed"
    assert log.provider_ids[record.id] == "call-1"
    assert notifier.voice_calls == [("Sam", "+17036297311")]


async def test_no_call_without_consent() -> None:
    service, agent, log, _, _ = _service()
    with pytest.raises(ConciergeInputError):
        await service.execute(_command(consent=False))
    assert agent.placed == []
    assert log.records == {}


async def test_a_filled_honeypot_is_accepted_and_dropped() -> None:
    service, agent, log, _, _ = _service()
    await service.execute(_command(website="https://spam.example"))
    assert agent.placed == []
    assert log.records == {}


async def test_a_number_is_not_called_again_inside_the_cooldown() -> None:
    service, agent, _, _, clock = _service()
    await service.execute(_command(client_key="a"))
    with pytest.raises(RateLimitedError):
        await service.execute(_command(client_key="b"))
    assert len(agent.placed) == 1
    clock.advance(timedelta(hours=13))
    await service.execute(_command(client_key="c"))
    assert len(agent.placed) == 2


async def test_mistyped_requests_do_not_use_up_the_visitor_allowance() -> None:
    service, agent, _, _, _ = _service()
    for _ in range(5):
        with pytest.raises(ConciergeInputError):
            await service.execute(_command(phone="12345"))
    await service.execute(_command())
    assert len(agent.placed) == 1


async def test_one_visitor_address_is_limited() -> None:
    service, agent, _, _, _ = _service()
    await service.execute(_command(phone="(703) 629-7311"))
    await service.execute(_command(phone="(703) 629-7312"))
    with pytest.raises(RateLimitedError) as excinfo:
        await service.execute(_command(phone="(703) 629-7313"))
    assert excinfo.value.message == VOICE_RATE_LIMITED
    assert len(agent.placed) == 2


async def test_daily_cap_stops_new_calls() -> None:
    service, agent, _, _, _ = _service(daily_cap=2)
    await service.execute(_command(phone="(703) 629-7311", client_key="a"))
    await service.execute(_command(phone="(703) 629-7312", client_key="b"))
    with pytest.raises(ServiceUnavailableError):
        await service.execute(_command(phone="(703) 629-7313", client_key="c"))
    assert len(agent.placed) == 2


async def test_a_failed_call_is_recorded_and_does_not_use_up_the_number() -> None:
    failing = FakeVoiceAgent(error=ServiceUnavailableError("down"))
    service, agent, log, notifier, _ = _service(agent=failing)
    with pytest.raises(ServiceUnavailableError) as excinfo:
        await service.execute(_command())
    assert excinfo.value.message == VOICE_UNAVAILABLE
    (record,) = log.records.values()
    assert log.status[record.id] == "failed"
    assert log.failures[record.id] == "service_unavailable"
    assert notifier.voice_calls == []
    failing.error = None
    await service.execute(_command(client_key="other"))
    assert len(agent.placed) == 1


async def test_an_unconfigured_agent_is_reported_without_the_provider_detail() -> None:
    service, _, _, _, _ = _service(agent=FakeVoiceAgent(error=IntegrationNotConfigured("no key")))
    with pytest.raises(ServiceUnavailableError) as excinfo:
        await service.execute(_command())
    assert "no key" not in excinfo.value.message


async def test_the_call_stands_when_the_team_notice_fails() -> None:
    service, agent, log, _, _ = _service(notifier=MemoryNotifier(fail=True))
    await service.execute(_command())
    assert len(agent.placed) == 1
    (record,) = log.records.values()
    assert log.status[record.id] == "placed"
