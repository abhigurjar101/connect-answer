"""Medicare's LCDs as a reference: the drafted base rule sets, the loader of CMS's download
(against a tiny made-up zip, not a real file), and "Medicare changed: review". All data is
invented; no LCD text here is CMS's."""

from __future__ import annotations

import csv
import io
import zipfile
from datetime import UTC, datetime
from uuid import UUID

import pytest

from connect.modules.intake.application.desk import Actor
from connect.modules.intake.application.qualification_rules import QualificationRules, seed_body
from connect.modules.intake.domain.lcd import (
    CHANGED,
    Lcd,
    LcdCitation,
    clean_lcd_id,
    is_newer,
    review_reason,
)
from connect.modules.intake.domain.lcd_seeds import SEED_NOTICE, SEEDS
from connect.modules.intake.domain.rules import (
    KIND_OF_SOURCE,
    RULE_KINDS,
    RULES_OWNER,
    for_code,
    leaves,
    rule_set_of,
    validate_requirements,
)
from connect.modules.intake.infrastructure.lcd_download import lcds_of, plain
from connect.modules.intake.tests.fakes import MemoryStore
from connect.modules.rules.application.service import RuleService
from connect.modules.rules.domain.rules import Actor as RuleActor
from connect.modules.rules.tests.fakes import MemoryRuleStore
from connect.platform.common.errors import PermissionDeniedError, ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
USER = UUID("33333333-3333-4333-8333-333333333333")
NOW = datetime(2026, 11, 29, 9, tzinfo=UTC)
ADMIN = Actor(user_id=USER, administrator=True)
BASE = KIND_OF_SOURCE["medicare"]


class Rig:
    def __init__(self) -> None:
        self.store = MemoryStore()
        self.rules = RuleService(MemoryRuleStore(), RULE_KINDS, now=lambda: NOW)
        self.desk = QualificationRules(self.store, self.rules, now=lambda: NOW)


def _csv(rows: list[dict[str, str]]) -> bytes:
    out = io.StringIO()
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue().encode()


def _download(pap_version: str = "14") -> bytes:
    """A made-up download in the documented layout: a zip holding a zip of CSV files."""
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w") as archive:
        archive.writestr(
            "lcd.csv",
            _csv(
                [
                    {
                        "lcd_id": "33718",
                        "lcd_version": pap_version,
                        "title": "Sample PAP policy",
                        "display_id": "L33718",
                        "rev_eff_date": "01/05/2026",
                        "status": "A",
                        "indication": "<p>Covered when <b>sample</b> criteria &amp; tests"
                        " are met.</p>",
                        "doc_reqs": "<ul><li>Sample order</li></ul>",
                    },
                    {
                        "lcd_id": "39999",
                        "lcd_version": "2",
                        "title": "Sample drug policy",
                        "display_id": "L39999",
                        "rev_eff_date": "2026-02-01",
                        "status": "A",
                        "indication": "Not equipment.",
                        "doc_reqs": "",
                    },
                    {
                        "lcd_id": "38888",
                        "lcd_version": "1",
                        "title": "Retired sample",
                        "display_id": "L38888",
                        "rev_eff_date": "",
                        "status": "R",
                        "indication": "",
                        "doc_reqs": "",
                    },
                ]
            ),
        )
        archive.writestr(
            "lcd_x_hcpc_code.csv",
            _csv(
                [
                    {"lcd_id": "33718", "lcd_version": pap_version, "hcpc_code_id": "E0601"},
                    {"lcd_id": "33718", "lcd_version": pap_version, "hcpc_code_id": "e0470"},
                    {"lcd_id": "39999", "lcd_version": "2", "hcpc_code_id": "J1234"},
                ]
            ),
        )
        archive.writestr(
            "lcd_x_contractor.csv",
            _csv([{"lcd_id": "33718", "lcd_version": pap_version, "contractor_id": "7"}]),
        )
        archive.writestr(
            "contractor.csv",
            _csv(
                [
                    {
                        "contractor_id": "7",
                        "contractor_bus_name": "Sample DME Contractor",
                        "contractor_number": "99999",
                    }
                ]
            ),
        )
    outer = io.BytesIO()
    with zipfile.ZipFile(outer, "w") as archive:
        archive.writestr("current_lcd_csv.zip", inner.getvalue())
        archive.writestr("license.txt", "Sample")
    return outer.getvalue()


# ---- the drafted base rule sets ---------------------------------------------------------


def test_every_drafted_set_is_valid_cites_its_lcd_and_carries_the_notice() -> None:
    assert [seed.lcd.id for seed in SEEDS] == [
        "L33718",
        "L33797",
        "L33788",
        "L33370",
        "L33822",
        "L33820",
    ]
    for seed in SEEDS:
        assert seed.hcpcs in seed.codes
        assert seed.lcd.version is None  # never invented
        drafted = seed_body(seed, None)
        body = validate_requirements(drafted)
        assert body == drafted
        assert body["notice"] == SEED_NOTICE
        assert any(entry.get("group") for entry in body["requirements"])
        # Each code the set lists has something to check.
        for code in seed.codes:
            found = for_code(seed.root, code)
            assert found is not None and leaves(found), (seed.lcd.id, code)


def test_the_pap_draft_has_extra_conditions_for_the_bilevels() -> None:
    pap = SEEDS[0]
    cpap = for_code(pap.root, "E0601")
    bilevel = for_code(pap.root, "E0470")
    assert cpap is not None and bilevel is not None
    keys = {requirement.key for requirement in leaves(bilevel)} - {
        requirement.key for requirement in leaves(cpap)
    }
    assert keys == {"pap_e0470_cpap_tried"}


async def test_adding_the_drafts_makes_drafts_only_once_and_never_approves() -> None:
    rig = Rig()
    added = await rig.desk.add_medicare_drafts(TENANT, ADMIN)
    assert len(added) == len(SEEDS)
    assert {rule_set.state for rule_set in added} == {"draft"}
    assert all(rule_set.note == SEED_NOTICE for rule_set in added)
    assert added[0].body["lcd"] == {
        "id": "L33718",
        "version": None,
        "title": SEEDS[0].lcd.title,
    }
    assert await rig.rules.current(TENANT, RULES_OWNER, BASE) == []
    again = await rig.desk.add_medicare_drafts(TENANT, ADMIN)
    assert again == []
    view = await rig.desk.overview(TENANT)
    assert all(offered.added for offered in view.offered)
    # Intake reads each draft as rules with blocks and codes.
    intake = rule_set_of(added[0], current=False)
    assert intake.covers("E0470") and intake.lcd == LcdCitation("L33718", None, SEEDS[0].lcd.title)


async def test_only_an_owner_or_admin_adds_the_drafts() -> None:
    with pytest.raises(PermissionDeniedError):
        await Rig().desk.add_medicare_drafts(TENANT, Actor(user_id=USER, administrator=False))


async def test_a_draft_takes_its_version_from_the_loaded_reference() -> None:
    rig = Rig()
    await rig.desk.refresh(TENANT, lcds_of(_download("14"), "current_lcd.zip"))
    added = await rig.desk.add_medicare_drafts(TENANT, ADMIN)
    pap = next(rule_set for rule_set in added if rule_set.body["lcd"]["id"] == "L33718")
    assert pap.body["lcd"]["version"] == 14
    oxygen = next(rule_set for rule_set in added if rule_set.body["lcd"]["id"] == "L33797")
    assert oxygen.body["lcd"]["version"] is None


# ---- the loader ----------------------------------------------------------------------------


def test_the_download_is_read_through_the_column_mapping() -> None:
    found = {lcd.lcd_id: lcd for lcd in lcds_of(_download(), "current_lcd.zip")}
    assert set(found) == {"L33718", "L39999"}  # the retired one is left out
    pap = found["L33718"]
    assert (pap.title, pap.version, pap.effective) == ("Sample PAP policy", 14, "2026-01-05")
    assert pap.hcpcs == ("E0601", "e0470")
    assert pap.contractors == ("Sample DME Contractor (99999)",)
    assert pap.text == "Covered when sample criteria & tests are met.\n\nSample order"
    assert pap.source == "current_lcd.zip"


def test_html_becomes_plain_text() -> None:
    assert plain("<p>One</p><p>Two &lt;3</p>") == "One\n\nTwo <3"


async def test_a_load_keeps_equipment_lcds_and_cited_ones_only() -> None:
    rig = Rig()
    done = await rig.desk.refresh(TENANT, lcds_of(_download(), "current_lcd.zip"))
    assert (done.kept, done.newer, done.flagged) == (1, 0, ())
    kept = await rig.store.lcd_references(TENANT)
    assert [lcd.lcd_id for lcd in kept] == ["L33718"]
    assert kept[0].hcpcs == ("E0601", "E0470") and kept[0].loaded_at == NOW


async def _approved_pap(rig: Rig, version: int | None) -> UUID:
    body = validate_requirements(
        {
            "requirements": [{"kind": "document", "key": "prescription", "label": "Rx"}],
            "lcd": {"id": "L33718", "version": version},
        }
    )
    made = await rig.rules.approve_now(
        TENANT, RuleActor.person(USER), RULES_OWNER, BASE, {"item_code": "E0601"}, body
    )
    return made.id


async def test_a_newer_version_flags_the_approved_set_and_changes_nothing() -> None:
    rig = Rig()
    approved = await _approved_pap(rig, 14)
    first = await rig.desk.refresh(TENANT, lcds_of(_download("14"), "a.zip"))
    assert first.flagged == ()
    before = await rig.rules.get(TENANT, approved)
    later = await rig.desk.refresh(TENANT, lcds_of(_download("15"), "b.zip"))
    assert later.newer == 1
    assert [flag.rule_set_id for flag in later.flagged] == [approved]
    flag = later.flagged[0]
    assert (flag.cited, flag.current) == (14, 15)
    assert flag.reason.startswith(CHANGED)
    assert await rig.rules.get(TENANT, approved) == before
    view = await rig.desk.overview(TENANT)
    assert [f.rule_set_id for f in view.flags] == [approved]
    # A person approves a version citing 15: the flag clears.
    await _approved_pap(rig, 15)
    assert (await rig.desk.overview(TENANT)).flags == ()


async def test_an_older_file_does_not_replace_a_newer_load() -> None:
    rig = Rig()
    await rig.desk.refresh(TENANT, lcds_of(_download("15"), "b.zip"))
    done = await rig.desk.refresh(TENANT, lcds_of(_download("14"), "a.zip"))
    assert done.kept == 0
    assert (await rig.store.lcd_references(TENANT))[0].version == 15


def test_a_citation_without_a_version_is_out_of_date_once_one_is_known() -> None:
    reference = Lcd("L33718", "PAP", 15, "2026-01-05")
    assert is_newer(reference, LcdCitation("L33718"))
    assert not is_newer(reference, LcdCitation("L33718", 15))
    assert not is_newer(Lcd("L33718", "PAP", None, ""), LcdCitation("L33718"))
    assert "no version" in review_reason(reference, LcdCitation("L33718"))


def test_lcd_ids_are_cleaned_or_refused() -> None:
    assert clean_lcd_id(" l33718 ") == "L33718"
    assert clean_lcd_id("33718") == "L33718"
    assert clean_lcd_id("") == ""
    with pytest.raises(ValidationError):
        clean_lcd_id("A52467")
