"""The shared library: a loaded release waits for approval, is compared with the published
one, its impact is read, staff approve then publish, a rollback publishes the one before,
and a weekly job's release is recorded as published. All data is invented."""

from __future__ import annotations

from datetime import date, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.knowledge.application.library import LibraryService
from connect.modules.knowledge.domain.library import (
    Item,
    OrgImpact,
    RuleHit,
    clean_items,
    diff,
    items_checksum,
)
from connect.modules.knowledge.tests.fakes import (
    Clock,
    FakeFetch,
    FakeImpact,
    FixedParser,
    MemoryLibraryStore,
    MemorySnapshots,
)
from connect.platform.common.errors import (
    ConflictError,
    ServiceUnavailableError,
    ValidationError,
)

ORG = UUID("a1a1a1a1-0000-4000-8000-0000000000c1")

OLD = [
    Item(key="NCD 280.1", title="Durable medical equipment reference list", text="Old text."),
    Item(
        key="NCD 240.4", title="CPAP for OSA", text="CPAP is covered when the AHI is at least 15."
    ),
]
NEW = [
    Item(key="NCD 280.1", title="Durable medical equipment reference list", text="Old text."),
    Item(
        key="NCD 240.4",
        title="CPAP for OSA",
        text="CPAP is covered when the AHI is at least 15 events per hour.",
        hcpcs=("E0601",),
    ),
    Item(key="NCD 280.14", title="Infusion pumps", text="Infusion pumps are covered."),
]


def _library(
    parser: FixedParser, store: MemoryLibraryStore | None = None, **extra: object
) -> tuple[LibraryService, MemoryLibraryStore, Clock]:
    kept = store or MemoryLibraryStore()
    clock = Clock()
    service = LibraryService(
        kept,
        parsers={"cms_ncd": parser, "pdac_dmecs": parser},
        snapshots=extra.get("snapshots", MemorySnapshots()),  # type: ignore[arg-type]
        fetch=extra.get("fetch"),  # type: ignore[arg-type]
        impact=extra.get("impact"),  # type: ignore[arg-type]
        terms=extra.get("terms"),  # type: ignore[arg-type]
        notifier=extra.get("notifier"),  # type: ignore[arg-type]
        drafter=extra.get("drafter"),  # type: ignore[arg-type]
        now=clock,
    )
    return service, kept, clock


async def _published(service: LibraryService, store: MemoryLibraryStore, clock: Clock) -> UUID:
    release = await service.load_file(
        "cms_ncd", b"zip", "ncd.zip", by="staff@example.test", version="2026-11"
    )
    await service.approve(release.id, by="lead@example.test", note="checked")
    clock.now += timedelta(minutes=1)
    published = await service.publish(release.id, by="lead@example.test")
    return published.id


def test_diff_lists_added_removed_and_changed_keys() -> None:
    found = diff({"a": "1", "b": "2", "c": "3"}, {"a": "1", "b": "X", "d": "4"})
    assert (found.added, found.removed, found.changed) == (("d",), ("c",), ("b",))
    assert not found.empty
    assert diff({"a": "1"}, {"a": "1"}).empty


def test_items_are_cleaned_and_each_key_kept_once() -> None:
    items = clean_items(
        [Item(key=" k1 ", title="a", hcpcs=("e0601", "bad", "E0601")), Item(key="k1", title="b")]
    )
    assert [(i.key, i.title) for i in items] == [("k1", "b")]
    first = clean_items([Item(key="x", hcpcs=("e0601", "bad", "E0601"))])[0]
    assert first.hcpcs == ("E0601",)
    with pytest.raises(ValidationError):
        clean_items([Item(key="  ")])
    assert items_checksum(clean_items(OLD)) == items_checksum(list(reversed(clean_items(OLD))))


async def test_a_loaded_release_waits_for_approval_then_publishes() -> None:
    service, store, _ = _library(FixedParser(OLD))
    release = await service.load_file(
        "cms_ncd", b"zip", "ncd.zip", by="staff@example.test", version="2026-11"
    )
    assert release.state == "pending"
    assert release.snapshot_key.startswith("knowledge/cms_ncd/")
    assert release.item_count == 2
    _, change = await service.release(release.id)
    assert change is not None and change.diff.added_count == 2 and change.state == "pending"
    with pytest.raises(ConflictError):
        await service.publish(release.id, by="lead@example.test")
    await service.approve(release.id, by="lead@example.test", note="checked")
    published = await service.publish(
        release.id, by="lead@example.test", effective_from=date(2026, 12, 1)
    )
    assert published.state == "published"
    assert published.effective_from == date(2026, 12, 1)
    # NCDs hold policy text: published, their passages are searchable.
    assert {p.item_key for p in store.passages_kept.values()} == {"NCD 280.1", "NCD 240.4"}
    views = {v.info.code: v for v in await service.sources()}
    assert views["cms_ncd"].published is not None and views["cms_ncd"].pending == 0


async def test_the_same_file_twice_is_refused_and_a_rejection_needs_a_reason() -> None:
    service, _, _ = _library(FixedParser(OLD))
    release = await service.load_file("cms_ncd", b"zip", "ncd.zip", by="s@example.test")
    with pytest.raises(ConflictError):
        await service.load_file("cms_ncd", b"zip", "ncd.zip", by="s@example.test")
    with pytest.raises(ValidationError):
        await service.reject(release.id, by="lead@example.test", note=" ")
    rejected = await service.reject(release.id, by="lead@example.test", note="wrong quarter")
    assert rejected.state == "rejected"
    # Once rejected, the same file may be loaded again.
    again = await service.load_file("cms_ncd", b"zip", "ncd.zip", by="s@example.test")
    assert again.state == "pending"


async def test_a_new_release_is_compared_with_the_published_one_and_its_impact_read() -> None:
    impact = FakeImpact(
        [
            OrgImpact(
                ORG,
                rules=(RuleHit(uuid4(), "CPAP checks", "intake/qualification", "cites NCD 240.4"),),
                open_orders=3,
            )
        ]
    )
    store = MemoryLibraryStore()
    first, _, clock = _library(FixedParser(OLD), store)
    await _published(first, store, clock)
    service, _, _ = _library(FixedParser(NEW), store, impact=impact)
    service._now = clock  # pyright: ignore[reportPrivateUsage]
    clock.now += timedelta(days=7)
    release = await service.load_file(
        "cms_ncd", b"zip2", "ncd.zip", by="s@example.test", version="2026-12"
    )
    _, change = await service.release(release.id)
    assert change is not None
    assert change.diff.added == ("NCD 280.14",)
    assert change.diff.changed == ("NCD 240.4",)
    assert change.diff.removed == ()
    assessed = await service.assess_impact(release.id)
    assert impact.asked == [(("E0601",), ("NCD 240.4", "NCD 280.14"))]
    assert assessed.impact is not None
    assert assessed.impact.open_orders == 3 and assessed.impact.rules == 1


async def test_publishing_supersedes_and_a_rollback_publishes_the_one_before() -> None:
    store = MemoryLibraryStore()
    service, _, clock = _library(FixedParser(OLD), store)
    first = await _published(service, store, clock)
    service._parsers = {"cms_ncd": FixedParser(NEW)}  # pyright: ignore[reportPrivateUsage]
    clock.now += timedelta(days=7)
    second = await _published(service, store, clock)
    assert store.releases_kept[first].state == "superseded"
    assert store.releases_kept[second].previous_id == first
    assert any(p.item_key == "NCD 280.14" for p in store.passages_kept.values())
    with pytest.raises(ValidationError):
        await service.roll_back("cms_ncd", by="lead@example.test", reason="")
    clock.now += timedelta(hours=1)
    restored = await service.roll_back("cms_ncd", by="lead@example.test", reason="bad file")
    assert restored.id == first and restored.state == "published"
    assert store.releases_kept[second].state == "rolled_back"
    assert not any(p.item_key == "NCD 280.14" for p in store.passages_kept.values())
    changes, _ = await service.changes()
    assert changes[0].kind == "rollback" and changes[0].diff.removed == ("NCD 280.14",)
    with pytest.raises(ConflictError):
        await service.roll_back("cms_ncd", by="lead@example.test", reason="again")


async def test_a_weekly_job_release_is_recorded_as_published_once() -> None:
    service, store, clock = _library(FixedParser([]))
    codes = [Item(key="E0601", title="Cpap device", hcpcs=("E0601",))]
    recorded = await service.record_job_release(
        "cms_hcpcs",
        codes,
        job="refresh-hcpcs-codes",
        version="2026-10-01",
        effective_from=date(2026, 10, 1),
        file_name="october-2026.zip",
    )
    assert recorded is not None and recorded.state == "published"
    assert recorded.recorded_by == "job:refresh-hcpcs-codes"
    # The same file next week records nothing.
    assert (
        await service.record_job_release(
            "cms_hcpcs",
            codes,
            job="refresh-hcpcs-codes",
            version="2026-10-01",
            effective_from=date(2026, 10, 1),
            file_name="october-2026.zip",
        )
        is None
    )
    clock.now += timedelta(days=90)
    newer = await service.record_job_release(
        "cms_hcpcs",
        [*codes, Item(key="E0602", title="Breast pump")],
        job="refresh-hcpcs-codes",
        version="2027-01-01",
        effective_from=date(2027, 1, 1),
        file_name="january-2027.zip",
    )
    assert newer is not None
    assert store.releases_kept[recorded.id].state == "superseded"
    change = await store.change_of(newer.id)
    assert change is not None and change.state == "recorded" and change.diff.added == ("E0602",)


async def test_a_snapshot_that_cannot_be_kept_does_not_lose_the_release() -> None:
    service, _, _ = _library(FixedParser(OLD), snapshots=MemorySnapshots(broken=True))
    release = await service.load_file("cms_ncd", b"zip", "ncd.zip", by="s@example.test")
    assert release.snapshot_key == "" and "Snapshot not kept" in release.note


async def test_fetch_reads_the_address_and_pdac_needs_authorized_access() -> None:
    fetch = FakeFetch(b"zip")
    service, _, _ = _library(FixedParser(OLD), fetch=fetch)
    release = await service.fetch("cms_ncd", by="s@example.test")
    assert fetch.urls == [
        "https://downloads.cms.gov/medicare-coverage-database/downloads/exports/ncd.zip"
    ]
    assert release.file_name == "ncd.zip"
    with pytest.raises(ServiceUnavailableError):
        await service.fetch("pdac_dmecs", by="s@example.test")
    with pytest.raises(ValidationError):
        await service.load_file("cms_hcpcs", b"x", "x.zip", by="s@example.test")


async def test_a_switched_off_source_is_not_loaded_and_addresses_are_https() -> None:
    service, _, _ = _library(FixedParser(OLD))
    with pytest.raises(ValidationError):
        await service.update_source(
            "cms_ncd", url="http://example.test/x", active=True, auto_check=False, by="s"
        )
    await service.update_source("cms_ncd", url="", active=False, auto_check=False, by="s")
    with pytest.raises(ConflictError):
        await service.load_file("cms_ncd", b"zip", "ncd.zip", by="s@example.test")
