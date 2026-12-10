"""C0373, C0572, C0632, C0648, C0412, C0386: every organization source carries where the
original lives, its licence, schema, refresh and who may see it; a person not named is
refused as if it did not exist; a source known but not readable is an open dependency that
is never searched; plan and state filters narrow search. Invented data."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from connect.modules.knowledge.application.search import PolicySearch
from connect.modules.knowledge.application.sources import OrgSourceService
from connect.modules.knowledge.domain.jurisdictions import (
    jurisdiction_of,
    jurisdiction_terms,
    states_of,
)
from connect.modules.knowledge.domain.passages import Passage, SearchFilter, applies
from connect.modules.knowledge.domain.sources import (
    Governance,
    SourceDraft,
    Viewer,
    clean_governance,
)
from connect.modules.knowledge.tests.fakes import (
    Clock,
    FakeDocuments,
    FakeEmbedder,
    MemoryOrgStore,
)
from connect.platform.common.errors import (
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    ValidationError,
)

TENANT = UUID("e5e5e5e5-0000-4000-8000-0000000000c1")
LEAD = UUID("e5e5e5e5-0000-4000-8000-0000000000a1")
NAMED = UUID("e5e5e5e5-0000-4000-8000-0000000000a2")
STRANGER = UUID("e5e5e5e5-0000-4000-8000-0000000000a3")
TEXT = "Example Health Plan Gold pays for a PAP device after a 90 day trial."


class RefusingDocuments:
    async def text(self, tenant_id: UUID, document_id: UUID, by: UUID) -> str:
        raise PermissionDeniedError("this document is restricted")


def _service(store: MemoryOrgStore, documents: object | None = None) -> OrgSourceService:
    return OrgSourceService(
        store,
        documents=documents or FakeDocuments(TEXT),  # type: ignore[arg-type]
        embedder=FakeEmbedder(),
        now=Clock(),
    )


def _draft(governance: Governance | None = None, **scope: list[str]) -> SourceDraft:
    return SourceDraft(
        title="Example Health Plan PAP policy",
        kind="payer_policy",
        owner_user_id=LEAD,
        owner_name="Billing lead",
        scope={"payers": ["example-health-plan"], **scope},
        document_id=uuid4(),
        text=TEXT,
        governance=governance or Governance(),
    )


async def _approved(service: OrgSourceService, draft: SourceDraft) -> UUID:
    made = await service.add(TENANT, LEAD, draft)
    await service.submit(TENANT, LEAD, made.id)
    await service.approve(TENANT, LEAD, made.id)
    return made.id


def test_governance_is_cleaned_and_names_people_or_roles_only() -> None:
    clean = clean_governance(
        Governance(
            original_location="  https://example.test/policies/pap.pdf ",
            licence="Payer  contract  terms",
            refresh_cadence=" quarterly ",
            visible_to=(f"user:{NAMED}", "ROLE:billing", f"user:{NAMED}"),
        )
    )
    assert clean.original_location == "https://example.test/policies/pap.pdf"
    assert clean.licence == "Payer contract terms"
    assert clean.visible_to == (f"user:{NAMED}", "role:billing")
    for bad in (("team:x",), ("user:not-an-id",), ("role:",)):
        with pytest.raises(ValidationError):
            clean_governance(Governance(visible_to=bad))


async def test_a_person_not_named_is_refused_as_if_it_did_not_exist() -> None:
    store = MemoryOrgStore()
    service = _service(store)
    source_id = await _approved(
        service, _draft(Governance(visible_to=(f"user:{NAMED}", "role:billing")))
    )
    stranger = Viewer(STRANGER, frozenset({"intake"}))
    with pytest.raises(NotFoundError):
        await service.existing(TENANT, source_id, stranger)
    assert (await service.existing(TENANT, source_id, Viewer(NAMED))).id == source_id
    assert await service.existing(TENANT, source_id, Viewer(STRANGER, frozenset({"billing"})))
    assert (await service.existing(TENANT, source_id, Viewer(LEAD))).id == source_id  # owner
    search = PolicySearch(library=None, org=store)
    hidden = await search.search("trial", SearchFilter(), tenant_id=TENANT, viewer=stranger)
    shown = await search.search("trial", SearchFilter(), tenant_id=TENANT, viewer=Viewer(NAMED))
    system = await search.search("trial", SearchFilter(), tenant_id=TENANT)
    assert hidden.hits == () and system.hits == ()
    assert len(shown.hits) >= 1


async def test_a_known_but_unreadable_source_is_a_dependency_and_never_searched() -> None:
    store = MemoryOrgStore()
    service = _service(store)
    source_id = await _approved(service, _draft())
    search = PolicySearch(library=None, org=store)
    assert (await search.search("trial", SearchFilter(), tenant_id=TENANT)).hits
    marked = await service.record_access(
        TENANT, LEAD, source_id, "inaccessible", "the payer portal login lapsed"
    )
    assert marked.governance.access_state == "inaccessible"
    assert (await search.search("trial", SearchFilter(), tenant_id=TENANT)).hits == ()
    assert [s.id for s in await service.dependencies(TENANT)] == [source_id]
    await service.record_access(TENANT, LEAD, source_id, "accessible", "login renewed")
    assert (await search.search("trial", SearchFilter(), tenant_id=TENANT)).hits
    assert await service.dependencies(TENANT) == []
    actions = [h.action for h in await service.history(TENANT, source_id)]
    assert "recorded as not readable" in actions and "recorded as readable" in actions


async def test_an_unreadable_source_cannot_be_approved_and_check_access_records_it() -> None:
    store = MemoryOrgStore()
    service = _service(store, RefusingDocuments())
    made = await service.add(TENANT, LEAD, _draft())
    checked = await service.check_access(TENANT, LEAD, made.id)
    assert checked.governance.access_state == "inaccessible"
    assert "access refused" in checked.governance.access_note
    await service.submit(TENANT, LEAD, made.id)
    with pytest.raises(ConflictError):
        await service.approve(TENANT, LEAD, made.id)
    opening = _service(store)
    reopened = await opening.check_access(TENANT, LEAD, made.id)
    assert reopened.governance.access_state == "accessible"


async def test_the_plan_filter_keeps_that_plan_and_every_plan_passages() -> None:
    store = MemoryOrgStore()
    service = _service(store)
    await _approved(service, _draft(plans=["Gold"]))
    search = PolicySearch(library=None, org=store)
    gold = await search.search("trial", SearchFilter(plan="gold"), tenant_id=TENANT)
    silver = await search.search("trial", SearchFilter(plan="silver"), tenant_id=TENANT)
    assert gold.hits and gold.hits[0].passage.plan == "gold"
    assert silver.hits == ()


def _passage(jurisdiction: str) -> Passage:
    return Passage(
        key="k",
        scope="public",
        origin_id=uuid4(),
        item_key="L1",
        ordinal=0,
        title="t",
        text="x",
        citation="c",
        jurisdiction=jurisdiction,
    )


def test_the_state_filter_reads_the_dme_mac_jurisdiction() -> None:
    assert jurisdiction_of("ny") == "A" and jurisdiction_of("TX") == "C"
    assert jurisdiction_terms("CA") == ("J-D", "Jurisdiction D", "DME MAC JD")
    assert "OH" in states_of("b")
    with pytest.raises(ValidationError):
        SearchFilter(state="ZZ").cleaned()
    texas = SearchFilter(state="tx").cleaned()
    assert applies(_passage("CGS Administrators, DME MAC J-C"), texas)
    assert not applies(_passage("Noridian, DME MAC J-A"), texas)
    assert applies(_passage(""), texas)  # a national policy applies everywhere
