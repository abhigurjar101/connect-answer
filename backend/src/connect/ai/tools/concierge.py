"""Website concierge tools. Metadata and input schemas only; the concierge module acts on them."""

from collections.abc import Mapping

from connect.ai.prompts.concierge import CALL_MINUTES
from connect.ai.tools.registry import ToolRegistry, ToolSpec

CONCIERGE = "website_concierge"

SHOW_SECTION = "show_section"
SAVE_LEAD = "save_lead"
GET_OPEN_SLOTS = "get_open_slots"
BOOK_CALL = "book_call"

SECTIONS = (
    "employees",
    "platform",
    "rollout",
    "trust",
    "clients",
    "team",
    "contact",
)

_ALLOWED = frozenset({CONCIERGE})

_TOOLS = (
    ToolSpec(
        name=SHOW_SECTION,
        description=(
            "Scroll the visitor's page to a section. employees shows the AI employees by "
            "workflow, platform shows the DME software modules, rollout shows how adoption "
            "works, trust shows security, clients shows customer feedback, team shows "
            "leadership, contact shows the contact form."
        ),
        allowed_employees=_ALLOWED,
    ),
    ToolSpec(
        name=SAVE_LEAD,
        description=(
            "Send a visitor's contact details to the Connect Answer team, after they've asked "
            "to be contacted. Needs a name plus an email or phone number. Never include patient "
            "information."
        ),
        allowed_employees=_ALLOWED,
    ),
    ToolSpec(
        name=GET_OPEN_SLOTS,
        description=(
            f"Find open {CALL_MINUTES}-minute call times with the Connect Answer team (US "
            "Eastern time, weekdays). Without a date it returns the next few open times; with "
            "a date it returns every open time that day. The visitor sees the times as buttons."
        ),
        allowed_employees=_ALLOWED,
    ),
    ToolSpec(
        name=BOOK_CALL,
        description=(
            "Request an open call time after the visitor has picked it and given their name "
            "and email. Returns an error if the time isn't open. The team confirms the call by "
            "email. Never include patient information."
        ),
        allowed_employees=_ALLOWED,
    ),
)

CONCIERGE_TOOL_SCHEMAS: Mapping[str, Mapping[str, object]] = {
    SHOW_SECTION: {
        "type": "object",
        "properties": {"section": {"type": "string", "enum": list(SECTIONS)}},
        "required": ["section"],
    },
    SAVE_LEAD: {
        "type": "object",
        "properties": {
            "name": {"type": "string"},
            "email": {"type": "string"},
            "phone": {"type": "string"},
            "company": {"type": "string"},
            "interest": {
                "type": "string",
                "description": "What they want help with, in a few words.",
            },
        },
        "required": ["name"],
    },
    GET_OPEN_SLOTS: {
        "type": "object",
        "properties": {"date": {"type": "string", "description": "Optional day as YYYY-MM-DD."}},
    },
    BOOK_CALL: {
        "type": "object",
        "properties": {
            "date": {"type": "string", "description": "YYYY-MM-DD."},
            "time": {
                "type": "string",
                "description": "HH:MM in 24-hour Eastern time, e.g. 14:00 for 2:00 PM.",
            },
            "name": {"type": "string"},
            "email": {"type": "string"},
            "phone": {"type": "string"},
            "company": {"type": "string"},
            "topic": {
                "type": "string",
                "description": "What they want to discuss, in a few words.",
            },
        },
        "required": ["date", "time", "name", "email"],
    },
}


def register_concierge_tools(registry: ToolRegistry) -> None:
    for spec in _TOOLS:
        registry.register(spec)


def concierge_tool_registry() -> ToolRegistry:
    registry = ToolRegistry()
    register_concierge_tools(registry)
    return registry
