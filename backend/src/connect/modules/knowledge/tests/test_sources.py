"""An organization's source registry: a source is registered as a draft, reads its text
from its linked document, is reviewed and approved before it is searched, and a change to an
approved source is a new version reviewed again. Invented sources only."""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest

from connect.modules.knowledge.application.search import PolicySearch
from connect.modules.knowledge.application.sources import LibraryUpdates, OrgSourceService
from connect.modules.knowledge.domain.passages import SearchFilter
from connect.modules.knowledge.domain.sources import SourceDraft
from connect.modules.knowledge.tests.fakes import (
    Clock,
    FakeDocuments,
    FakeEmbedder,
    MemoryLibraryStore,
    MemoryOrgStore,
)
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

TENANT = UUID("c3c3c3c3-0000-4000-8000-0000000000c1")
OTHER = UUID("c3c3c3c3-0000-4000-8000-0000000000c2")
LEAD = UUID("c3c3c3c3-0000-4000-8000-0000000000a1")
TEXT = "Example Health Plan pays for a PAP device after a 90 day trial with use logged."


def _service(store: MemoryOrgStore, text: str = TEXT) -> OrgSourceService:
    return OrgSourceService(
        store, documents=FakeDocuments(text), embedder=FakeEmbedder(), now=Clock()
    )


def _draft(**extra: object) -> SourceDraft:
    values: dict[str, object] = {
        "title": "  Example Health Plan   PAP policy ",
        "kind": "payer_policy",
        "owner_name": "Billing lead",
        "scope": {"payers": ["Example-Health-Plan"], "hcpcs": ["e0601", "E0601"]},
        "document_id": uuid4(),
    }
    values.update(extra)
    return SourceDraft(**values)  # type: ignore[arg-type]


async def test_a_source_is_reviewed_before_it_is_searched() -> None:
    store = MemoryOrgStore()
    service = _service(store)
    source = await service.add(TENANT, LEAD, _draft())
    assert source.title == "Example Health Plan PAP policy"
    assert source.scope == {"payers": ("example-health-plan",), "hcpcs": ("E0601",)}
    assert source.review_status == "draft" and source.version == 1
    with pytest.raises(ConflictError):
        await service.approve(TENANT, LEAD, source.id)
    await service.submit(TENANT, LEAD, source.id)
    with pytest.raises(ValidationError):
        await service.approve(TENANT, LEAD, source.id)  # no text yet
    with pytest.raises(ValidationError):
        await service.send_back(TENANT, LEAD, source.id, note="")
    await service.send_back(TENANT, LEAD, source.id, note="read the document")
    read = await service.read_document(TENANT, LEAD, source.id)
    assert read.text == TEXT
    await service.submit(TENANT, LEAD, source.id)
    approved = await service.approve(TENANT, LEAD, source.id, note="matches the contract")
    assert approved.review_status == "approved" and approved.reviewed_by == LEAD
    search = PolicySearch(library=MemoryLibraryStore(), org=store)
    mine = await search.search("trial", SearchFilter(payer="example-health-plan"), tenant_id=TENANT)
    assert [h.passage.scope for h in mine.hits] == ["organization"]
    assert "your organization's payer policy" in mine.hits[0].passage.citation
    assert (await search.search("trial", SearchFilter(), tenant_id=OTHER)).hits == ()
    actions = [h.action for h in await service.history(TENANT, source.id)]
    assert actions == [
        "registered",
        "sent for review",
        "sent back",
        "text read from document",
        "sent for review",
        "approved",
    ]


async def test_changing_an_approved_source_makes_a_new_version_and_unpublishes_it() -> None:
    store = MemoryOrgStore()
    service = _service(store)
    source = await service.add(TENANT, LEAD, _draft(text=TEXT))
    await service.submit(TENANT, LEAD, source.id)
    await service.approve(TENANT, LEAD, source.id)
    assert store.passages_kept
    changed = await service.change(TENANT, LEAD, source.id, _draft(text=TEXT + " Changed."))
    assert changed.review_status == "draft" and changed.version == 2
    assert not store.passages_kept
    retired = await service.retire(TENANT, LEAD, source.id)
    assert retired.review_status == "retired"
    with pytest.raises(ConflictError):
        await service.retire(TENANT, LEAD, source.id)


async def test_sources_are_kept_per_organization_and_checked() -> None:
    store = MemoryOrgStore()
    service = _service(store, text="   ")
    source = await service.add(TENANT, LEAD, _draft())
    with pytest.raises(NotFoundError):
        await service.existing(OTHER, source.id)
    with pytest.raises(ValidationError):
        await service.read_document(TENANT, LEAD, source.id)  # a scan without text
    with pytest.raises(ValidationError):
        await service.add(TENANT, LEAD, _draft(kind="memo"))
    with pytest.raises(ValidationError):
        await service.add(TENANT, LEAD, _draft(title=" "))
    unlinked = await service.add(TENANT, LEAD, _draft(document_id=None))
    with pytest.raises(ValidationError):
        await service.read_document(TENANT, LEAD, unlinked.id)
    rows, total = await service.page(TENANT, query="pap")
    assert total == 2 and len(rows) == 2
    assert (await service.page(OTHER))[1] == 0


async def test_library_updates_are_marked_read_per_organization() -> None:
    from connect.modules.knowledge.application.library import LibraryService
    from connect.modules.knowledge.domain.library import Item
    from connect.modules.knowledge.tests.fakes import FixedParser, MemorySnapshots

    library = MemoryLibraryStore()
    org = MemoryOrgStore()
    service = LibraryService(
        library,
        parsers={"cms_ncd": FixedParser([Item(key="NCD 1", text="x")])},
        snapshots=MemorySnapshots(),
        now=Clock(),
    )
    release = await service.load_file("cms_ncd", b"z", "ncd.zip", by="s@example.test")
    updates = LibraryUpdates(library, org)
    assert (await updates.page(TENANT))[1] == 0  # a pending change is not told
    await service.approve(release.id, by="lead@example.test", note="")
    await service.publish(release.id, by="lead@example.test")
    rows, total, unread = await updates.page(TENANT)
    assert total == 1 and unread == 1 and not rows[0].read
    await updates.mark_read(TENANT, rows[0].change.id, LEAD)
    assert (await updates.page(TENANT))[2] == 0
    assert (await updates.page(OTHER))[2] == 1
