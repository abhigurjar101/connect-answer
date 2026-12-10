"""The policy-to-rule assistant: requirements keep only exact quotes, a regression over the
organization's golden cases runs before anything is sent, and the draft goes to `rules`
through its port, where a person approves it. Invented policies and facts only."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from connect.modules.knowledge.application.assistant import PolicyRuleAssistant
from connect.modules.knowledge.application.library import LibraryService
from connect.modules.knowledge.application.sources import OrgSourceService
from connect.modules.knowledge.domain.library import Item
from connect.modules.knowledge.domain.policy_rules import (
    GoldenCase,
    clean_policy_checks,
    evaluate,
    quote_found,
    regression,
    requirement_of,
)
from connect.modules.knowledge.domain.sources import SourceDraft
from connect.modules.knowledge.infrastructure.local_reader import LocalPolicyReader
from connect.modules.knowledge.tests.fakes import (
    Clock,
    FakeReader,
    FakeRules,
    FixedParser,
    MemoryLibraryStore,
    MemoryOrgStore,
    MemorySnapshots,
)
from connect.platform.common.errors import ConflictError, ValidationError

TENANT = UUID("d4d4d4d4-0000-4000-8000-0000000000c1")
LEAD = UUID("d4d4d4d4-0000-4000-8000-0000000000a1")
POLICY = (
    "A positive airway pressure device is covered when the apnea hypopnea index is at least 15"
    " events per hour. The treating practitioner must document a face-to-face evaluation"
    " before the sleep test."
)
AHI = {
    "key": "ahi",
    "label": "AHI of at least 15",
    "fact": "ahi",
    "operator": "at_least",
    "value": 15,
    "quote": "apnea hypopnea index is at least 15  events per hour",
}
VISIT = {
    "key": "visit",
    "label": "Face-to-face evaluation before the test",
    "fact": "face_to_face_before_test",
    "operator": "yes",
    "quote": "must document a face-to-face evaluation before the sleep test",
}
INVENTED = {
    "key": "invented",
    "label": "Ninety day trial",
    "fact": "trial_days",
    "operator": "at_least",
    "value": 90,
    "quote": "after a ninety day trial",
}


def test_quotes_are_found_in_the_policys_own_words_only() -> None:
    assert quote_found(POLICY, "apnea   hypopnea index is at least 15")
    assert quote_found("the “sleep test”", '"sleep test"')
    assert not quote_found(POLICY, "after a ninety day trial")
    assert not quote_found(POLICY, "is")  # too short to count as a quote


def test_an_unknown_fact_is_never_a_pass() -> None:
    rules = (requirement_of(AHI), requirement_of(VISIT))
    assert evaluate(rules, {"ahi": 22, "face_to_face_before_test": "yes"}).verdict == "pass"
    assert evaluate(rules, {"ahi": 9, "face_to_face_before_test": True}).verdict == "fail"
    assert evaluate(rules, {"ahi": 22}).verdict == "review"
    with pytest.raises(ValidationError):
        requirement_of({**AHI, "value": None})
    with pytest.raises(ValidationError):
        requirement_of({**AHI, "operator": "roughly"})


def test_the_rules_kind_validator_checks_every_requirement() -> None:
    body = {
        "source": {"kind": "library", "ref": "x", "title": "PAP", "version": "1"},
        "requirements": [AHI],
    }
    assert clean_policy_checks(body)["requirements"][0]["fact"] == "ahi"
    with pytest.raises(ValidationError):
        clean_policy_checks({**body, "requirements": []})


def test_a_regression_passes_only_when_every_case_matches() -> None:
    at = datetime(2026, 12, 1, tzinfo=UTC)
    rules = (requirement_of(AHI),)
    case = GoldenCase(uuid4(), TENANT, "Severe", {"ahi": 30}, "pass", at, LEAD)
    assert regression(rules, [case], at).passed
    assert not regression(rules, [], at).passed
    wrong = GoldenCase(uuid4(), TENANT, "Mild", {"ahi": 5}, "pass", at, LEAD)
    assert regression(rules, [case, wrong], at).mismatches == 1


async def _published_policy(library: MemoryLibraryStore) -> tuple[UUID, str]:
    service = LibraryService(
        library,
        parsers={"cms_lcd": FixedParser([Item(key="L90001", title="PAP devices", text=POLICY)])},
        snapshots=MemorySnapshots(),
        now=Clock(),
    )
    release = await service.load_file("cms_lcd", b"zip", "lcd.zip", by="staff@example.test")
    await service.approve(release.id, by="lead@example.test", note="")
    await service.publish(release.id, by="lead@example.test")
    return release.id, "L90001"


async def test_a_proposal_keeps_quoted_requirements_is_tested_then_sent_to_rules() -> None:
    library, store, rules = MemoryLibraryStore(), MemoryOrgStore(), FakeRules()
    release_id, key = await _published_policy(library)
    assistant = PolicyRuleAssistant(
        store,
        library=library,
        reader=FakeReader([AHI, VISIT, INVENTED, {"fact": "x"}]),
        rules=rules,
        now=Clock(),
    )
    proposal = await assistant.propose_from_library(
        TENANT, LEAD, release_id, key, {"payer_id": "medicare", "hcpcs": "e0601"}
    )
    assert [r.key for r in proposal.requirements] == ["ahi", "visit"]
    assert len(proposal.dropped) == 2
    assert any("quote not in the policy" in d for d in proposal.dropped)
    assert proposal.scope == {"payer_id": "medicare", "hcpcs": "E0601"}
    with pytest.raises(ConflictError):
        await assistant.submit(TENANT, LEAD, proposal.id)  # not tested yet
    tested = await assistant.run_regression(TENANT, proposal.id)
    assert tested.regression is not None and not tested.regression.passed  # no cases
    with pytest.raises(ConflictError):
        await assistant.submit(TENANT, LEAD, proposal.id)
    await assistant.add_case(
        TENANT,
        LEAD,
        name="Qualifies",
        facts={"ahi": 20, "face_to_face_before_test": True},
        expected="pass",
        hcpcs="E0601",
    )
    await assistant.add_case(TENANT, LEAD, name="Low AHI", facts={"ahi": 4}, expected="fail")
    await assistant.add_case(
        TENANT, LEAD, name="Other code", facts={}, expected="pass", hcpcs="E1390"
    )
    tested = await assistant.run_regression(TENANT, proposal.id)
    assert tested.regression is not None and tested.regression.passed
    assert len(tested.regression.results) == 2
    sent = await assistant.submit(TENANT, LEAD, proposal.id)
    assert sent.state == "submitted" and sent.rule_set_id == rules.drafts[0]["id"]
    body = rules.drafts[0]["body"]
    assert [r["quote"] for r in body["requirements"]] == [
        "apnea hypopnea index is at least 15 events per hour",
        "must document a face-to-face evaluation before the sleep test",
    ]
    assert rules.drafts[0]["scope"] == {"payer_id": "medicare", "hcpcs": "E0601"}
    with pytest.raises(ConflictError):
        await assistant.discard(TENANT, proposal.id)


async def test_a_person_may_not_put_words_in_the_policys_mouth() -> None:
    library, store = MemoryLibraryStore(), MemoryOrgStore()
    release_id, key = await _published_policy(library)
    assistant = PolicyRuleAssistant(store, library=library, reader=FakeReader([AHI]), now=Clock())
    proposal = await assistant.propose_from_library(TENANT, LEAD, release_id, key, {})
    with pytest.raises(ValidationError):
        await assistant.revise(TENANT, proposal.id, [AHI, INVENTED], {})
    revised = await assistant.revise(
        TENANT, proposal.id, [AHI, VISIT], {"hcpcs": "E0601"}, name="PAP"
    )
    assert revised.state == "draft" and revised.name == "PAP" and len(revised.requirements) == 2


async def test_nothing_quotable_keeps_nothing() -> None:
    library, store = MemoryLibraryStore(), MemoryOrgStore()
    release_id, key = await _published_policy(library)
    assistant = PolicyRuleAssistant(
        store, library=library, reader=FakeReader([INVENTED]), now=Clock()
    )
    with pytest.raises(ValidationError):
        await assistant.propose_from_library(TENANT, LEAD, release_id, key, {})
    assert store.proposals_kept == {}


async def test_an_organizations_own_source_is_read_only_once_approved() -> None:
    store = MemoryOrgStore()
    sources = OrgSourceService(store, now=Clock())
    source = await sources.add(
        TENANT,
        LEAD,
        SourceDraft(title="PAP SOP", kind="sop", scope={"hcpcs": ["E0601"]}, text=POLICY),
    )
    assistant = PolicyRuleAssistant(store, reader=LocalPolicyReader(), now=Clock())
    with pytest.raises(ConflictError):
        await assistant.propose_from_source(TENANT, LEAD, source.id, {})
    await sources.submit(TENANT, LEAD, source.id)
    await sources.approve(TENANT, LEAD, source.id)
    proposal = await assistant.propose_from_source(TENANT, LEAD, source.id, {})
    assert proposal.reader == "local" and proposal.origin.kind == "organization"
    assert proposal.scope.get("hcpcs") == "E0601"
    assert all(quote_found(POLICY, r.quote) for r in proposal.requirements)
    assert all(r.severity == "review" for r in proposal.requirements)
