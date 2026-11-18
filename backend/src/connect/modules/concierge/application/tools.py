"""The concierge's tools. Model inputs are validated here before anything acts on them."""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime

from connect.ai.tools.concierge import (
    BOOK_CALL,
    CONCIERGE,
    CONCIERGE_TOOL_SCHEMAS,
    GET_OPEN_SLOTS,
    SAVE_LEAD,
    SECTIONS,
    SHOW_SECTION,
    concierge_tool_registry,
)
from connect.integrations.ports import LlmToolCall, LlmToolSpec
from connect.modules.concierge.application.desk import ConciergeLimits, LeadDesk
from connect.modules.concierge.application.events import ChatEvent
from connect.modules.concierge.domain.contact import CONTACT_FALLBACK
from connect.modules.concierge.domain.errors import ConciergeInputError, LeadDeliveryError
from connect.modules.concierge.domain.lead import validate_call_details, validate_lead
from connect.modules.concierge.domain.slots import (
    find_open_slot,
    open_slots,
    parse_day,
    today_label,
)

_TOO_MANY = f"Too many submissions. Ask them to contact the team at {CONTACT_FALLBACK}."
_NOT_SENT = (
    "The details could not be sent to the team. Tell the visitor it did not go through "
    f"and ask them to contact the team at {CONTACT_FALLBACK}."
)
_NOT_OPEN = "That time isn't open. Use a date and time exactly as get_open_slots returned them."


@dataclass(frozen=True, slots=True)
class ToolOutcome:
    """What the model is told, plus the events the visitor's page receives."""

    content: str
    is_error: bool = False
    events: tuple[ChatEvent, ...] = ()


def _failed(content: str) -> ToolOutcome:
    return ToolOutcome(content=content, is_error=True)


class ConciergeTools:
    def __init__(
        self,
        desk: LeadDesk,
        limits: ConciergeLimits,
        clock: Callable[[], datetime],
    ) -> None:
        self._desk = desk
        self._limits = limits
        self._clock = clock

    def specs(self) -> list[LlmToolSpec]:
        return [
            LlmToolSpec(
                name=tool.name,
                description=tool.description,
                input_schema=CONCIERGE_TOOL_SCHEMAS[tool.name],
            )
            for tool in concierge_tool_registry().tools_for(CONCIERGE)
        ]

    async def run(self, call: LlmToolCall, *, client_key: str) -> ToolOutcome:
        if call.name == SHOW_SECTION:
            return self._show_section(call.arguments)
        if call.name == SAVE_LEAD:
            return await self._save_lead(call.arguments, client_key)
        if call.name == GET_OPEN_SLOTS:
            return self._get_open_slots(call.arguments)
        if call.name == BOOK_CALL:
            return await self._book_call(call.arguments, client_key)
        return _failed("Unknown tool.")

    def _show_section(self, arguments: Mapping[str, object]) -> ToolOutcome:
        section = arguments.get("section")
        if not isinstance(section, str) or section not in SECTIONS:
            return _failed("Unknown section.")
        return ToolOutcome(
            content="The page has moved to that section.",
            events=(ChatEvent.action(section),),
        )

    async def _save_lead(self, arguments: Mapping[str, object], client_key: str) -> ToolOutcome:
        if not self._limits.submissions.allow(client_key):
            return _failed(_TOO_MANY)
        try:
            lead = validate_lead(
                name=arguments.get("name"),
                email=arguments.get("email"),
                phone=arguments.get("phone"),
                company=arguments.get("company"),
                interest=arguments.get("interest"),
            )
            await self._desk.submit_lead(lead, "chat")
        except ConciergeInputError as exc:
            return _failed(exc.message)
        except LeadDeliveryError:
            return _failed(_NOT_SENT)
        return ToolOutcome(
            content="Saved. The team has the details.",
            events=(ChatEvent.lead_saved(),),
        )

    def _get_open_slots(self, arguments: Mapping[str, object]) -> ToolOutcome:
        now = self._clock()
        day = parse_day(arguments.get("date"))
        slots = open_slots(now, day)
        today = today_label(now)
        if not slots:
            advice = (
                "No open times that day. Offer to check another weekday in the next two weeks."
                if day is not None
                else "No open times right now. Offer a callback with save_lead instead."
            )
            return ToolOutcome(content=f"Today is {today}. {advice}")
        listed = [{"date": slot.day, "time": slot.time, "label": slot.label} for slot in slots]
        return ToolOutcome(
            content=json.dumps({"today": today, "slots": listed}),
            events=(ChatEvent.slots([slot.label for slot in slots]),),
        )

    async def _book_call(self, arguments: Mapping[str, object], client_key: str) -> ToolOutcome:
        if not self._limits.submissions.allow(client_key):
            return _failed(_TOO_MANY)
        slot = find_open_slot(self._clock(), arguments.get("date"), arguments.get("time"))
        if slot is None:
            return _failed(_NOT_OPEN)
        try:
            details = validate_call_details(
                name=arguments.get("name"),
                email=arguments.get("email"),
                phone=arguments.get("phone"),
                company=arguments.get("company"),
                topic=arguments.get("topic"),
            )
            await self._desk.request_call(slot, details)
        except ConciergeInputError as exc:
            return _failed(exc.message)
        except LeadDeliveryError:
            return _failed(_NOT_SENT)
        return ToolOutcome(
            content=f"Requested for {slot.label}. The team will confirm by email.",
            events=(ChatEvent.booked(slot.label),),
        )
