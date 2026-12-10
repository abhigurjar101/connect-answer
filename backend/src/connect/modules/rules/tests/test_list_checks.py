"""Wave 3: checks against the knowledge library's published lists (WOPD, prior
authorization, competitive bidding), the payer prescription rules and their switch, and the
diagnosis mapping drafted from policy articles. All codes, payers and names are invented or
public code examples; no patient data."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime
from uuid import UUID

import pytest

from connect.modules.rules.application.list_ports import PublishedList, SwitchState
from connect.modules.rules.application.lists import ListRulesService
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.domain.catalog import BY_KEY as CATALOG
from connect.modules.rules.domain.custom import OWNER
from connect.modules.rules.domain.dx_mapping import (
    DIAGNOSIS_MAPPING,
    DX_RULE_KIND,
    ArticleCodes,
    draft_body,
    extract_icd10,
)
from connect.modules.rules.domain.lists import (
    CBP_CHECK,
    PA_CHECK,
    WOPD_CHECK,
    judge_cbp,
    judge_pa,
    judge_wopd,
)
from connect.modules.rules.domain.rules import Actor
from connect.modules.rules.domain.rx import (
    RX_REQUIREMENTS,
    RX_RULE_KIND,
    RX_SWITCH,
    clean_rx_requirements,
    differences,
)
from connect.modules.rules.domain.studio import LEVEL_DEFAULTS, check_level
from connect.modules.rules.tests.checks_fakes import FakeAudit, MemoryStudioStore
from connect.modules.rules.tests.fakes import MemoryRuleStore
from connect.platform.common.errors import ConflictError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 12, 7, 9, tzinfo=UTC)
PERSON = Actor.person(USER)


class MemorySwitches:
    def __init__(self) -> None:
        self.kept: dict[tuple[UUID, str], bool] = {}

    async def get(self, tenant_id: UUID, key: str) -> SwitchState:
        return SwitchState(key, self.kept.get((tenant_id, key), False))

    async def save(self, tenant_id: UUID, key: str, on: bool, by: UUID, at: datetime) -> None:
        del by, at
        self.kept[(tenant_id, key)] = on


class FakeLists:
    def __init__(self, articles: list[ArticleCodes] | None) -> None:
        self._articles = articles
        self.published_sources = {"cms_wopd_list": PublishedList("cms_wopd_list", "2026-10")}

    async def published(self, source: str) -> PublishedList | None:
        return self.published_sources.get(source)

    async def articles(self, hcpcs: Sequence[str]) -> list[ArticleCodes] | None:
        if self._articles is None:
            return None
        return [a for a in self._articles if set(a.hcpcs) & set(hcpcs)]


class FakeCases:
    async def open_by_payer(self, tenant_id: UUID) -> dict[str, int]:
        del tenant_id
        return {"PAYER1": 3, "PAYER2": 1}


ARTICLE = ArticleCodes(
    key="A00001",
    title="Sample billing and coding article",
    release="2026-11-27",
    hcpcs=("E0601",),
    text="Covered when one of G47.33, G47.30 or G47.31 is present. Code E0601 is billed"
    " with the KX modifier. Section A10 of the manual.",
)


def _service(
    articles: list[ArticleCodes] | None = None,
) -> tuple[ListRulesService, RuleService, MemoryStudioStore, MemorySwitches, FakeAudit]:
    rules = RuleService(MemoryRuleStore(), (RX_RULE_KIND, DX_RULE_KIND), now=lambda: NOW)
    studio = MemoryStudioStore()
    switches = MemorySwitches()
    audit = FakeAudit()
    service = ListRulesService(
        rules,
        levels=studio,
        studio=studio,
        switches=switches,
        lists=FakeLists([ARTICLE] if articles is None else articles),
        cases=FakeCases(),
        audit=audit,
        now=lambda: NOW,
    )
    return service, rules, studio, switches, audit


# ---- the list checks ---------------------------------------------------------------------


def test_list_checks_are_off_by_default_and_only_ever_warn() -> None:
    for key in (WOPD_CHECK, PA_CHECK, CBP_CHECK):
        assert LEVEL_DEFAULTS[key] == "off"
        assert check_level(key, "warning") == "warning"
        with pytest.raises(ValidationError):
            check_level(key, "error")
    # The catalog's competitive bidding entry is now carried out by its list check.
    entry = CATALOG["s3.competitive_bidding"]
    assert entry.impl.kind == "library" and entry.impl.key == CBP_CHECK
    assert entry.impl.available and entry.impl.configurable


def test_wopd_check_reads_the_published_list() -> None:
    assert judge_wopd(["E0601"], None).state == "skipped"
    assert judge_wopd(["E0601"], {}).state == "passed"
    found = judge_wopd(["e0601", "A7030"], {"E0601": "CPAP device"})
    assert found.state == "failed" and "E0601" in found.detail and "A7030" not in found.detail


def test_pa_check_flags_a_listed_item_not_marked_for_authorization() -> None:
    listed = {"K0856": "Power wheelchair"}
    assert judge_pa([("K0856", True)], listed).state == "passed"
    assert judge_pa([("K0856", None)], listed).state == "failed"
    assert judge_pa([("E0601", False)], listed).state == "passed"
    assert judge_pa([("K0856", False)], None).state == "skipped"


def test_competitive_bidding_needs_both_a_category_and_an_area() -> None:
    cats = {"E0601": "CPAP devices"}
    assert judge_cbp(["E0601"], "00000", cats, "").state == "passed"
    assert judge_cbp(["E0601"], "", cats, "").state == "skipped"
    hit = judge_cbp(["E0601"], "00000", cats, "Sample Area")
    assert hit.state == "failed" and "contract supplier" in hit.detail
    assert judge_cbp(["E0601"], "00000", None, None).state == "skipped"


async def test_a_list_check_level_is_set_audited_and_shown_with_its_list() -> None:
    service, _, studio, _, audit = _service()
    rows = {r.check.key: r for r in await service.list_checks(TENANT)}
    assert rows[WOPD_CHECK].level == "off" and rows[WOPD_CHECK].published is not None
    assert rows[PA_CHECK].published is None and rows[PA_CHECK].needs_review
    row = await service.set_list_check(TENANT, USER, WOPD_CHECK, "warning")
    assert row.level == "warning"
    assert (await studio.levels(TENANT))[WOPD_CHECK] == "warning"
    assert audit.entries and audit.entries[-1].action == "rules.checks.list_check_set"
    with pytest.raises(ValidationError):
        await service.set_list_check(TENANT, USER, WOPD_CHECK, "error")
    with pytest.raises(ValidationError):
        await service.set_list_check(TENANT, USER, "not_a_list", "warning")


# ---- the payer prescription rules --------------------------------------------------------


def test_rx_requirements_name_only_checklist_items_and_levels() -> None:
    body = clean_rx_requirements({"items": {"length_of_need": "required", "npi": "warn"}})
    assert differences(body) == [
        ("npi", "required", "warn"),
        ("length_of_need", "warn", "required"),
    ]
    with pytest.raises(ValidationError):
        clean_rx_requirements({"items": {"colour": "required"}})
    with pytest.raises(ValidationError):
        clean_rx_requirements({"items": {"npi": "maybe"}})


async def _approved_rx(rules: RuleService, scope: dict[str, str], items: dict[str, str]) -> None:
    draft = await rules.draft(TENANT, PERSON, OWNER, RX_REQUIREMENTS, scope, {"items": items})
    await rules.approve(TENANT, PERSON, draft.id, effective_from=NOW.date())


async def test_rx_rules_are_read_only_when_switched_on_after_a_preview() -> None:
    service, rules, _, switches, audit = _service()
    await _approved_rx(rules, {"payer_id": "PAYER1"}, {"length_of_need": "required"})
    await _approved_rx(
        rules, {"payer_id": "PAYER1", "plan_id": "plan-9"}, {"signature_date": "warn"}
    )
    # Off for every organization: the fixed checklist applies.
    assert await service.rx_levels(TENANT, "PAYER1") is None
    preview = await service.rx_preview(TENANT)
    assert not preview.switch.on and len(preview.sets) == 2
    assert preview.open_cases == 3
    with pytest.raises(ValidationError):
        await service.set_rx_switch(TENANT, USER, on=True, previewed=None)
    with pytest.raises(ConflictError):
        await service.set_rx_switch(TENANT, USER, on=True, previewed=7)
    saved = await service.set_rx_switch(TENANT, USER, on=True, previewed=3)
    assert saved.on and switches.kept[(TENANT, RX_SWITCH)]
    assert audit.entries[-1].action == "rules.checks.rx_payer_rules_switched"
    payer = await service.rx_levels(TENANT, "PAYER1")
    assert payer is not None and payer["length_of_need"] == "required"
    # The plan's own rule set is more specific than the payer's (plan in the rule scope).
    plan = await service.rx_levels(TENANT, "PAYER1", "PLAN-9")
    assert plan is not None and plan["signature_date"] == "warn"
    assert plan["length_of_need"] == "warn"
    assert await service.rx_levels(TENANT, "PAYER2") is None
    off = await service.set_rx_switch(TENANT, USER, on=False, previewed=None)
    assert not off.on and await service.rx_levels(TENANT, "PAYER1") is None


# ---- the diagnosis mapping ---------------------------------------------------------------


def test_icd10_codes_are_taken_with_their_dot_and_never_an_item_code() -> None:
    assert extract_icd10(ARTICLE.text) == ("G47.33", "G47.30", "G47.31")
    assert extract_icd10("E0601 and K0856") == ()
    body = draft_body("E0601", [ARTICLE])
    assert body is not None and body["needs_review"] is True
    assert body["sources"] == [{"article": "A00001", "release": "2026-11-27"}]
    assert draft_body("A7030", [ARTICLE]) is None


async def test_mappings_are_drafted_never_approved_and_not_drafted_twice() -> None:
    service, rules, _, _, _ = _service()
    found = await service.extract_mappings(TENANT, USER, ["e0601", "A7030"])
    assert [d.hcpcs for d in found.drafted] == ["E0601"] and found.nothing == ("A7030",)
    drafted = found.drafted[0]
    assert drafted.groups == 1 and drafted.codes == 3 and not drafted.unchanged
    assert drafted.rule_set_id is not None
    kept = await rules.existing(TENANT, drafted.rule_set_id)
    assert kept.state == "draft" and kept.kind == DIAGNOSIS_MAPPING
    # Nothing reads a draft: no approved mapping is current.
    assert await rules.current(TENANT, OWNER, DIAGNOSIS_MAPPING, date(2026, 12, 7)) == []
    again = await service.extract_mappings(TENANT, USER, ["E0601"])
    assert again.drafted[0].unchanged and again.drafted[0].rule_set_id == drafted.rule_set_id
    with pytest.raises(ValidationError):
        await service.extract_mappings(TENANT, USER, ["not-a-code"])


async def test_mapping_needs_a_published_article_release() -> None:
    service = ListRulesService(
        RuleService(MemoryRuleStore(), (DX_RULE_KIND,), now=lambda: NOW),
        levels=MemoryStudioStore(),
        studio=MemoryStudioStore(),
        switches=MemorySwitches(),
        lists=FakeLists(None),
        now=lambda: NOW,
    )
    with pytest.raises(ConflictError):
        await service.extract_mappings(TENANT, USER, ["E0601"])
