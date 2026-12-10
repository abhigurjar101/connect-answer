"""Matches and decisions before the write: each decision's state, the stop at Review and
the approve block, the branch nearest the patient with its fallbacks, order lines matched
to the item catalogue, and the document filing map. All names and numbers are invented."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from uuid import UUID, uuid4

import pytest

from connect.integrations.ports import DmeDocument
from connect.modules.intake.application.engine import Engine
from connect.modules.intake.application.matches import MatchDesk
from connect.modules.intake.domain.branch_choice import BranchOffice, suggest_branch
from connect.modules.intake.domain.case import Resolution
from connect.modules.intake.domain.catalogue import (
    NO_ITEM,
    CatalogueItem,
    clean_filing,
    filed_under,
    match_line,
)
from connect.modules.intake.domain.orders import OrderItem
from connect.modules.intake.domain.rules import Branch
from connect.modules.intake.infrastructure.repository import settings_from_json, settings_json
from connect.modules.intake.tests.fakes import CPAP_FAX, TENANT, USER, World
from connect.modules.intake.tests.test_split_review import Audit
from connect.platform.common.errors import ValidationError

REFERRED = CPAP_FAX.replace(
    "Signed: 11/02/2026",
    "Referring provider: Lee Fixture   Referring NPI: 1234567893\nSigned: 11/02/2026",
)

NORTH = BranchOffice(uuid4(), "North Office", zip="75001", state="TX", default=True)
SOUTH = BranchOffice(uuid4(), "South Office", zip="78201", state="TX")
EAST = BranchOffice(uuid4(), "East Office", zip="37072", state="TN")


class Offices:
    """Branches with their place, as the host's `BillingBranch` gives them."""

    def __init__(self, offices: Sequence[BranchOffice]) -> None:
        self.list = list(offices)
        self.billed: list[UUID] = []

    async def default_billing(self, tenant_id: UUID) -> Branch | None:
        default = next((o for o in self.list if o.default), None)
        return Branch(default.name, "1234567893", "123456789") if default else None

    async def offices(self, tenant_id: UUID) -> list[BranchOffice]:
        return self.list

    async def billing_for(self, tenant_id: UUID, branch_id: UUID) -> Branch | None:
        self.billed.append(branch_id)
        found = next((o for o in self.list if o.id == branch_id), None)
        return Branch(found.name, "1999999984", "987654321") if found else None


def _engine(world: World, billing: Offices | None) -> Engine:
    world.engine = Engine(
        world.store,
        world.outside,
        lists=world.lists,
        directory=world.directory,
        payers=world.payers,
        contacts=world.contacts,
        profiles=world.profiles,
        policies=world.policies,
        authorizations=world.authorizations,
        messaging=world.messaging,
        paperwork=world.paperwork,
        billing=billing,
        now=lambda: world.clock,
    )
    return world.engine


def _desk(world: World, catalogue: Catalogue | None = None) -> tuple[MatchDesk, Audit]:
    audit = Audit()
    desk = MatchDesk(
        world.store,
        world.engine.matches,
        directory=world.directory,
        catalogue=catalogue,
        audit=audit,
        now=lambda: world.clock,
    )
    return desk, audit


# ---- the branch -------------------------------------------------------------------------


def test_the_nearest_branch_by_distance_when_zip_areas_are_known() -> None:
    centroids = {"750": (33.0, -96.8), "782": (29.4, -98.5), "370": (36.0, -86.8)}
    found = suggest_branch(
        [NORTH, SOUTH, EAST], patient_zip="78209", patient_state="TX", centroids=centroids
    )
    assert found.branch == SOUTH and found.method == "distance"
    assert found.reason.startswith("Nearest branch: 0 mi")


def test_without_a_zip_table_the_zip_then_the_area_then_the_state_then_the_default() -> None:
    offices = [NORTH, SOUTH, EAST]
    same = suggest_branch(offices, patient_zip="78201-1234", patient_state="", centroids={})
    assert (same.branch, same.method) == (SOUTH, "same_zip")
    area = suggest_branch(offices, patient_zip="37075", patient_state="", centroids={})
    assert (area.branch, area.method) == (EAST, "same_zip3")
    state = suggest_branch(offices, patient_zip="38101", patient_state="tn", centroids={})
    assert (state.branch, state.method, state.reason) == (
        EAST,
        "same_state",
        "Same state as the patient.",
    )
    nowhere = suggest_branch(offices, patient_zip="", patient_state="", centroids={})
    assert (nowhere.branch, nowhere.method) == (NORTH, "default")
    assert "not known" in nowhere.reason


def test_a_tie_goes_to_the_default_branch_or_to_a_person() -> None:
    twin = BranchOffice(uuid4(), "Second North", zip="75001", state="TX")
    tied = suggest_branch([NORTH, twin, EAST], patient_zip="75001", patient_state="", centroids={})
    assert tied.branch == NORTH
    nobody = replace(NORTH, default=False)
    choose = suggest_branch(
        [nobody, twin, EAST], patient_zip="75001", patient_state="", centroids={}
    )
    assert choose.branch is None and set(choose.tied) == {nobody.id, twin.id}
    lonely = suggest_branch(
        [replace(SOUTH, active=False), EAST], patient_zip="78201", patient_state="TX", centroids={}
    )
    assert lonely.branch == EAST  # one active branch


async def test_the_chosen_branch_bills_the_order() -> None:
    world = World()
    offices = Offices([NORTH, SOUTH, EAST])
    engine = _engine(world, offices)
    agent = world.store.agents[TENANT]
    case = await world.one()
    # The patient's zip (75001) is the North Office's: the default, so no other branch.
    assert await engine.billing_provider(agent, world.case(case)) == Branch(
        "North Office", "1234567893", "123456789"
    )
    desk, audit = _desk(world)
    await desk.decide(TENANT, USER, case.id, "branch", action="choose", entry_id=str(SOUTH.id))
    chosen = world.case(case)
    assert f"branch:{SOUTH.id}" in chosen.marks
    assert await engine.billing_provider(agent, chosen) == Branch(
        "South Office", "1999999984", "987654321"
    )
    assert audit.records[-1].action == "intake.decision.choose"
    await desk.decide(TENANT, USER, case.id, "branch", action="skip")
    skipped = world.case(case)
    assert await engine.billing_provider(agent, skipped) == Branch(
        "North Office", "1234567893", "123456789"
    )
    with pytest.raises(ValidationError):
        await desk.decide(TENANT, USER, case.id, "branch", action="choose", entry_id=str(uuid4()))


# ---- the decisions ----------------------------------------------------------------------


async def test_each_decision_says_how_it_was_made() -> None:
    world = World()
    case = await world.one()
    desk, _audit = _desk(world)
    view = await desk.view(TENANT, case.id)
    by_key = {item.key: item for item in view.decisions.items}
    assert by_key["patient"].state == "auto"
    assert by_key["ordering_doctor"].state == "auto"
    assert by_key["referring"].why == "None named on the fax: nothing to match."
    assert by_key["branch"].state == "auto"
    assert by_key["payer"].state == "auto"
    assert view.decisions.needed == ()
    assert view.decisions.headline.startswith("7 decisions: 0 needed, 7 automatic")


async def test_an_unmatched_referring_provider_stops_review_and_blocks_approval() -> None:
    world = World(level="suggest")
    case = await world.one(REFERRED)
    for _ in range(12):
        case = world.case(case)
        if case.reason == "ready_for_review" or case.state != "needs_person":
            break
        item = world.open_item(case)
        keys = [choice.key for choice in item.choices]
        action = next(k for k in ("approve", "registered", "sorting_right") if k in keys)
        case = await world.engine.resolve(TENANT, item.id, Resolution(action), by=USER)
        if case.state == "waiting":
            world.later(hours=25)
            await world.engine.run_due(TENANT)
    case = world.case(case)
    assert case.reason == "ready_for_review", (case.stage, case.reason, case.detail)
    assert "still needs a person: referring provider" in case.detail
    desk, audit = _desk(world)
    view = await desk.view(TENANT, case.id)
    referring = next(item for item in view.decisions.items if item.key == "referring")
    assert referring.state == "needed" and referring.can_create
    assert referring.from_fax == "Lee Fixture · NPI 1234567893"
    item = world.open_item(case)
    with pytest.raises(ValidationError, match="referring provider"):
        await world.engine.resolve(TENANT, item.id, Resolution("approve"), by=USER)
    # A person adds the provider from the fax; the decision is theirs, and approval works.
    view = await desk.decide(TENANT, USER, case.id, "referring", action="create")
    referring = next(item for item in view.decisions.items if item.key == "referring")
    assert referring.state == "person" and referring.in_system.startswith("Lee Fixture")
    assert world.said(case)[-1].endswith(
        "Referring provider: added to your directory from the fax."
    )
    assert "Fixture" not in world.said(case)[-1].split(".")[0]
    case = await world.engine.resolve(TENANT, item.id, Resolution("approve"), by=USER)
    assert case.stage != "review"
    assert audit.records[-1].action == "intake.decision.create"


async def test_a_skipped_decision_counts_as_skipped_and_the_doctor_cannot_be_skipped() -> None:
    world = World()
    case = await world.one(REFERRED)
    desk, _audit = _desk(world)
    view = await desk.decide(TENANT, USER, case.id, "referring", action="skip")
    assert view.decisions.count("skipped") == 1 and view.decisions.needed == ()
    view = await desk.decide(TENANT, USER, case.id, "referring", action="reset")
    assert view.decisions.count("needed") == 1
    with pytest.raises(ValidationError):
        await desk.decide(TENANT, USER, case.id, "ordering_doctor", action="skip")
    with pytest.raises(ValidationError):
        await desk.decide(TENANT, USER, case.id, "patient", action="skip")


# ---- the item catalogue -----------------------------------------------------------------


CPAP_ONE = CatalogueItem(uuid4(), "CPAP-STD", "Standard CPAP machine", "E0601")
CPAP_RENTAL = CatalogueItem(uuid4(), "CPAP-RR", "CPAP machine rental RR", "E0601")
CPAP_TRAVEL = CatalogueItem(uuid4(), "CPAP-TRV", "Travel CPAP machine", "E0601")
HUMIDIFIER = CatalogueItem(uuid4(), "HUM-1", "Heated humidifier", "E0562")


def test_a_line_matches_the_only_item_billed_under_its_code() -> None:
    found = match_line(OrderItem("E0562"), [CPAP_ONE, HUMIDIFIER])
    assert (found.state, found.item) == ("matched", HUMIDIFIER)
    none = match_line(OrderItem("E0570"), [CPAP_ONE, HUMIDIFIER])
    assert none.state == "none" and none.item is None
    assert match_line(OrderItem("E0562"), []).state == "none"


def test_several_items_on_one_code_are_narrowed_by_modifiers_and_notes_or_asked() -> None:
    items = [CPAP_ONE, CPAP_RENTAL, CPAP_TRAVEL]
    asked = match_line(OrderItem("E0601"), items)
    assert asked.state == "several" and asked.item is None and len(asked.choices) == 3
    by_modifier = match_line(OrderItem("E0601", modifiers=("RR",)), items)
    assert (by_modifier.state, by_modifier.item) == ("matched", CPAP_RENTAL)
    by_note = match_line(OrderItem("E0601", notes="travel unit"), items)
    assert by_note.item == CPAP_TRAVEL
    picked = match_line(OrderItem("E0601"), items, str(CPAP_ONE.id))
    assert (picked.state, picked.item) == ("chosen", CPAP_ONE)
    assert match_line(OrderItem("E0601"), items, NO_ITEM).state == "skipped"


class Catalogue:
    def __init__(self, items: Sequence[CatalogueItem]) -> None:
        self.items = list(items)

    async def items_for(self, tenant_id: UUID, codes: Sequence[str]) -> list[CatalogueItem]:
        return [item for item in self.items if item.billing_code in codes]

    async def search(self, tenant_id: UUID, text: str, *, limit: int) -> list[CatalogueItem]:
        return [i for i in self.items if text.lower() in f"{i.code} {i.name} {i.id}".lower()]


async def test_the_order_tab_shows_each_line_with_its_match_and_a_pick_is_kept() -> None:
    world = World()
    case = await world.one()
    desk, audit = _desk(world, Catalogue([CPAP_ONE, CPAP_RENTAL, HUMIDIFIER]))
    view = await desk.catalogue(TENANT, case.id)
    assert [(line.hcpcs, line.state) for line in view.lines] == [
        ("E0601", "several"),
        ("E0562", "matched"),
    ]
    view = await desk.pick(TENANT, USER, case.id, hcpcs="E0601", item_id=str(CPAP_RENTAL.id))
    assert view.lines[0].state == "chosen" and view.lines[0].item == CPAP_RENTAL
    assert f"catalogue:E0601={CPAP_RENTAL.id}" in world.case(case).marks
    assert audit.records[-1].action == "intake.catalogue.pick"
    view = await desk.pick(TENANT, USER, case.id, hcpcs="E0601", item_id="")
    assert view.lines[0].state == "several"
    with pytest.raises(ValidationError):
        await desk.pick(TENANT, USER, case.id, hcpcs="E0570", item_id=NO_ITEM)


async def test_an_empty_or_missing_catalogue_never_blocks_the_order() -> None:
    world = World()
    case = await world.one()
    assert world.case(case).stage != "review" or world.case(case).reason != "ready_for_review"
    desk, _audit = _desk(world)
    view = await desk.catalogue(TENANT, case.id)
    assert not view.connected and all(line.state == "none" for line in view.lines)


# ---- the document filing map ------------------------------------------------------------


def test_the_filing_map_is_checked_and_falls_back_to_the_type_name() -> None:
    cleaned = clean_filing({"prescription": "  Rx  Orders ", "study": ""})
    assert cleaned == (("prescription", "Rx Orders"),)
    assert filed_under(cleaned, "prescription") == "Rx Orders"
    assert filed_under(cleaned, "study") == "Study or test result"
    with pytest.raises(ValidationError):
        clean_filing({"not_a_kind": "x"})
    with pytest.raises(ValidationError):
        clean_filing({"cmn": "a/b|c"})


async def test_the_filing_map_is_saved_with_the_settings_and_kept_through_json() -> None:
    world = World()
    desk, audit = _desk(world)
    saved = await desk.save_filing(TENANT, USER, {"cmn": "CMN Forms", "prescription": "Rx"})
    assert saved == (("prescription", "Rx"), ("cmn", "CMN Forms"))
    settings = world.store.agents[TENANT].settings
    assert settings.filing == saved
    assert settings_from_json(settings_json(settings)).filing == saved
    assert audit.records[-1].action == "intake.filing.save"


def test_the_folder_rides_on_the_document_but_not_in_the_compare() -> None:
    one = DmeDocument("IN-1-cmn-1.pdf", "application/pdf", b"x", "CMN", folder="CMN Forms")
    two = replace(one, folder="")
    assert one == two
