"""Wave 3 (C0573): the policy assistant also drafts claim routing rows and custom checks
from an approved policy, each kept only when it quotes the policy word for word, and each a
draft for the organization's approver in `rules`. Invented policies only."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID, uuid4

import pytest

from connect.modules.knowledge.application.assistant import PolicyRuleAssistant
from connect.modules.knowledge.application.sources import OrgSourceService
from connect.modules.knowledge.domain.sources import SourceDraft
from connect.modules.knowledge.infrastructure.local_drafter import check_sentences, routing_rows
from connect.modules.knowledge.tests.fakes import Clock, MemoryOrgStore
from connect.platform.common.errors import ConflictError, ServiceUnavailableError, ValidationError

TENANT = UUID("d4d4d4d4-0000-4000-8000-0000000000c1")
LEAD = UUID("d4d4d4d4-0000-4000-8000-0000000000a1")
PROCEDURE = (
    "Claims for this sample payer must be submitted through the payer portal within 90 days."
    " The prescription must be signed within 30 days of the order. Paper claims are returned"
    " unpaid."
)


class LocalDrafter:
    kind = "local"

    async def routing_rows(self, title: str, text: str, payer_id: str) -> list[Mapping[str, Any]]:
        del title
        return [*routing_rows(text, payer_id), {"route": "paper_hcfa", "quote": "never said"}]

    async def custom_checks(self, title: str, text: str) -> list[Mapping[str, Any]]:
        del title
        found: list[Mapping[str, Any]] = [
            {
                "quote": sentence,
                "body": {"key": f"c{index}", "label": sentence[:80], "stage": 3},
            }
            for index, sentence in enumerate(check_sentences(text))
        ]
        return [*found, {"quote": "made up", "body": {"key": "x"}}]


class RecordingKinds:
    def __init__(self) -> None:
        self.routing: list[list[Mapping[str, Any]]] = []
        self.custom: list[tuple[Mapping[str, Any], Mapping[str, str]]] = []

    async def propose_routing(
        self, tenant_id: UUID, rows: Sequence[Mapping[str, Any]], *, note: str
    ) -> UUID:
        del tenant_id, note
        self.routing.append(list(rows))
        return uuid4()

    async def propose_custom(
        self, tenant_id: UUID, body: Mapping[str, Any], scope: Mapping[str, str], *, note: str
    ) -> UUID:
        del tenant_id, note
        if body.get("key") == "c1":
            raise ValidationError("a check needs a block")
        self.custom.append((body, scope))
        return uuid4()


async def _source(store: MemoryOrgStore, *, approve: bool) -> UUID:
    sources = OrgSourceService(store, now=Clock())
    made = await sources.add(
        TENANT,
        LEAD,
        SourceDraft(
            title="Sample payer SOP", kind="sop", scope={"hcpcs": ["E0601"]}, text=PROCEDURE
        ),
    )
    if approve:
        await sources.submit(TENANT, LEAD, made.id)
        await sources.approve(TENANT, LEAD, made.id)
    return made.id


async def test_routing_rows_are_drafted_only_from_quoted_sentences() -> None:
    store = MemoryOrgStore()
    kinds = RecordingKinds()
    assistant = PolicyRuleAssistant(store, now=Clock(), drafter=LocalDrafter(), kinds=kinds)
    unapproved = await _source(store, approve=False)
    with pytest.raises(ConflictError):
        await assistant.draft_other(TENANT, "routing", source_id=unapproved)
    source = await _source(store, approve=True)
    found = await assistant.draft_other(
        TENANT, "routing", source_id=source, scope={"payer_id": "P1"}
    )
    assert found.kept == 1 and len(found.rule_set_ids) == 1
    routes = [row["route"] for row in kinds.routing[0]]
    assert routes == ["portal"]
    assert all(row["payer_id"] == "P1" for row in kinds.routing[0])
    assert all("Policy:" in row["reason"] for row in kinds.routing[0])
    assert any("never said" in d for d in found.dropped)


async def test_custom_checks_are_drafts_and_a_body_that_does_not_fit_is_listed() -> None:
    store = MemoryOrgStore()
    kinds = RecordingKinds()
    assistant = PolicyRuleAssistant(store, now=Clock(), drafter=LocalDrafter(), kinds=kinds)
    source = await _source(store, approve=True)
    found = await assistant.draft_other(TENANT, "custom", source_id=source)
    assert found.kept == len(kinds.custom) >= 1
    assert all(str(b["description"]).startswith("Needs your review") for b, _ in kinds.custom)
    assert any("not usable" in d for d in found.dropped)
    assert any("made up" in d for d in found.dropped)
    assert all(scope == {"hcpcs": "E0601"} for _, scope in kinds.custom) or all(
        not scope for _, scope in kinds.custom
    )


async def test_drafting_needs_the_drafter_and_a_policy() -> None:
    store = MemoryOrgStore()
    with pytest.raises(ServiceUnavailableError):
        await PolicyRuleAssistant(store).draft_other(TENANT, "routing", source_id=uuid4())
    assistant = PolicyRuleAssistant(store, drafter=LocalDrafter(), kinds=RecordingKinds())
    with pytest.raises(ValidationError):
        await assistant.draft_other(TENANT, "routing")
