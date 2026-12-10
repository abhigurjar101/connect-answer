"""Wave 3 library work: the scheduled source check (C0355), telling organizations and
drafting rule proposals after a publish (C0355), the LCD-update acceptance path (C0629),
impact on order types, checks and workflows (C0868), LCD-article relations (C0386), the
platform library holding public content only (C0068), the dataset registry (C0323, C0373)
and the benchmark shell (C0353). Nothing is downloaded. Invented data."""

from __future__ import annotations

import dataclasses
from datetime import date, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.knowledge.application.benchmarks import BenchmarkService
from connect.modules.knowledge.application.library import LibraryService
from connect.modules.knowledge.domain import library
from connect.modules.knowledge.domain.benchmarks import METRICS, BenchmarkValue
from connect.modules.knowledge.domain.datasets import (
    DATASETS,
    DATASETS_BY_CODE,
    WRAPPER_LABELS,
    needing_wrapper,
)
from connect.modules.knowledge.domain.library import (
    CATALOGUE,
    SOURCES,
    Impact,
    Item,
    OrgImpact,
    RuleHit,
    Touch,
)
from connect.modules.knowledge.domain.passages import Passage
from connect.modules.knowledge.tests.fakes import (
    Clock,
    FakeDrafter,
    FakeFetch,
    FakeImpact,
    FakeNotifier,
    FixedParser,
    MemoryLibraryStore,
    MemorySnapshots,
    MemoryTerms,
)
from connect.platform.common.errors import ValidationError

ORG = UUID("f6f6f6f6-0000-4000-8000-0000000000c1")
STAFF = UUID("f6f6f6f6-0000-4000-8000-0000000000a1")

LCD_OLD = [
    Item(
        key="L90001",
        title="Positive airway pressure devices (invented)",
        text="A PAP device is covered after a 90 day trial.",
        hcpcs=("E0601",),
        jurisdiction="DME MAC J-A",
    )
]
LCD_NEW = [
    Item(
        key="L90001",
        title="Positive airway pressure devices (invented)",
        text="A PAP device is covered after a 90 day trial with 4 hours of use on 70% of nights.",
        hcpcs=("E0601",),
        jurisdiction="DME MAC J-A",
    )
]
ARTICLES = [
    Item(
        key="A90001",
        title="PAP billing and coding article (invented)",
        text="Bill E0601 with the KX modifier when the trial is documented.",
        hcpcs=("E0601",),
        body={"related_lcds": ["L90001"], "icd10": ["G47.33"]},
    )
]


def _service(
    store: MemoryLibraryStore,
    clock: Clock,
    parsers: dict[str, FixedParser],
    **extra: object,
) -> LibraryService:
    return LibraryService(
        store,
        parsers=parsers,
        snapshots=MemorySnapshots(),
        fetch=extra.get("fetch"),  # type: ignore[arg-type]
        impact=extra.get("impact"),  # type: ignore[arg-type]
        terms=extra.get("terms"),  # type: ignore[arg-type]
        notifier=extra.get("notifier"),  # type: ignore[arg-type]
        drafter=extra.get("drafter"),  # type: ignore[arg-type]
        require_terms=bool(extra.get("require_terms", False)),
        now=clock,
    )


async def _publish(service: LibraryService, clock: Clock, code: str, data: bytes) -> UUID:
    release = await service.load_file(code, data, f"{code}.zip", by="staff@example.test")
    await service.approve(release.id, by="lead@example.test", note="checked")
    clock.now += timedelta(minutes=1)
    return (await service.publish(release.id, by="lead@example.test")).id


# ---- the scheduled source check (C0355) ----------------------------------------------------


async def test_the_source_check_reads_only_checked_sources_and_says_why_it_skips() -> None:
    store = MemoryLibraryStore()
    fetch = FakeFetch(b"ncd-1")
    terms = MemoryTerms()
    service = _service(
        store,
        Clock(),
        {"cms_ncd": FixedParser(LCD_OLD)},
        fetch=fetch,
        terms=terms,
        require_terms=True,
    )
    assert await service.check_sources() == []  # nothing is set to check automatically
    await service.update_source(
        "cms_ncd", url=SOURCES["cms_ncd"].url, active=True, auto_check=True, by="s"
    )
    await service.update_source("pdac_dmecs", url="", active=True, auto_check=True, by="s")
    first = {r.code: r for r in await service.check_sources()}
    assert first["cms_ncd"].outcome == "skipped" and "terms" in first["cms_ncd"].detail
    assert first["pdac_dmecs"].outcome == "skipped"
    assert fetch.urls == []
    await service.accept_terms("cms_ncd", by=STAFF, by_name="Pat Staff", note="read")
    second = {r.code: r for r in await service.check_sources()}
    assert second["cms_ncd"].outcome == "loaded" and second["cms_ncd"].release_id is not None
    (release, _) = await service.release(second["cms_ncd"].release_id)
    assert release.state == "pending"  # it waits for staff approval
    third = {r.code: r for r in await service.check_sources()}
    assert third["cms_ncd"].outcome == "same"


async def test_a_failing_source_does_not_stop_the_others() -> None:
    class Broken:
        async def __call__(self, url: str) -> bytes:
            raise RuntimeError("network down")

    service = _service(
        MemoryLibraryStore(),
        Clock(),
        {"cms_ncd": FixedParser(LCD_OLD)},
        fetch=Broken(),
        terms=MemoryTerms(),
    )
    await service.accept_terms("cms_ncd", by=STAFF, by_name="Pat Staff", note="read")
    await service.update_source(
        "cms_ncd", url=SOURCES["cms_ncd"].url, active=True, auto_check=True, by="s"
    )
    (result,) = await service.check_sources()
    assert result.outcome == "failed" and result.detail == "RuntimeError"


# ---- the LCD update, its impact and the follow-up (C0629, C0355, C0868) ---------------------


async def test_an_lcd_update_is_loaded_assessed_published_told_and_drafted() -> None:
    """The acceptance path for an LCD update: the new version is loaded, compared, its
    impact names the organization's rule, order type, check and workflow, it is approved
    and published, every organization is told, a rule proposal is drafted for the one it
    touches, and a rollback restores the old text (the regression guard)."""
    store = MemoryLibraryStore()
    clock = Clock()
    rule = RuleHit(uuid4(), "PAP checks", "intake/qualification", "cites L90001")
    impact = FakeImpact(
        [
            OrgImpact(
                ORG,
                rules=(rule,),
                open_orders=2,
                order_types=(Touch("pap_setup", "PAP setup", "default line E0601"),),
                checks=(Touch("pap_compliance", "PAP compliance", "reads L90001"),),
                workflows=(Touch(str(uuid4()), "PAP intake", "step names E0601"),),
            )
        ]
    )
    notifier = FakeNotifier(organizations=3)
    drafter = FakeDrafter()
    old = _service(store, clock, {"cms_lcd": FixedParser(LCD_OLD)})
    first = await _publish(old, clock, "cms_lcd", b"lcd-1")

    service = _service(
        store,
        clock,
        {"cms_lcd": FixedParser(LCD_NEW)},
        impact=impact,
        notifier=notifier,
        drafter=drafter,
    )
    loaded = await service.load_file("cms_lcd", b"lcd-2", "lcd.zip", by="staff@example.test")
    (_, change) = await service.release(loaded.id)
    assert change is not None and change.diff.changed == ("L90001",)
    assessed = await service.assess_impact(loaded.id)
    assert impact.sources == ["cms_lcd"]
    found = assessed.impact
    assert isinstance(found, Impact)
    assert found.codes == ("E0601",) and "L90001" in found.policies
    (org,) = found.organizations
    assert org.rules == (rule,)
    assert [t.ref for t in org.order_types] == ["pap_setup"]
    assert [t.ref for t in org.checks] == ["pap_compliance"]
    assert len(org.workflows) == 1
    await service.approve(loaded.id, by="lead@example.test", note="read the new text")
    clock.now += timedelta(minutes=1)
    published = await service.publish(loaded.id, by="lead@example.test")
    assert notifier.told and notifier.told[0][1] == SOURCES["cms_lcd"].name
    assert [(t, k) for t, _, k, _ in drafter.drafts] == [(ORG, "L90001")]
    assert drafter.drafts[0][3] == {"hcpcs": "E0601"}
    assert "70% of nights" in (await service.item(published.id, "L90001")).text

    restored = await service.roll_back("cms_lcd", by="lead@example.test", reason="regression")
    assert restored.id == first
    assert "70% of nights" not in (await service.item(restored.id, "L90001")).text


async def test_a_failing_notifier_or_drafter_never_undoes_the_publish() -> None:
    class Failing:
        async def published(self, *args: object) -> int:
            raise RuntimeError("inbox down")

        async def draft(self, *args: object) -> UUID | None:
            raise RuntimeError("rules down")

    store = MemoryLibraryStore()
    clock = Clock()
    impact = FakeImpact([OrgImpact(ORG, rules=(RuleHit(uuid4(), "r", "k", "cites L90001"),))])
    service = _service(
        store,
        clock,
        {"cms_lcd": FixedParser(LCD_NEW)},
        impact=impact,
        notifier=Failing(),
        drafter=Failing(),
    )
    published = await _publish(service, clock, "cms_lcd", b"lcd")
    assert (await store.published("cms_lcd")) is not None
    assert (await service.follow_up(published)).told == 0


# ---- LCD and article relations (C0386) -------------------------------------------------------


async def test_an_lcd_lists_its_articles_and_an_article_its_lcds() -> None:
    store = MemoryLibraryStore()
    clock = Clock()
    service = _service(
        store,
        clock,
        {"cms_lcd": FixedParser(LCD_OLD), "cms_articles": FixedParser(ARTICLES)},
    )
    await _publish(service, clock, "cms_lcd", b"lcd")
    await _publish(service, clock, "cms_articles", b"articles")
    assert await service.related("l90001") == [
        ("cms_articles", "A90001", ARTICLES[0].title, "article of this LCD")
    ]
    assert await service.related("A90001") == [
        ("cms_lcd", "L90001", LCD_OLD[0].title, "LCD of this article")
    ]
    assert await service.related("L00000") == []


# ---- the platform library holds public content only (C0068) ---------------------------------


def test_the_platform_library_has_no_organization_fields() -> None:
    """The shared library's records name no organization: no tenant id on a release, an
    item, a change or a library passage. Organization passages live in its own database."""
    for record in ("Release", "Item", "Change", "Source"):
        cls = getattr(library, record)
        names = {f.name for f in dataclasses.fields(cls)}
        assert not {"tenant_id", "organization_id", "patient_id"} & names, record
    assert all(s.access in ("public", "needs_authorized_access") for s in CATALOGUE)
    passage_fields = {f.name for f in dataclasses.fields(Passage)}
    assert "tenant_id" not in passage_fields


async def test_library_search_never_returns_organization_passages() -> None:
    store = MemoryLibraryStore()
    clock = Clock()
    service = _service(store, clock, {"cms_lcd": FixedParser(LCD_OLD)})
    await _publish(service, clock, "cms_lcd", b"lcd")
    kept = list(store.passages_kept.values())
    assert kept and all(p.scope == "public" for p in kept)


# ---- the dataset registry (C0323, C0373) -----------------------------------------------------


def test_thirty_datasets_are_scored_with_owner_schema_licence_and_location() -> None:
    assert len(DATASETS) == 30
    assert len(DATASETS_BY_CODE) == 30
    for dataset in DATASETS:
        assert 0 <= dataset.score <= 3, dataset.code
        for value in (
            dataset.owner,
            dataset.schema,
            dataset.licence,
            dataset.refresh,
            dataset.original_location,
            dataset.visibility,
        ):
            assert value.strip(), dataset.code
        assert dataset.wrapper in WRAPPER_LABELS
    assert all(d.score < 2 for d in needing_wrapper())


# ---- the benchmark shell (C0353) -------------------------------------------------------------


class MemoryBenchmarks:
    def __init__(self) -> None:
        self.kept: list[BenchmarkValue] = []

    async def latest(self, tenant_id: UUID) -> list[BenchmarkValue]:
        newest: dict[str, BenchmarkValue] = {}
        for value in self.kept:
            if value.tenant_id != tenant_id:
                continue
            held = newest.get(value.metric)
            if held is None or value.period_end > held.period_end:
                newest[value.metric] = value
        return list(newest.values())

    async def add(self, value: BenchmarkValue) -> None:
        self.kept.append(value)


async def test_benchmarks_list_every_metric_and_keep_checked_values() -> None:
    service = BenchmarkService(MemoryBenchmarks(), now=Clock())
    rows = await service.table(ORG)
    assert [r.metric.key for r in rows] == [m.key for m in METRICS]
    assert all(r.latest is None for r in rows)  # empty until Intelligence computes them
    await service.record(
        ORG,
        "denial_rate",
        period_start=date(2026, 11, 1),
        period_end=date(2026, 11, 30),
        value=7.5,
        sample_size=120,
        by="intelligence",
    )
    rows = await service.table(ORG)
    assert next(r for r in rows if r.metric.key == "denial_rate").latest is not None
    for metric, value, start in (
        ("not_a_metric", 1.0, date(2026, 11, 1)),
        ("denial_rate", 140.0, date(2026, 11, 1)),
        ("days_to_payment", -1.0, date(2026, 11, 1)),
        ("denial_rate", 1.0, date(2026, 12, 31)),
    ):
        with pytest.raises(ValidationError):
            await service.record(
                ORG,
                metric,
                period_start=start,
                period_end=date(2026, 11, 30),
                value=value,
                sample_size=10,
                by="intelligence",
            )
