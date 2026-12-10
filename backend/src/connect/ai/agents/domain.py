"""The AI agents: insurance, appointment, communication and summary. Each only proposes.

An agent reads what the asking person may already see about one record (a contact or an
order), and drafts: which policy to ask the payer about, which free time to book, the words
of a text or an email, or a summary of the record with a mark ([R1]...) on every statement
naming the record it came from. A person then approves (choosing an option and changing
the words if they wish) and only then is the payer asked, the time booked, the message
sent or the summary saved as a note. A proposal is decided once.

Each agent is switched on per organization by Connect Answer, like Intake and Scribe, and
is off until then. Each has its own permission, and carrying a proposal out also needs the
owner's own permission (running an eligibility check, booking, sending, writing a note).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, get_args
from uuid import UUID

from connect.ai.copilot.domain import Citation, Found
from connect.platform.common.errors import ValidationError

AgentKey = Literal["insurance", "appointment", "communication", "summary"]
AGENT_KEYS: tuple[AgentKey, ...] = get_args(AgentKey)

Status = Literal["waiting", "done", "failed", "turned_down"]
STATUSES: tuple[Status, ...] = get_args(Status)

RECORD_TYPES = ("contact", "order")
MAX_INSTRUCTIONS = 500
MAX_BODY = 4000
MAX_TITLE = 200
_MARK = re.compile(r"\s*\[R\d{1,3}\]")


@dataclass(frozen=True, slots=True)
class AgentSpec:
    key: AgentKey
    employee: str
    """Its key in the AI employee list, which staff switch on per organization."""
    name: str
    role: str
    proposes: str
    action: str
    """What approving does, as a button says it."""
    permission: str
    """The agent's own permission: read to see its proposals, write to ask and decide."""
    reads: str
    """The owner's permission the person needs at read for the agent to look."""
    carries: str
    """The owner's permission the person needs at write to carry a proposal out."""
    needs_choice: bool
    edits_words: bool


SPECS: Mapping[AgentKey, AgentSpec] = {
    "insurance": AgentSpec(
        key="insurance",
        employee="insurance_agent",
        name="Insurance agent",
        role="Insurance checks",
        proposes=(
            "Reads a person's policies and the answers on file, and proposes which payer to ask."
        ),
        action="Ask the payer",
        permission="ai_agents.insurance",
        reads="coverage.see",
        carries="coverage.eligibility.run",
        needs_choice=True,
        edits_words=False,
    ),
    "appointment": AgentSpec(
        key="appointment",
        employee="appointment_agent",
        name="Appointment agent",
        role="Appointments",
        proposes="Finds free times for the right kind of appointment and proposes one.",
        action="Book this time",
        permission="ai_agents.appointment",
        reads="scheduling.see",
        carries="scheduling.change",
        needs_choice=True,
        edits_words=False,
    ),
    "communication": AgentSpec(
        key="communication",
        employee="communication_agent",
        name="Messages agent",
        role="Patient and customer messages",
        proposes="Drafts a text or an email to the person, in plain words, from what you ask.",
        action="Send",
        permission="ai_agents.communication",
        reads="contacts.see",
        carries="messaging.send",
        needs_choice=True,
        edits_words=True,
    ),
    "summary": AgentSpec(
        key="summary",
        employee="summary_agent",
        name="Summary agent",
        role="Record summaries",
        proposes="Summarizes a record from its orders, coverage, appointments and notes, "
        "naming where each line came from.",
        action="Save as a note",
        permission="ai_agents.summary",
        reads="contacts.see",
        carries="workqueue.change",
        needs_choice=False,
        edits_words=True,
    ),
}


@dataclass(frozen=True, slots=True)
class Option:
    """Something a person picks when approving: a policy, a free time, a channel."""

    key: str
    label: str
    detail: str = ""


@dataclass(frozen=True, slots=True)
class Gathered:
    """What an agent found about a record, and its own first draft, made by code."""

    title: str
    facts: tuple[Found, ...]
    options: tuple[Option, ...]
    draft: str
    """Written by code from the facts. The model may rewrite it; with no model's answer,
    this is the proposal."""


@dataclass(frozen=True, slots=True)
class Outcome:
    """What carrying out a proposal came to."""

    done: bool
    outcome_type: str = ""
    outcome_id: str = ""
    problem: str = ""


@dataclass(frozen=True, slots=True)
class Proposal:
    id: UUID
    tenant_id: UUID
    agent: AgentKey
    record_type: str
    record_id: UUID
    status: Status
    title: str
    body: str
    citations: tuple[Citation, ...]
    options: tuple[Option, ...]
    instructions: str
    asked_by: UUID
    asked_at: datetime
    model: str = ""
    decided_by: UUID | None = None
    decided_at: datetime | None = None
    choice: str = ""
    outcome_type: str = ""
    outcome_id: str = ""
    problem: str = ""


def agent_of(value: object) -> AgentKey:
    for key in AGENT_KEYS:
        if key == value:
            return key
    raise ValidationError(f"{str(value)[:40]} is not an AI agent")


def status_of(value: object) -> Status:
    for key in STATUSES:
        if key == value:
            return key
    raise ValidationError(f"{str(value)[:40]} is not a state of a proposal")


def clean_instructions(value: object) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > MAX_INSTRUCTIONS:
        raise ValidationError(f"say it in at most {MAX_INSTRUCTIONS} characters")
    return text


def clean_record_type(value: object) -> str:
    text = str(value or "").strip()
    if text not in RECORD_TYPES:
        raise ValidationError("an agent works on a contact or an order")
    return text


def without_marks(text: str) -> str:
    """The words with the record marks taken out, for a message that leaves."""
    return " ".join(_MARK.sub("", text).split())


def clean_words(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        raise ValidationError("the proposal has no words")
    if len(text) > MAX_BODY:
        raise ValidationError(f"the words can be at most {MAX_BODY} characters")
    return text


def draft_between(text: str) -> str:
    """The text between BEGIN DRAFT and END DRAFT, as the agents' prompt writes it."""
    start = text.find("BEGIN DRAFT")
    end = text.find("END DRAFT")
    if start < 0 or end < start:
        return ""
    return text[start + len("BEGIN DRAFT") : end].strip()
