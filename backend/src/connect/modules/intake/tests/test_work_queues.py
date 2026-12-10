"""People's queues per work status, filing on an existing order with an alert to its
owner, patient match details and the order's item details (client wireframes W2, W3, W5,
W11)."""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from uuid import UUID

import pytest

from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.ports import Worker
from connect.modules.intake.application.queues import QueueDesk, last_order_words
from connect.modules.intake.domain.case import Case, Document, ReadValue, Resolution
from connect.modules.intake.domain.catalogue import CatalogueItem, LineMatch
from connect.modules.intake.domain.lists import merged
from connect.modules.intake.domain.matching import fuzzy_name, score_match
from connect.modules.intake.domain.order_lines import (
    fax_words,
    line_detail,
    rental_months,
    same_similar_route,
)
from connect.modules.intake.domain.order_overlap import (
    FaxFacts,
    alert_words,
    if_you_file,
    order_overlaps,
)
from connect.modules.intake.domain.orders import Order, OrderItem, Patient, PatientDetails
from connect.modules.intake.domain.patient_form import new_patient_form, prefill
from connect.modules.intake.domain.queue import (
    DOCS_FILED_MARK,
    WORK_STATUSES,
    case_status,
    clean_status_queues,
    queue_of,
    work_status,
)
from connect.modules.intake.domain.work_queues import (
    DEFAULT_STATUS_QUEUE,
    QUEUE_KEYS,
    StaffQueue,
    clean_overlap_days,
    clean_work_queues,
    may_take,
)
from connect.modules.intake.domain.workflow import Settings, clean_settings
from connect.modules.intake.infrastructure.repository import settings_from_json, settings_json
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, USER, World
from connect.platform.common.errors import (
    ConflictError,
    PermissionDeniedError,
    ValidationError,
)

ADMIN = Actor(USER, administrator=True)
MEMBER_ID = UUID("44444444-4444-4444-8444-444444444444")
OTHER_ID = UUID("55555555-5555-4555-8555-555555555555")
MEMBER = Actor(MEMBER_ID, administrator=False)
OTHER = Actor(OTHER_ID, administrator=False)
FIRST_PAGE = CPAP_FAX.split("\f")[0]
"""The order without its sleep study: it waits for the doctor's documents."""


class Listed:
    async def who(self, tenant_id: UUID) -> list[Worker]:
        return [
            Worker(USER, "Sample manager"),
            Worker(MEMBER_ID, "Sample member"),
            Worker(OTHER_ID, "Sample other"),
        ]


def _queues(world: World) -> QueueDesk:
    desk = IntakeDesk(world.store, world.engine, files=world.files, workers=Listed())
    return QueueDesk(world.store, world.engine, desk, workers=Listed())


def _alerts(world: World, case: Case) -> list[str]:
    return [
        item.detail
        for item in world.store.needs.values()
        if item.case_id == case.id and item.reason == "docs_filed" and item.state == "open"
    ]


# ---- statuses ------------------------------------------------------------------------------


def test_every_status_has_a_default_queue_and_a_next_action_when_open() -> None:
    assert {status.key for status in WORK_STATUSES} == set(DEFAULT_STATUS_QUEUE)
    for status in WORK_STATUSES:
        assert not status.open or status.next_action
        assert DEFAULT_STATUS_QUEUE[status.key] in ("", *QUEUE_KEYS)


def test_new_fax_and_indexing_review_are_told_apart() -> None:
    assert work_status("sort", "running").key == "new_fax"
    assert work_status("read", "waiting").key == "new_fax"
    assert work_status("read", "needs_person", reason="confirm_field").key == "indexing"
    assert work_status("sort", "needs_person", reason="unknown_fax").key == "indexing"


def test_auth_sent_by_fax_is_its_own_status() -> None:
    assert work_status("authorization", "waiting", waiting_for="authorization").key == (
        "auth_submitted"
    )
    assert work_status("authorization", "waiting", waiting_for="authorization_fax").key == (
        "auth_fax"
    )


def test_docs_filed_shows_until_acknowledged_but_not_on_a_closed_order() -> None:
    assert work_status("documents", "waiting", docs_filed=True).key == "docs_filed"
    assert work_status("documents", "closed", docs_filed=True).key == "closed"
    assert work_status("done", "done", docs_filed=True).key == "finished"


# ---- queues --------------------------------------------------------------------------------


def test_queues_are_cleaned_renamed_and_mapped() -> None:
    cleaned = clean_work_queues([StaffQueue("auth", "  Prior   auth ", (MEMBER_ID, MEMBER_ID))])
    assert [queue.key for queue in cleaned] == list(QUEUE_KEYS)
    auth = next(queue for queue in cleaned if queue.key == "auth")
    assert (auth.name, auth.members) == ("Prior auth", (MEMBER_ID,))
    with pytest.raises(ValidationError):
        clean_work_queues([StaffQueue("intake", " ")])
    with pytest.raises(ValidationError):
        clean_overlap_days(0)
    assert clean_status_queues({"ready": "intake", "indexing": "intake"}) == (("ready", "intake"),)
    with pytest.raises(ValidationError):
        clean_status_queues({"nonsense": "intake"})
    with pytest.raises(ValidationError):
        clean_status_queues({"ready": "nowhere"})
    settings = replace(Settings(), work_queues=cleaned, status_queues=(("ready", "intake"),))
    ready = next(status for status in WORK_STATUSES if status.key == "ready")
    new_fax = next(status for status in WORK_STATUSES if status.key == "new_fax")
    assert queue_of(ready, settings) == next(q for q in cleaned if q.key == "intake")
    assert queue_of(new_fax, settings) is None


def test_queues_and_the_window_survive_saving() -> None:
    settings = clean_settings(
        replace(
            Settings(),
            work_queues=clean_work_queues([StaffQueue("csr", "Front desk", (MEMBER_ID,))]),
            status_queues=(("ready", "intake"),),
            overlap_days=14,
        )
    )
    back = settings_from_json(settings_json(settings))
    assert back.work_queues == settings.work_queues
    assert back.status_queues == (("ready", "intake"),)
    assert back.overlap_days == 14
    assert settings_from_json({}).overlap_days == 30


def test_who_may_take_from_a_queue() -> None:
    queue = StaffQueue("auth", "Auth", (MEMBER_ID,))
    assert may_take(MEMBER_ID, queue, administrator=False)
    assert not may_take(OTHER_ID, queue, administrator=False)
    assert may_take(OTHER_ID, queue, administrator=True)
    assert may_take(OTHER_ID, StaffQueue("auth", "Auth"), administrator=False)


async def test_saving_queues_checks_people_and_only_a_manager_saves() -> None:
    world = World()
    desk = _queues(world)
    queues = [StaffQueue("intake", "Intake team", (MEMBER_ID,))]
    with pytest.raises(PermissionDeniedError):
        await desk.save(TENANT, MEMBER, queues=queues, status_queues={}, overlap_days=30)
    stranger = UUID("66666666-6666-4666-8666-666666666666")
    with pytest.raises(ValidationError):
        await desk.save(
            TENANT,
            ADMIN,
            queues=[StaffQueue("intake", "Intake", (stranger,))],
            status_queues={},
            overlap_days=30,
        )
    saved = await desk.save(
        TENANT, ADMIN, queues=queues, status_queues={"ready": "intake"}, overlap_days=21
    )
    assert saved.overlap_days == 21
    assert saved.status_queues["ready"] == "intake"
    assert saved.status_queues["auth_fax"] == "auth"
    assert next(q for q in saved.queues if q.key == "intake").members == (MEMBER_ID,)


async def test_a_queue_member_takes_an_order_and_others_cannot() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    assert case_status(case).key == "docs_missing"
    desk = _queues(world)
    await desk.save(
        TENANT,
        ADMIN,
        queues=[StaffQueue("doc_follow_up", "Doc follow-up", (MEMBER_ID,))],
        status_queues={},
        overlap_days=30,
    )
    with pytest.raises(PermissionDeniedError):
        await desk.take(TENANT, OTHER, case.id)
    taken = await desk.take(TENANT, MEMBER, case.id)
    assert taken.assigned_to == MEMBER_ID
    with pytest.raises(ValidationError):
        await desk.give(TENANT, ADMIN, case.id, OTHER_ID)
    # A manager may take it from anyone; then the member cannot take it back alone.
    given = await desk.take(TENANT, ADMIN, case.id)
    assert given.assigned_to == USER
    with pytest.raises(ConflictError):
        await desk.take(TENANT, MEMBER, case.id)


# ---- filing on an existing order -------------------------------------------------------------


def _order(
    number: str,
    codes: tuple[str, ...],
    *,
    state: str = "open",
    days_ago: int = 3,
    npi: str = "1999999984",
) -> Order:
    return Order(
        id=UUID(int=int(number[-1]) + 10),
        tenant_id=TENANT,
        patient_id=UUID(int=1),
        number=number,
        items=tuple(OrderItem(code) for code in codes),
        state=state,  # type: ignore[arg-type]
        new_setup=True,
        created_at=NOW - timedelta(days=days_ago),
        physician_npi=npi,
    )


def test_overlap_reasons_say_codes_doctor_and_window() -> None:
    fax = FaxFacts(frozenset({"E0601"}), doctor_npi="1999999984", kinds=frozenset({"chart_notes"}))
    near = _order("SO-1", ("E0601",))
    far = _order("SO-2", ("E0601", "A7030"), days_ago=45, npi="1000000004")
    closed = _order("SO-3", ("A7030",), state="done", days_ago=400)
    found = order_overlaps(
        fax, NOW, [closed, far, near], days=30, waiting_for_documents=frozenset({near.id})
    )
    assert [o.order.number for o in found] == ["SO-1", "SO-2", "SO-3"]
    assert found[0].reason == (
        "Overlap: same HCPCS (E0601), same referring provider, within 30 days. "
        "This fax may be the requested chart notes."
    )
    assert found[1].reason == "Overlap: same HCPCS (E0601), made 45 days from the fax."
    assert not found[2].fileable and found[2].reason.startswith("Closed.")
    narrow = order_overlaps(fax, NOW, [near], days=2)
    assert "made 3 days from the fax" in narrow[0].reason


def test_alert_and_if_you_file_words() -> None:
    documents = (Document("chart_notes", (1, 2)), Document("prescription", (3,)))
    assert alert_words("SO-1", "IN-9", documents) == (
        "New documents filed on order SO-1 from fax IN-9: 2 pages of chart notes, "
        "1 page of prescription."
    )
    assert if_you_file("SO-1", documents, "Sample member").startswith(
        "Pages 1 to 3 are added to the documents of order SO-1, an alert goes to the order "
        "owner (Sample member), and qualification runs again."
    )


async def test_a_person_files_on_an_order_and_its_owner_acknowledges_the_alert() -> None:
    world = World()
    first = await world.one(FIRST_PAGE)
    first = await world.engine._store.get_case(TENANT, first.id)  # pyright: ignore[reportPrivateUsage]
    assert first is not None
    world.store.cases[first.id] = replace(first, assigned_to=MEMBER_ID)
    # Some of the same products: a person decides.
    second = await world.one(FIRST_PAGE.replace("E0601, E0562", "E0601"))
    assert second.reason == "which_order"
    item = world.open_item(second)
    choice = next(c for c in item.choices if c.key == str(first.order_id))
    assert "same HCPCS (E0601)" in choice.why and "within 30 days" in choice.why

    view = await _queues(world).order_match(TENANT, item.id)
    shown = view.choices[0]
    assert shown.overlap.fileable and shown.owner == "Sample member"
    assert "alert goes to the order owner (Sample member)" in shown.if_you_file
    assert shown.alert.startswith("New documents filed on order")

    filed = await world.engine.resolve(
        TENANT, item.id, Resolution(str(first.order_id), {}, ""), by=USER
    )
    assert filed.state == "closed" and filed.filed_on == first.order_id
    target = world.case(first)
    assert DOCS_FILED_MARK in target.marks
    alerts = [
        i for i in world.store.needs.values() if i.case_id == target.id and i.reason == "docs_filed"
    ]
    assert len(alerts) == 1 and alerts[0].assigned_to == MEMBER_ID
    assert alerts[0].choices[0].label == "Acknowledge"
    assert any("filed on it" in line for line in world.said(target))
    assert case_status(world.case(first)).key == "docs_filed"

    await world.engine.resolve(
        TENANT, alerts[0].id, Resolution("acknowledge", {}, ""), by=MEMBER_ID
    )
    after = world.case(first)
    assert DOCS_FILED_MARK not in after.marks
    assert case_status(after).key != "docs_filed"
    assert not _alerts(world, after)


async def test_a_closed_order_cannot_take_documents() -> None:
    world = World()
    first = await world.one(FIRST_PAGE)
    second = await world.one(FIRST_PAGE.replace("E0601, E0562", "E0601"))
    item = world.open_item(second)
    order = world.store.orders[first.order_id]  # pyright: ignore[reportArgumentType]
    world.store.orders[order.id] = replace(order, state="done")
    with pytest.raises(ConflictError):
        await world.engine.resolve(TENANT, item.id, Resolution(str(order.id), {}, ""), by=USER)


async def test_every_filing_on_an_order_past_qualification_checks_it_again() -> None:
    world = World()
    first = await world.one(FIRST_PAGE)
    # Past qualification and waiting on the payer, as an order at authorization does.
    world.store.cases[first.id] = replace(
        world.case(first), stage="authorization", state="waiting", waiting_for="authorization"
    )
    checked: list[UUID] = []

    async def counting(case: Case) -> Case:
        checked.append(case.id)
        await world.store.save_case(case)
        return case

    world.engine._check_again = counting  # type: ignore[method-assign]
    for _ in range(2):
        filed = await world.one(CPAP_FAX)
        assert filed.filed_on == first.order_id
    assert checked == [first.id, first.id]
    # Two alerts, so it stays "Docs filed" until both are acknowledged.
    assert len(_alerts(world, first)) == 2


# ---- patient match details -------------------------------------------------------------------


def _details(first: str = "Testa", **more: str) -> PatientDetails:
    return PatientDetails(first, "Sampleton", "1957-03-04", **more)  # type: ignore[arg-type]


def test_a_fuzzy_name_is_only_a_label() -> None:
    on_file = Patient(UUID(int=5), TENANT, _details("Testa J"), NOW)
    fax = _details("Testa")
    assert fuzzy_name(fax, on_file.details)
    assert not fuzzy_name(fax, _details("Testa"))
    # The score is the same with or without the middle initial: the label changes nothing.
    assert (
        score_match(fax, on_file).score
        == score_match(fax, Patient(UUID(int=6), TENANT, fax, NOW)).score
    )


def test_the_new_patient_form_is_filled_and_checked() -> None:
    lists = merged({})
    form = prefill(_details(phone="(555) 010-0142"))
    assert (form.first_name, form.dob, form.mobile) == ("Testa", "1957-03-04", "5550100142")
    assert new_patient_form({}, lists) is None
    with pytest.raises(ValidationError):
        new_patient_form(
            {"new_first_name": "Testa", "new_last_name": "", "new_dob": "03/04/1957"}, lists
        )
    with pytest.raises(ValidationError):
        new_patient_form(
            {
                "new_first_name": "A",
                "new_last_name": "B",
                "new_dob": "03/04/1957",
                "new_gender": "Z",
            },
            lists,
        )
    checked = new_patient_form(
        {
            "new_first_name": "Testa",
            "new_last_name": "Sampleton",
            "new_dob": "03/04/1957",
            "new_gender": "F",
            "new_mobile": "555 010 0142",
            "new_email": "testa@example.test",
            "new_contact": "TEXT",
            "new_language": "es",
        },
        lists,
    )
    assert checked is not None
    made = checked.details(_details("Wrong"))
    assert (made.first_name, made.gender, made.mobile, made.contact_methods, made.language) == (
        "Testa",
        "F",
        "5550100142",
        ("TEXT",),
        "es",
    )


async def test_match_details_and_creating_a_new_patient_from_the_corrected_form() -> None:
    world = World()
    first = await world.one()
    lookalike = (
        CPAP_FAX.replace("ZZT0001234", "OTHER777")
        .replace("(555) 010-0142", "(555) 010-0177")
        .replace("75001", "75999")
    )
    second = await world.one(lookalike)
    assert second.reason == "which_patient"
    item = world.open_item(second)
    details = await _queues(world).match_details(TENANT, item.id)
    assert details.fax_id == second.fax_id and details.pages == (1, 2)
    extra = details.candidates[0]
    assert extra.patient_id == first.patient_id
    assert not extra.record_number_kept and len(extra.record_number) == 8
    assert extra.last_order.endswith("E0601, E0562 (new setup)")
    assert details.form.first_name == "Testa"
    # Nothing was linked by looking.
    assert world.case(second).patient_id is None

    made = await world.engine.resolve(
        TENANT,
        item.id,
        Resolution(
            "new",
            {
                "new_first_name": "Testa",
                "new_last_name": "Sampleton-Other",
                "new_dob": "03/04/1957",
                "new_gender": "F",
                "new_mobile": "",
                "new_email": "",
                "new_contact": "",
                "new_language": "",
            },
            "",
        ),
        by=USER,
    )
    assert made.patient_id is not None and made.patient_id != first.patient_id
    assert "patient:new" in made.marks
    assert world.patient(made.patient_id).details.last_name == "Sampleton-Other"


def test_last_order_words() -> None:
    assert last_order_words([]) == ""
    older = _order("SO-1", ("A7030",), days_ago=300)
    newer = replace(_order("SO-2", ("E0601",), days_ago=10), new_setup=False)
    assert last_order_words([older, newer]) == (
        f"{(NOW - timedelta(days=10)).date().isoformat()}: E0601 (resupply)"
    )


# ---- order items and the Same or Similar banner ----------------------------------------------


def test_descriptions_come_from_the_catalogue_then_the_fax() -> None:
    quote = ReadValue(
        "hcpcs_codes",
        "A7030",
        "A7030",
        "ai",
        1,
        "[X] A7030 Full face mask   [ ] A7034 Nasal mask",
    )
    assert fax_words("A7030", [quote]) == "Full face mask"
    item = CatalogueItem(UUID(int=9), "MASK-FF", "ResMed full face mask", "A7030")
    matched = LineMatch("A7030", "matched", item, "")
    assert (
        line_detail("A7030", "PUR", None, matched, [quote]).description == "ResMed full face mask"
    )
    from_fax = line_detail("A7030", "PUR", None, None, [quote])
    assert (from_fax.description, from_fax.source, from_fax.rental_words) == (
        "Full face mask",
        "fax",
        "",
    )
    assert line_detail("E0601", "RENT", None, None, []).source == "none"


def test_rental_months_from_the_length_of_need() -> None:
    assert rental_months("RENT", 99) == 13
    assert rental_months("RENT", 6) == 6
    assert rental_months("RENT", None) is None
    assert rental_months("PUR", 99) is None
    assert line_detail("E0601", "RENT", 99, None, []).rental_words == "Rental (13 mo)"
    assert line_detail("E0601", "RENT", None, None, []).rental_words == "Rental (months not known)"


def test_the_same_or_similar_banner_follows_the_engines_route() -> None:
    def route(**kw: object) -> str:
        base: dict[str, object] = {
            "new_setup": True,
            "runs": True,
            "payer_known": True,
            "medicare": True,
            "state": "TX",
        }
        return same_similar_route(**{**base, **kw}).kind  # type: ignore[arg-type]

    assert route() == "portal"
    assert (
        "myCGS"
        in same_similar_route(
            new_setup=True, runs=True, payer_known=True, medicare=True, state="TX"
        ).words
    )
    assert (
        "Noridian"
        in same_similar_route(
            new_setup=True, runs=True, payer_known=True, medicare=True, state="CA"
        ).words
    )
    assert route(state="") == "state_needed"
    assert route(medicare=False) == "call"
    assert route(payer_known=False) == "payer_unknown"
    assert route(runs=False) == "off"
    assert route(new_setup=False) == "none"


async def test_item_details_for_an_order() -> None:
    world = World()
    case = await world.one()
    found = await _queues(world).items(TENANT, case.id)
    assert [line.hcpcs for line in found.lines] == ["E0601", "E0562"]
    assert found.same_similar.kind in ("done", "call", "portal", "payer_unknown", "state_needed")
