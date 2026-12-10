"""The AI agents with no database and no vendor: the local draft model behind the AI usage
meter, made-up records and in-memory proposals. An agent only drafts; nothing is carried out
until a person approves, once. Switched off per organization by default, and every step is
permission-checked and audited."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

import pytest

from connect.ai.agents.application import AgentDesk
from connect.ai.agents.domain import (
    SPECS,
    AgentKey,
    Gathered,
    Option,
    Outcome,
    Proposal,
    Status,
    clean_record_type,
)
from connect.ai.copilot.domain import Found
from connect.ai.metering.application import MeteredLanguageModel
from connect.ai.metering.domain import UsageCall
from connect.integrations.llm.local_drafts import DraftEchoModel
from connect.platform.audit import AuditRecord
from connect.platform.common.errors import (
    ConflictError,
    ConnectError,
    NotFoundError,
    PermissionDeniedError,
    ServiceUnavailableError,
    ValidationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
ME = UUID("33333333-3333-4333-8333-333333333333")
CONTACT = UUID("55555555-5555-4555-8555-555555555555")
ORDER = UUID("66666666-6666-4666-8666-666666666666")
NOW = datetime(2026, 12, 3, 15, tzinfo=UTC)
ALL_ON = frozenset(spec.employee for spec in SPECS.values())


class MemoryProposals:
    def __init__(self) -> None:
        self.rows: dict[UUID, Proposal] = {}

    async def add(self, proposal: Proposal) -> None:
        self.rows[proposal.id] = proposal

    save = add

    async def get(
        self, tenant_id: UUID, proposal_id: UUID, *, lock: bool = False
    ) -> Proposal | None:
        found = self.rows.get(proposal_id)
        return found if found and found.tenant_id == tenant_id else None

    async def page(
        self,
        tenant_id: UUID,
        *,
        agents: tuple[AgentKey, ...],
        status: Status | None,
        record_type: str,
        record_id: UUID | None,
        limit: int,
        offset: int,
    ) -> tuple[list[Proposal], int]:
        found = [
            p
            for p in self.rows.values()
            if p.tenant_id == tenant_id
            and p.agent in agents
            and (status is None or p.status == status)
            and (not record_type or p.record_type == record_type)
            and (record_id is None or p.record_id == record_id)
        ]
        found.sort(key=lambda p: p.asked_at, reverse=True)
        return found[offset : offset + limit], len(found)


class Levels:
    def __init__(self, levels: dict[str, int] | None = None, default: int = 2) -> None:
        self.levels = levels or {}
        self.default = default

    async def level(self, tenant_id: UUID, user_id: UUID, permission: str) -> int:
        return self.levels.get(permission, self.default)


class Recorder:
    def __init__(self) -> None:
        self.calls: list[UsageCall] = []

    def record(self, call: UsageCall) -> None:
        self.calls.append(call)


class Audit:
    def __init__(self) -> None:
        self.records: list[AuditRecord] = []

    async def record(self, entry: AuditRecord) -> None:
        self.records.append(entry)

    @property
    def actions(self) -> list[str]:
        return [r.action for r in self.records]


class FakeAgent:
    """Made-up facts about a made-up person; records what was carried out."""

    def __init__(self, gathered: Gathered, *, refuse: str = "") -> None:
        self.gathered = gathered
        self.refuse = refuse
        self.carried: list[tuple[UUID, str, str]] = []

    async def gather(
        self, tenant_id: UUID, user_id: UUID, record_type: str, record_id: UUID, instructions: str
    ) -> Gathered:
        return self.gathered

    async def carry_out(self, proposal: Proposal, *, by: UUID, choice: str, body: str) -> Outcome:
        if self.refuse:
            raise ConnectError(self.refuse)
        self.carried.append((by, choice, body))
        return Outcome(True, "thing", "t-1")


FACTS = (
    Found("order", "o-1", "Order 1001", "status open; type CPAP"),
    Found("coverage_policy", "p-1", "Policy with Example Health", "level primary"),
)
SUMMARY = Gathered(
    "Summary",
    FACTS,
    (),
    "Order 1001: status open. [R1] Policy with Example Health: primary. [R2] Unproven. [R9]",
)
INSURANCE = Gathered(
    "Insurance check",
    FACTS[1:],
    (Option("p-1", "Example Health (primary)", "Gold plan"),),
    "Ask Example Health (primary) whether the policy covers this person today.",
)
MESSAGE = Gathered(
    "Message to the person",
    (Found("contact", str(CONTACT), "The person", "agreed to texts: yes"),),
    (Option("text", "Text message", ""),),
    "Hello. Your delivery is on its way. [R1]",
)


def rig(
    *,
    on: frozenset[str] = ALL_ON,
    levels: Levels | None = None,
    model: bool = True,
    store: MemoryProposals | None = None,
) -> tuple[AgentDesk, dict[AgentKey, FakeAgent], MemoryProposals, Recorder, Audit]:
    agents: dict[AgentKey, FakeAgent] = {
        "summary": FakeAgent(SUMMARY),
        "insurance": FakeAgent(INSURANCE),
        "communication": FakeAgent(MESSAGE),
        "appointment": FakeAgent(Gathered("Appointment", (), (), "No free time.")),
    }
    store = store or MemoryProposals()
    recorder = Recorder()
    audit = Audit()
    metered = MeteredLanguageModel(
        DraftEchoModel(),
        recorder=recorder,
        provider="local",
        employee="ai_agents",
        feature="drafting",
        model_name="local-drafts",
    )
    desk = AgentDesk(
        store,
        agents=agents,
        access=levels or Levels(),
        switched_on=on,
        model=metered if model else None,
        model_name="local-drafts",
        audit=audit,
        now=lambda: NOW,
    )
    return desk, agents, store, recorder, audit


async def test_agents_are_off_until_switched_on() -> None:
    desk, _, store, _, _ = rig(on=frozenset())
    views = await desk.agents(TENANT, ME)
    assert {v.spec.key for v in views} == {"insurance", "appointment", "communication", "summary"}
    assert not any(v.on or v.can_ask or v.can_carry_out for v in views)
    with pytest.raises(PermissionDeniedError, match="not switched on"):
        await desk.ask(TENANT, ME, "summary", record_type="contact", record_id=CONTACT)
    assert store.rows == {}


async def test_one_agent_switched_on_leaves_the_others_off() -> None:
    desk, _, _, _, _ = rig(on=frozenset({"summary_agent"}))
    views = {v.spec.key: v for v in await desk.agents(TENANT, ME)}
    assert views["summary"].on and views["summary"].can_ask
    assert not views["insurance"].on
    with pytest.raises(PermissionDeniedError):
        await desk.ask(TENANT, ME, "insurance", record_type="contact", record_id=CONTACT)


async def test_summary_cites_only_given_facts_and_is_metered_and_audited() -> None:
    desk, agents, store, recorder, audit = rig()
    made = await desk.ask(TENANT, ME, "summary", record_type="contact", record_id=CONTACT)
    assert made.status == "waiting"
    assert "[R9]" not in made.body
    assert [c.record_id for c in made.citations] == ["o-1", "p-1"]
    assert store.rows[made.id] == made
    assert agents["summary"].carried == []
    assert len(recorder.calls) == 1
    assert recorder.calls[0].employee == "ai_agents"
    assert recorder.calls[0].feature == "drafting"
    assert audit.actions == ["ai_agents.proposal.made"]
    assert all("Example" not in str(v) for r in audit.records for v in r.detail.values())


async def test_nothing_is_carried_out_until_a_person_approves_once() -> None:
    desk, agents, _, _, audit = rig()
    made = await desk.ask(TENANT, ME, "summary", record_type="order", record_id=ORDER)
    done = await desk.approve(TENANT, ME, made.id, body="Order 1001 is open. [R1]")
    assert done.status == "done"
    assert done.decided_by == ME
    assert agents["summary"].carried == [(ME, "", "Order 1001 is open. [R1]")]
    with pytest.raises(ConflictError, match="already decided"):
        await desk.approve(TENANT, ME, made.id)
    with pytest.raises(ConflictError):
        await desk.turn_down(TENANT, ME, made.id, reason="late")
    assert audit.actions == ["ai_agents.proposal.made", "ai_agents.proposal.approved"]


async def test_an_insurance_check_needs_a_choice_from_the_options() -> None:
    desk, agents, _, _, _ = rig()
    made = await desk.ask(TENANT, ME, "insurance", record_type="contact", record_id=CONTACT)
    assert [o.key for o in made.options] == ["p-1"]
    with pytest.raises(ValidationError, match="choose one"):
        await desk.approve(TENANT, ME, made.id, choice="p-unknown")
    with pytest.raises(ValidationError, match="not sent anywhere"):
        await desk.approve(TENANT, ME, made.id, choice="p-1", body="changed")
    done = await desk.approve(TENANT, ME, made.id, choice="p-1")
    assert done.status == "done"
    assert agents["insurance"].carried[0][1] == "p-1"


async def test_message_words_are_edited_by_the_person_without_marks() -> None:
    desk, agents, _, _, _ = rig()
    made = await desk.ask(
        TENANT,
        ME,
        "communication",
        record_type="contact",
        record_id=CONTACT,
        instructions="Say the delivery is on its way",
    )
    assert "[R1]" not in made.body
    await desk.approve(TENANT, ME, made.id, choice="text", body="Hello, it ships today.")
    assert agents["communication"].carried == [(ME, "text", "Hello, it ships today.")]


async def test_a_refusal_is_kept_as_failed() -> None:
    desk, agents, _, _, _ = rig()
    agents["insurance"].refuse = "the payer did not answer"
    made = await desk.ask(TENANT, ME, "insurance", record_type="contact", record_id=CONTACT)
    done = await desk.approve(TENANT, ME, made.id, choice="p-1")
    assert done.status == "failed"
    assert done.problem == "the payer did not answer"


async def test_permissions_are_checked_for_asking_and_carrying_out() -> None:
    desk, _, _, _, _ = rig(levels=Levels({"ai_agents.summary": 1}))
    with pytest.raises(PermissionDeniedError, match="may not ask"):
        await desk.ask(TENANT, ME, "summary", record_type="contact", record_id=CONTACT)

    desk, _, _, _, _ = rig(levels=Levels({"contacts.see": 0}))
    with pytest.raises(PermissionDeniedError, match="may not look"):
        await desk.ask(TENANT, ME, "summary", record_type="contact", record_id=CONTACT)

    desk, agents, store, _, _ = rig(levels=Levels({"coverage.eligibility.run": 1}))
    made = await desk.ask(TENANT, ME, "insurance", record_type="contact", record_id=CONTACT)
    views = {v.spec.key: v for v in await desk.agents(TENANT, ME)}
    assert views["insurance"].can_ask and not views["insurance"].can_carry_out
    with pytest.raises(PermissionDeniedError):
        await desk.approve(TENANT, ME, made.id, choice="p-1")
    assert agents["insurance"].carried == []
    assert store.rows[made.id].status == "waiting"


async def test_proposals_are_listed_only_for_agents_the_person_may_see() -> None:
    desk, _, store, _, _ = rig()
    made = await desk.ask(TENANT, ME, "summary", record_type="contact", record_id=CONTACT)
    await desk.ask(TENANT, ME, "insurance", record_type="contact", record_id=CONTACT)
    hidden, _, _, _, _ = rig(levels=Levels({"ai_agents.summary": 0}), store=store)
    found, total = await hidden.proposals(TENANT, ME)
    assert total == 1 and found[0].agent == "insurance"
    with pytest.raises(NotFoundError):
        await hidden.proposal(TENANT, ME, made.id)


async def test_turning_down_needs_a_reason() -> None:
    desk, agents, _, _, audit = rig()
    made = await desk.ask(TENANT, ME, "summary", record_type="contact", record_id=CONTACT)
    with pytest.raises(ValidationError):
        await desk.turn_down(TENANT, ME, made.id, reason="  ")
    done = await desk.turn_down(TENANT, ME, made.id, reason="Not needed")
    assert done.status == "turned_down"
    assert agents["summary"].carried == []
    assert audit.actions[-1] == "ai_agents.proposal.turned_down"


async def test_no_model_means_no_draft() -> None:
    desk, _, _, _, _ = rig(model=False)
    with pytest.raises(ServiceUnavailableError):
        await desk.ask(TENANT, ME, "summary", record_type="contact", record_id=CONTACT)


def test_only_contacts_and_orders_can_be_asked_about() -> None:
    assert clean_record_type("order") == "order"
    with pytest.raises(ValidationError):
        clean_record_type("invoice")
