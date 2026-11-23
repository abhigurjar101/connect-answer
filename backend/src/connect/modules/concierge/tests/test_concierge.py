"""Concierge domain and use case tests."""

import json
from datetime import UTC, date, datetime, timedelta
from uuid import UUID

import pytest

from connect.ai.prompts.concierge import CALL_MINUTES, concierge_system_prompt
from connect.ai.tools.concierge import CONCIERGE, concierge_tool_registry
from connect.integrations.ports import (
    LlmError,
    LlmMalformedOutput,
    LlmMessage,
    LlmRateLimited,
    LlmTextDelta,
    LlmToolResult,
    LlmTurnEnd,
)
from connect.modules.concierge.api.dependencies import ConciergeHandlers, build_handlers
from connect.modules.concierge.api.sse import encode_frame
from connect.modules.concierge.application.commands import ChatCommand, SubmitLeadCommand
from connect.modules.concierge.application.events import ChatEvent
from connect.modules.concierge.domain.contact import (
    CHAT_BUSY,
    CHAT_DECLINED,
    CHAT_UNAVAILABLE,
    CONTACT_EMAIL,
    CONTACT_PHONE,
    CONTACT_TOLL_FREE,
)
from connect.modules.concierge.domain.conversation import ChatMessage, validate_history
from connect.modules.concierge.domain.errors import ConciergeInputError, LeadDeliveryError
from connect.modules.concierge.domain.lead import (
    CallDetails,
    Lead,
    validate_call_details,
    validate_lead,
)
from connect.modules.concierge.domain.rate_limit import SlidingWindowLimiter
from connect.modules.concierge.domain.slots import (
    SLOT_MINUTES,
    find_open_slot,
    open_slots,
    today_label,
)
from connect.modules.concierge.infrastructure.email_notifier import EmailLeadNotifier
from connect.modules.concierge.tests.fakes import (
    FakeLanguageModel,
    ManualClock,
    MemoryEmailSender,
    MemoryNotifier,
    UnconfiguredLanguageModel,
    calls,
    says,
)
from connect.platform.common.errors import RateLimitedError

# Thursday 10:00 in US Eastern time.
NOW = datetime(2026, 11, 12, 15, 0, tzinfo=UTC)
VISITOR = "203.0.113.5"
REFERENCE = UUID("aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa")


def _handlers(
    model: FakeLanguageModel | UnconfiguredLanguageModel,
    notifier: MemoryNotifier | None = None,
    clock: ManualClock | None = None,
) -> ConciergeHandlers:
    return build_handlers(
        model=model,
        notifier=notifier or MemoryNotifier(),
        clock=clock or ManualClock(NOW),
    )


async def _chat(handlers: ConciergeHandlers, client_key: str = VISITOR) -> list[ChatEvent]:
    command = ChatCommand(messages=(("user", "Hello"),), client_key=client_key)
    return [event async for event in handlers.chat.open(command)]


def _names(events: list[ChatEvent]) -> list[str]:
    return [event.name for event in events]


def _lead_command(**changes: str) -> SubmitLeadCommand:
    fields = {
        "name": "Test Visitor",
        "email": "visitor@example.test",
        "company": "Example Co",
        "message": "Please get in touch.",
        "website": "",
        "client_key": VISITOR,
    }
    fields.update(changes)
    return SubmitLeadCommand(**fields)


def test_history_is_trimmed_and_cut_to_each_role_limit() -> None:
    history = validate_history(
        [
            ("user", "  Hi  "),
            ("assistant", "a" * 4500),
            ("assistant", "   "),
            ("user", "u" * 2500),
        ]
    )
    assert history == [
        ChatMessage(role="user", content="Hi"),
        ChatMessage(role="assistant", content="a" * 4000),
        ChatMessage(role="user", content="u" * 2000),
    ]


@pytest.mark.parametrize(
    "messages",
    [
        [],
        [("user", "Hi")] * 31,
        [("assistant", "Hi")],
        [("user", "Hi"), ("assistant", "Hello")],
        [("system", "Hi")],
        [("user", "   ")],
    ],
)
def test_history_that_cannot_be_read_is_rejected(messages: list[tuple[str, str]]) -> None:
    with pytest.raises(ConciergeInputError):
        validate_history(messages)


def test_next_open_slots_respect_notice_and_business_hours() -> None:
    slots = open_slots(NOW)
    assert [slot.label for slot in slots] == [
        "Thu, Nov 12, 12:00 PM ET",
        "Thu, Nov 12, 12:30 PM ET",
        "Thu, Nov 12, 1:00 PM ET",
        "Thu, Nov 12, 1:30 PM ET",
        "Thu, Nov 12, 2:00 PM ET",
        "Thu, Nov 12, 2:30 PM ET",
    ]
    assert slots[0].day == "2026-11-12"
    assert slots[0].time == "12:00"
    assert today_label(NOW) == "Thu, Nov 12, 2026"

    evening = datetime(2026, 11, 13, 1, 0, tzinfo=UTC)
    assert open_slots(evening)[0].label == "Fri, Nov 13, 9:00 AM ET"


def test_a_day_lists_every_open_time_on_weekdays_inside_two_weeks() -> None:
    tuesday = open_slots(NOW, date(2026, 11, 17))
    assert len(tuesday) == 16
    assert tuesday[0].label == "Tue, Nov 17, 9:00 AM ET"
    assert tuesday[-1].label == "Tue, Nov 17, 4:30 PM ET"
    assert len(open_slots(NOW, date(2026, 11, 12))) == 10
    assert len(open_slots(NOW, date(2026, 11, 26))) == 16
    assert open_slots(NOW, date(2026, 11, 14)) == []
    assert open_slots(NOW, date(2026, 11, 27)) == []
    assert open_slots(NOW, date(2026, 11, 11)) == []


def test_a_requested_time_must_be_an_open_future_slot() -> None:
    slot = find_open_slot(NOW, "2026-11-17", "14:00")
    assert slot is not None
    assert slot.label == "Tue, Nov 17, 2:00 PM ET"
    assert find_open_slot(NOW, "2026-11-17", "14:15") is None
    assert find_open_slot(NOW, "2026-11-17", "17:00") is None
    assert find_open_slot(NOW, "2026-11-12", "09:00") is None
    assert find_open_slot(NOW, "2026-11-14", "10:00") is None
    assert find_open_slot(NOW, "17/11/2026", "14:00") is None
    assert find_open_slot(NOW, "2026-13-40", "14:00") is None
    assert find_open_slot(NOW, None, None) is None


def test_lead_rules() -> None:
    lead = validate_lead(name="  Test Visitor ", email=" visitor@example.test ")
    assert lead.name == "Test Visitor"
    assert lead.email == "visitor@example.test"
    assert validate_lead(name="Test Visitor", phone="(555) 010-0199").phone == "(555) 010-0199"
    assert len(validate_lead(name="n" * 300, email="visitor@example.test").name) == 120
    with pytest.raises(ConciergeInputError):
        validate_lead(name=None, email="visitor@example.test")
    with pytest.raises(ConciergeInputError):
        validate_lead(name="Test Visitor", email="not-an-email")
    with pytest.raises(ConciergeInputError):
        validate_lead(name="Test Visitor", phone="12345")
    with pytest.raises(ConciergeInputError):
        validate_lead(name="Test Visitor", phone="(555) 010-0199", require_email=True)


def test_a_call_request_needs_a_name_and_a_valid_email() -> None:
    details = validate_call_details(name="Test Visitor", email="visitor@example.test")
    assert details.email == "visitor@example.test"
    with pytest.raises(ConciergeInputError):
        validate_call_details(name="", email="visitor@example.test")
    with pytest.raises(ConciergeInputError):
        validate_call_details(name="Test Visitor", email=None)


def test_limiter_allows_a_fixed_number_per_window_and_key() -> None:
    clock = ManualClock(NOW)
    limiter = SlidingWindowLimiter(limit=2, window=timedelta(minutes=1), clock=clock)
    assert limiter.allow("a") is True
    assert limiter.allow("a") is True
    assert limiter.allow("a") is False
    assert limiter.allow("b") is True
    clock.advance(timedelta(seconds=61))
    assert limiter.allow("a") is True


def test_sse_frames() -> None:
    delta = encode_frame(ChatEvent.delta("Hi\nthere"))
    assert delta == 'event: delta\ndata: {"text": "Hi\\nthere"}\n\n'
    assert encode_frame(ChatEvent.done()) == "event: done\ndata: {}\n\n"
    slots = encode_frame(ChatEvent.slots(["Tue, Nov 17, 2:00 PM ET"]))
    assert slots == 'event: slots\ndata: {"slots": [{"label": "Tue, Nov 17, 2:00 PM ET"}]}\n\n'


async def test_tool_loop_streams_text_runs_the_tool_and_finishes() -> None:
    model = FakeLanguageModel(
        [LlmTextDelta(text="Sure. "), *calls("show_section", {"section": "employees"})],
        says("Sam and Jess are on screen."),
    )
    events = await _chat(_handlers(model))
    assert events == [
        ChatEvent.delta("Sure. "),
        ChatEvent.action("employees"),
        ChatEvent.delta("Sam and Jess are on screen."),
        ChatEvent.done(),
    ]
    assert model.conversation.tool_results == [
        LlmToolResult(
            call_id="call-show_section",
            content="The page has moved to that section.",
        )
    ]
    assert model.messages == [LlmMessage(role="user", content="Hello")]
    assert [tool.name for tool in model.tools] == [
        "show_section",
        "save_lead",
        "get_open_slots",
        "book_call",
    ]
    assert "Connect Answer" in model.system


async def test_an_unknown_section_is_an_error_result_and_no_action() -> None:
    model = FakeLanguageModel(calls("show_section", {"section": "pricing"}), says("Sorry."))
    events = await _chat(_handlers(model))
    assert _names(events) == ["delta", "done"]
    assert model.conversation.tool_results[0].is_error is True


async def test_the_loop_stops_after_five_model_turns() -> None:
    model = FakeLanguageModel(*[calls("show_section", {"section": "team"}) for _ in range(8)])
    events = await _chat(_handlers(model))
    assert _names(events) == ["action"] * 5 + ["done"]
    assert model.conversation.turns_started == 5


async def test_save_lead_tells_the_team_and_the_page() -> None:
    notifier = MemoryNotifier()
    model = FakeLanguageModel(
        calls(
            "save_lead",
            {"name": "Test Visitor", "email": "visitor@example.test", "company": "Example Co"},
        ),
        says("The team has it."),
    )
    events = await _chat(_handlers(model, notifier))
    assert _names(events) == ["lead_saved", "delta", "done"]
    assert notifier.leads == [
        (
            "chat",
            Lead(
                name="Test Visitor",
                email="visitor@example.test",
                phone="",
                company="Example Co",
                interest="",
                message="",
            ),
        )
    ]


async def test_save_lead_without_contact_details_is_an_error_result() -> None:
    notifier = MemoryNotifier()
    model = FakeLanguageModel(calls("save_lead", {"name": "Test Visitor"}), says("I need more."))
    events = await _chat(_handlers(model, notifier))
    assert _names(events) == ["delta", "done"]
    assert model.conversation.tool_results[0].is_error is True
    assert notifier.leads == []


async def test_a_lead_that_cannot_be_delivered_is_not_reported_as_saved() -> None:
    model = FakeLanguageModel(
        calls("save_lead", {"name": "Test Visitor", "email": "visitor@example.test"}),
        says("That did not go through."),
    )
    events = await _chat(_handlers(model, MemoryNotifier(fail=True)))
    assert _names(events) == ["delta", "done"]
    result = model.conversation.tool_results[0]
    assert result.is_error is True
    assert CONTACT_EMAIL in result.content
    assert CONTACT_PHONE in result.content


async def test_get_open_slots_shows_buttons_and_tells_the_model_the_times() -> None:
    model = FakeLanguageModel(calls("get_open_slots", {}), says("Here are the next open times."))
    events = await _chat(_handlers(model))
    assert _names(events) == ["slots", "delta", "done"]
    assert events[0].data == {
        "slots": [
            {"label": "Thu, Nov 12, 12:00 PM ET"},
            {"label": "Thu, Nov 12, 12:30 PM ET"},
            {"label": "Thu, Nov 12, 1:00 PM ET"},
            {"label": "Thu, Nov 12, 1:30 PM ET"},
            {"label": "Thu, Nov 12, 2:00 PM ET"},
            {"label": "Thu, Nov 12, 2:30 PM ET"},
        ]
    }
    told = json.loads(model.conversation.tool_results[0].content)
    assert told["today"] == "Thu, Nov 12, 2026"
    assert told["slots"][0] == {
        "date": "2026-11-12",
        "time": "12:00",
        "label": "Thu, Nov 12, 12:00 PM ET",
    }


async def test_get_open_slots_for_a_closed_day_shows_no_buttons() -> None:
    model = FakeLanguageModel(calls("get_open_slots", {"date": "2026-11-14"}), says("None."))
    events = await _chat(_handlers(model))
    assert _names(events) == ["delta", "done"]
    assert model.conversation.tool_results[0].is_error is False
    assert "No open times that day" in model.conversation.tool_results[0].content


async def test_book_call_requests_an_open_time() -> None:
    notifier = MemoryNotifier()
    model = FakeLanguageModel(
        calls(
            "book_call",
            {
                "date": "2026-11-17",
                "time": "14:00",
                "name": "Test Visitor",
                "email": "visitor@example.test",
            },
        ),
        says("Requested."),
    )
    events = await _chat(_handlers(model, notifier))
    assert events[0] == ChatEvent.booked("Tue, Nov 17, 2:00 PM ET")
    assert _names(events) == ["booked", "delta", "done"]
    slot, details = notifier.call_requests[0]
    assert (slot.day, slot.time) == ("2026-11-17", "14:00")
    assert details == CallDetails(
        name="Test Visitor",
        email="visitor@example.test",
        phone="",
        company="",
        topic="",
    )


@pytest.mark.parametrize(
    ("day", "time_of_day", "email"),
    [
        ("2026-11-17", "14:15", "visitor@example.test"),
        ("2026-11-11", "14:00", "visitor@example.test"),
        ("2026-11-17", "14:00", "not-an-email"),
    ],
)
async def test_book_call_rejects_closed_times_and_bad_details(
    day: str,
    time_of_day: str,
    email: str,
) -> None:
    notifier = MemoryNotifier()
    model = FakeLanguageModel(
        calls("book_call", {"date": day, "time": time_of_day, "name": "Test", "email": email}),
        says("Let me check again."),
    )
    events = await _chat(_handlers(model, notifier))
    assert _names(events) == ["delta", "done"]
    assert model.conversation.tool_results[0].is_error is True
    assert notifier.call_requests == []


async def test_chat_without_a_configured_model_is_one_error_event() -> None:
    events = await _chat(_handlers(UnconfiguredLanguageModel()))
    assert events == [ChatEvent.error(CHAT_UNAVAILABLE)]
    assert CONTACT_EMAIL in CHAT_UNAVAILABLE
    assert CONTACT_PHONE in CHAT_UNAVAILABLE


async def test_model_failures_become_friendly_error_events() -> None:
    busy = await _chat(_handlers(FakeLanguageModel(LlmRateLimited("busy"))))
    assert busy == [ChatEvent.error(CHAT_BUSY)]
    down = await _chat(_handlers(FakeLanguageModel(LlmError("down"))))
    assert down == [ChatEvent.error(CHAT_UNAVAILABLE)]


async def test_an_unparseable_turn_is_reissued_a_limited_number_of_times() -> None:
    recovered = FakeLanguageModel(LlmMalformedOutput("bad"), says("Recovered."))
    assert _names(await _chat(_handlers(recovered))) == ["delta", "done"]
    assert recovered.conversation.turns_started == 2

    stuck = FakeLanguageModel(*[LlmMalformedOutput("bad") for _ in range(3)])
    assert await _chat(_handlers(stuck)) == [ChatEvent.error(CHAT_UNAVAILABLE)]


async def test_a_refusal_points_to_the_team() -> None:
    model = FakeLanguageModel([LlmTurnEnd(stop_reason="refusal")])
    assert await _chat(_handlers(model)) == [ChatEvent.delta(CHAT_DECLINED), ChatEvent.done()]


def test_chat_is_limited_per_caller_before_the_stream_starts() -> None:
    clock = ManualClock(NOW)
    handlers = _handlers(FakeLanguageModel(), clock=clock)
    command = ChatCommand(messages=(("user", "Hello"),), client_key=VISITOR)
    for _ in range(30):
        handlers.chat.open(command)
    with pytest.raises(RateLimitedError):
        handlers.chat.open(command)
    handlers.chat.open(ChatCommand(messages=(("user", "Hello"),), client_key="198.51.100.7"))
    clock.advance(timedelta(minutes=10, seconds=1))
    handlers.chat.open(command)


def test_chat_rejects_unreadable_history_before_the_stream_starts() -> None:
    handlers = _handlers(FakeLanguageModel())
    with pytest.raises(ConciergeInputError):
        handlers.chat.open(ChatCommand(messages=(("assistant", "Hello"),), client_key=VISITOR))


async def test_contact_form_lead_is_delivered() -> None:
    notifier = MemoryNotifier()
    await _handlers(FakeLanguageModel(), notifier).submit_lead.execute(_lead_command())
    assert notifier.leads == [
        (
            "contact_form",
            Lead(
                name="Test Visitor",
                email="visitor@example.test",
                phone="",
                company="Example Co",
                interest="",
                message="Please get in touch.",
            ),
        )
    ]


async def test_contact_form_honeypot_is_accepted_and_dropped() -> None:
    notifier = MemoryNotifier()
    handlers = _handlers(FakeLanguageModel(), notifier)
    await handlers.submit_lead.execute(_lead_command(website="https://spam.example.test"))
    assert notifier.leads == []


async def test_contact_form_needs_a_name_and_a_valid_email() -> None:
    handlers = _handlers(FakeLanguageModel())
    with pytest.raises(ConciergeInputError):
        await handlers.submit_lead.execute(_lead_command(name=" "))
    with pytest.raises(ConciergeInputError):
        await handlers.submit_lead.execute(_lead_command(email=""))
    with pytest.raises(ConciergeInputError):
        await handlers.submit_lead.execute(_lead_command(email="not-an-email"))


async def test_contact_form_reports_when_the_team_cannot_be_told() -> None:
    handlers = _handlers(FakeLanguageModel(), MemoryNotifier(fail=True))
    with pytest.raises(LeadDeliveryError) as raised:
        await handlers.submit_lead.execute(_lead_command())
    assert CONTACT_EMAIL in raised.value.message
    assert CONTACT_PHONE in raised.value.message


async def test_submissions_are_limited_per_caller() -> None:
    handlers = _handlers(FakeLanguageModel())
    for _ in range(5):
        await handlers.submit_lead.execute(_lead_command())
    with pytest.raises(RateLimitedError):
        await handlers.submit_lead.execute(_lead_command())


def test_email_notifier_sends_to_the_configured_recipient() -> None:
    sender = MemoryEmailSender()
    notifier = EmailLeadNotifier(sender=sender, to="leads@example.test")
    lead = validate_lead(name="Test\nVisitor", email="visitor@example.test")
    notifier.lead_received(reference=REFERENCE, source="chat", lead=lead)
    to, subject, body = sender.sent[0]
    assert to == "leads@example.test"
    assert subject == "New website lead: Test Visitor"
    assert "Email: visitor@example.test" in body
    assert str(REFERENCE) in body


def test_email_notifier_fails_without_a_recipient_or_a_working_sender() -> None:
    class BrokenEmailSender:
        def send(self, *, to: str, subject: str, body: str) -> str:
            del to, subject, body
            raise OSError("mail server is down")

    lead = validate_lead(name="Test Visitor", email="visitor@example.test")
    sender = MemoryEmailSender()
    with pytest.raises(LeadDeliveryError):
        EmailLeadNotifier(sender=sender, to="").lead_received(
            reference=REFERENCE, source="chat", lead=lead
        )
    assert sender.sent == []
    with pytest.raises(LeadDeliveryError):
        EmailLeadNotifier(sender=BrokenEmailSender(), to="leads@example.test").lead_received(
            reference=REFERENCE, source="chat", lead=lead
        )


def test_prompt_carries_the_approved_facts() -> None:
    prompt = concierge_system_prompt()
    for expected in (
        "Say you're an AI",
        "Never ask for patient information",
        "Dave Patel, Founder and CEO",
        "Sarvesh Patel, Chief Operating Officer and Chief Information Officer",
        "Steven Baker, Vice President of Business Development: more than 40 years in DME",
        "Milan Kalola, Vice President of Client Services",
        "over 55 years",
        "AI employees are not limited to healthcare",
        "Never turn a visitor away because their business is not in healthcare",
        "Compliance Coach (In pilot)",
        "Referral Partner Outreach (In pilot)",
        "Voice Agent (In pilot)",
        "Order Processor (Next up)",
        "23 roles",
        "Document Sorter (Roadmap)",
        "Opportunity Finder (Roadmap)",
        "The website chat is not a product Connect Answer sells",
        "Joseph Pignataro, HomeSleep LLC",
        "Lisa Cummings, Regional Home Care",
        CONTACT_EMAIL,
        CONTACT_PHONE,
        CONTACT_TOLL_FREE,
    ):
        assert expected in prompt
    for removed in (
        "Healthcare Efficiency",
        "www.connectanswer.com",
        "https://connectanswer.com",
        "medical businesses only",
    ):
        assert removed not in prompt


def test_concierge_tools_are_registered_for_the_concierge_only() -> None:
    registry = concierge_tool_registry()
    assert [tool.name for tool in registry.tools_for(CONCIERGE)] == [
        "show_section",
        "save_lead",
        "get_open_slots",
        "book_call",
    ]
    assert registry.tools_for("sales") == []
    assert CALL_MINUTES == SLOT_MINUTES
