"""C0388, C0387, C0408: a source whose publisher shows terms is not fetched until a named
staff member accepts them; withdrawing the acceptance stops the next fetch; CPT text is
taken out unless a CPT licence is recorded. Nothing is downloaded. Invented data."""

from __future__ import annotations

from uuid import UUID

import pytest

from connect.modules.knowledge.application.library import LibraryService
from connect.modules.knowledge.domain.library import SOURCES, Item
from connect.modules.knowledge.domain.terms import (
    CPT_LICENCE,
    may_fetch,
    strip_cpt,
    terms_kind,
)
from connect.modules.knowledge.tests.fakes import (
    Clock,
    FakeFetch,
    FixedParser,
    MemoryLibraryStore,
    MemorySnapshots,
    MemoryTerms,
)
from connect.platform.common.errors import (
    ConflictError,
    ServiceUnavailableError,
    ValidationError,
)

STAFF = UUID("d4d4d4d4-0000-4000-8000-0000000000a1")
WITH_CPT = Item(
    key="NCD 240.4",
    title="CPAP for OSA",
    text="CPAP is covered for OSA.\n94660 CPAP initiation and management\nZIP 12345-6789 stays.",
    body={"cpt_codes": ["94660"], "status": "A"},
)


def _service(
    terms: MemoryTerms | None,
    fetch: FakeFetch | None = None,
    items: list[Item] | None = None,
    require_terms: bool = True,
) -> LibraryService:
    return LibraryService(
        MemoryLibraryStore(),
        parsers={"cms_ncd": FixedParser(items or [WITH_CPT])},
        snapshots=MemorySnapshots(),
        fetch=fetch,
        terms=terms,
        require_terms=require_terms,
        now=Clock(),
    )


def test_cms_coverage_sources_need_terms_and_others_do_not() -> None:
    for code in ("cms_lcd", "cms_ncd", "cms_articles"):
        assert SOURCES[code].terms_required and SOURCES[code].may_hold_cpt
        assert terms_kind(code) == "terms"
    assert terms_kind(CPT_LICENCE) == "licence"
    with pytest.raises(ValidationError):
        terms_kind("cms_hcpcs")
    may_fetch("cms_hcpcs", None)  # no terms to accept
    with pytest.raises(ConflictError):
        may_fetch("cms_ncd", None)


async def test_fetch_waits_for_a_named_acceptance_and_stops_after_withdrawal() -> None:
    fetch = FakeFetch(b"zip-1")
    terms = MemoryTerms()
    service = _service(terms, fetch)
    with pytest.raises(ConflictError):
        await service.fetch("cms_ncd", by="s@example.test")
    assert fetch.urls == []  # no live call without authorization (C0408)
    with pytest.raises(ValidationError):
        await service.accept_terms("cms_ncd", by=STAFF, by_name="  ", note="")
    accepted = await service.accept_terms(
        "cms_ncd", by=STAFF, by_name="Pat  Staff", note="Read the CMS licence screen"
    )
    assert accepted.accepted_by_name == "Pat Staff" and accepted.current
    with pytest.raises(ConflictError):
        await service.accept_terms("cms_ncd", by=STAFF, by_name="Pat Staff", note="again")
    assert (await service.source("cms_ncd")).terms == accepted
    await service.fetch("cms_ncd", by="s@example.test")
    assert len(fetch.urls) == 1
    with pytest.raises(ValidationError):
        await service.withdraw_terms(accepted.id, by=STAFF, by_name="Pat Staff", note=" ")
    withdrawn = await service.withdraw_terms(
        accepted.id, by=STAFF, by_name="Pat Staff", note="counsel asked to stop"
    )
    assert not withdrawn.current
    fetch.data = b"zip-2"
    with pytest.raises(ConflictError):
        await service.fetch("cms_ncd", by="s@example.test")
    assert len(fetch.urls) == 1
    assert [a.id for a in await service.terms()] == [accepted.id]


async def test_fetch_works_without_terms_acceptance_while_the_switch_is_off() -> None:
    fetch = FakeFetch(b"zip-1")
    service = _service(MemoryTerms(), fetch, require_terms=False)
    await service.fetch("cms_ncd", by="s@example.test")
    assert len(fetch.urls) == 1
    assert (await service.source("cms_ncd")).terms is None  # still kept and shown once accepted
    accepted = await service.accept_terms("cms_ncd", by=STAFF, by_name="Pat Staff", note="read")
    assert (await service.source("cms_ncd")).terms == accepted


async def test_no_terms_store_refuses_terms_sources_and_recording() -> None:
    service = _service(None, FakeFetch())
    with pytest.raises(ConflictError):
        await service.fetch("cms_ncd", by="s@example.test")
    with pytest.raises(ServiceUnavailableError):
        await service.accept_terms("cms_ncd", by=STAFF, by_name="Pat", note="")


def test_strip_cpt_takes_out_cpt_lines_and_fields_only() -> None:
    (kept,), taken = strip_cpt([WITH_CPT])
    assert taken == 2
    assert "94660" not in kept.text and "ZIP 12345-6789 stays." in kept.text
    assert kept.body == {"status": "A"}


async def test_cpt_text_is_kept_only_with_a_recorded_licence() -> None:
    terms = MemoryTerms()
    service = _service(terms)
    first = await service.load_file("cms_ncd", b"one", "ncd.zip", by="s@example.test")
    item = await service.item(first.id, "NCD 240.4")
    assert "94660" not in item.text and "cpt_codes" not in item.body
    assert "CPT" in first.note
    with pytest.raises(ValidationError):
        await service.accept_terms(CPT_LICENCE, by=STAFF, by_name="Pat Staff", note="")
    await service.accept_terms(
        CPT_LICENCE, by=STAFF, by_name="Pat Staff", note="Licence agreement 123 (invented)"
    )
    second = await service.load_file("cms_ncd", b"two", "ncd.zip", by="s@example.test")
    assert "94660" in (await service.item(second.id, "NCD 240.4")).text
