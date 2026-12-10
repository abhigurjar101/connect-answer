"""The order's Documents tab (design review items 1 to 3, 2 December 2026): files attached
on an order go through the sorter and readers and are filed there without matching; the
required-documents checklist; "Suggested order" for late documents without a barcode, never
filed on a score; and the "What is waiting" summary. Synthetic data only."""

from __future__ import annotations

from dataclasses import replace
from uuid import UUID

import pytest

from connect.modules.intake.application.desk import Actor, IntakeDesk
from connect.modules.intake.application.engine import ATTACHED, ATTACHED_BY
from connect.modules.intake.application.ports import Worker
from connect.modules.intake.domain.case import Case, NeedsYou, Resolution, RuleCheck, RuleMark
from connect.modules.intake.domain.case_documents import checklist, waiting_lines
from connect.modules.intake.domain.orders import Document
from connect.modules.intake.domain.review import relabel
from connect.modules.intake.tests.fakes import CPAP_FAX, NOW, TENANT, USER, World
from connect.platform.audit import AuditRecord
from connect.platform.common.errors import ConflictError, ValidationError

FIRST_PAGE = CPAP_FAX.split("\f")[0]
STUDY = "SLEEP STUDY\nAHI: 22 events per hour\n"
MEMBER_ID = UUID("44444444-4444-4444-8444-444444444444")
ME = Actor(USER, administrator=False)


class Listed:
    async def who(self, tenant_id: UUID) -> list[Worker]:
        return [Worker(USER, "Sample Manager"), Worker(MEMBER_ID, "Sample Member")]


class Audit:
    def __init__(self) -> None:
        self.entries: list[AuditRecord] = []

    async def record(self, entry: AuditRecord) -> None:
        self.entries.append(entry)


def _desk(world: World, audit: Audit | None = None) -> IntakeDesk:
    return IntakeDesk(
        world.store,
        world.engine,
        files=world.files,
        now=lambda: world.clock,
        workers=Listed(),
        audit=audit,
    )


def _file(text: str, name: str = "scan.txt") -> tuple[str, str, bytes]:
    return (name, "text/plain", text.encode())


# ---- attaching -------------------------------------------------------------------------


async def test_an_attached_file_is_read_filed_on_this_order_and_qualification_runs() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    assert (case.stage, case.waiting_for) == ("documents", "doctor")
    patients, orders = len(world.contact_store.rows), len(world.store.orders)
    audit = Audit()

    [outcome] = await _desk(world, audit).attach(TENANT, ME, case.id, [_file(STUDY)])

    assert outcome.filed and outcome.pages == 1
    assert [d.kind for d in outcome.documents] == ["study"]
    resumed = world.case(case)
    # Qualification ran again: the order no longer waits for the sleep study.
    assert resumed.stage == "authorization" and resumed.missing == ()
    assert any(d.kind == "study" and d.fax_id == outcome.fax_id for d in resumed.documents)
    # Filed without matching: no new patient, no new order, no "which" question.
    assert len(world.contact_store.rows) == patients and len(world.store.orders) == orders
    assert not any(i.reason in ("which_patient", "which_order") for i in world.store.needs.values())
    said = world.said(case)
    assert any(
        line.startswith("Sample Manager attached a file (1 page: Study or test result)")
        for line in said
    )
    # The attached case says who attached it, by id only.
    attached = world.store.cases[outcome.case_id] if outcome.case_id else None
    assert attached is not None and attached.filed_on == case.order_id
    assert f"{ATTACHED}{case.id}" in attached.marks and f"{ATTACHED_BY}{USER}" in attached.marks
    # The audit entry holds counts only: no file name, no patient.
    [entry] = audit.entries
    assert entry.action == "intake.documents.attached" and entry.target_id == str(case.id)
    assert dict(entry.detail) == {"files": 1, "filed": 1, "pages": 1, "unreadable": 0}
    assert "scan" not in entry.detail_json()


async def test_several_files_at_once_and_the_owner_is_alerted_unless_they_attached_them() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    world.store.cases[case.id] = replace(world.case(case), assigned_to=MEMBER_ID)
    notes = "CHART NOTES\nPatient seen for snoring.\n"
    outcomes = await _desk(world).attach(TENANT, ME, case.id, [_file(STUDY), _file(notes)])
    assert [o.filed for o in outcomes] == [True, True]
    alerts = [
        i for i in world.store.needs.values() if i.case_id == case.id and i.reason == "docs_filed"
    ]
    assert len(alerts) == 2  # someone else attached them: the owner hears of each

    mine = World()
    own = await mine.one(FIRST_PAGE)
    mine.store.cases[own.id] = replace(mine.case(own), assigned_to=USER)
    await _desk(mine).attach(TENANT, ME, own.id, [_file(STUDY)])
    assert not [i for i in mine.store.needs.values() if i.reason == "docs_filed"]


async def test_attaching_is_refused_where_nothing_can_be_filed() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    desk = _desk(world)
    with pytest.raises(ValidationError, match="PDF, TIFF, PNG or JPEG"):
        await desk.attach(TENANT, ME, case.id, [("x.doc", "application/msword", b"x")])
    with pytest.raises(ValidationError, match="empty"):
        await desk.attach(TENANT, ME, case.id, [("x.pdf", "application/pdf", b"")])
    with pytest.raises(ValidationError, match="at most 10"):
        await desk.attach(TENANT, ME, case.id, [_file(STUDY)] * 11)
    world.store.cases[case.id] = replace(world.case(case), state="closed")
    with pytest.raises(ConflictError, match="finished or closed"):
        await desk.attach(TENANT, ME, case.id, [_file(STUDY)])
    view = await desk.documents.view(TENANT, case.id)
    assert view.attach_problem.startswith("This order is finished or closed")


async def test_a_fax_that_is_not_an_order_yet_cannot_take_files() -> None:
    world = World()
    held = await world.one("SOMETHING ELSE ENTIRELY\nHello.\n")
    assert held.order_id is None
    with pytest.raises(ConflictError, match="not an order yet"):
        await _desk(world).attach(TENANT, ME, held.id, [_file(STUDY)])


# ---- the checklist and the page types --------------------------------------------------


async def test_the_checklist_says_present_asked_and_expired() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    view = await _desk(world).documents.view(TENANT, case.id)
    by_key = {line.key: line for line in view.checklist}
    assert by_key["prescription"].status == "present"
    assert by_key["prescription"].received_at == NOW
    assert by_key["prescription"].pages[0].fax_id is None
    assert by_key["study"].status == "asked" and by_key["study"].asked_at is not None
    assert [f.own for f in view.files] == [True]

    # A signature older than the rules allow makes the prescription expired.
    old = RuleCheck(
        "signed_within_days", "signature", "A signature under 6 months old", ("E0601",), False
    )
    expired = replace(world.case(case), checks=(*world.case(case).checks, old))
    lines = {line.key: line for line in checklist(expired, {None: NOW})}
    assert lines["prescription"].status == "expired"
    assert lines["prescription"].detail == "A signature under 6 months old"
    # A person's mark counts as they marked it.
    marked = replace(expired, rule_marks=(RuleMark(old.id, True, "Re-signed", USER, NOW),))
    assert {line.key: line for line in checklist(marked, {None: NOW})}[
        "prescription"
    ].status == "present"


async def test_the_files_list_names_who_attached_a_file() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    desk = _desk(world)
    [outcome] = await desk.attach(TENANT, ME, case.id, [_file(STUDY)])
    view = await desk.documents.view(TENANT, case.id)
    later = next(f for f in view.files if not f.own)
    assert later.fax_id == outcome.fax_id and later.added_by == "Sample Manager"
    assert [d.kind for d in later.documents] == ["study"]
    study = next(line for line in view.checklist if line.key == "study")
    assert study.status == "present" and study.pages[0].fax_id == outcome.fax_id


async def test_a_page_of_a_later_fax_can_be_given_another_type() -> None:
    later = UUID(int=77)
    documents = (Document("prescription", (1,)), Document("study", (1, 2), later))
    assert relabel(documents, 2, "chart_notes", later) == (
        Document("prescription", (1,)),
        Document("study", (1,), later),
        Document("chart_notes", (2,), later),
    )
    world = World()
    case = await world.one(FIRST_PAGE)
    desk = _desk(world)
    [outcome] = await desk.attach(TENANT, ME, case.id, [_file(STUDY + "\f" + STUDY)])
    changed = await desk.reclassify(TENANT, ME, case.id, 2, "chart_notes", outcome.fax_id)
    kinds = [(d.kind, d.pages) for d in changed.documents if d.fax_id == outcome.fax_id]
    assert ("chart_notes", (2,)) in kinds
    assert "A person classified page 2 of a later fax as chart notes." in world.said(case)


# ---- "Suggested order" -----------------------------------------------------------------


async def test_a_late_document_is_suggested_never_filed_on_a_score() -> None:
    world = World()
    first = await world.one(FIRST_PAGE)
    second = await world.one(FIRST_PAGE.replace("E0601, E0562", "E0601"))
    assert second.reason == "which_order" and second.filed_on is None
    desk = _desk(world)

    on_fax = await desk.documents.view(TENANT, second.id)
    [suggested] = on_fax.suggestions
    assert suggested.order_id == first.order_id and suggested.order_case_id == first.id
    assert "same HCPCS (E0601)" in suggested.reason
    on_order = await desk.documents.view(TENANT, first.id)
    [here] = on_order.suggestions
    assert here.item_id == suggested.item_id and here.fax_case_number == second.number

    # File here: the person's answer, by the order's id.
    filed = await world.engine.resolve(
        TENANT, here.item_id, Resolution(str(first.order_id)), by=USER
    )
    assert filed.filed_on == first.order_id
    assert not (await desk.documents.view(TENANT, first.id)).suggestions


async def test_not_this_order_takes_the_order_off_and_files_nothing() -> None:
    world = World()
    first = await world.one(FIRST_PAGE)
    second = await world.one(FIRST_PAGE.replace("E0601, E0562", "E0601"))
    item = world.open_item(second)
    desk = _desk(world)
    assert first.order_id is not None
    left = await desk.documents.not_this_order(TENANT, USER, item.id, first.order_id)
    assert all(c.key != str(first.order_id) for c in left.choices)
    assert left.state == "open" and "None of the patient's open orders" in left.detail
    assert world.case(second).filed_on is None
    assert not (await desk.documents.view(TENANT, first.id)).suggestions
    assert any("is not for this order" in line for line in world.said(first))
    with pytest.raises(ValidationError, match="not suggested"):
        await desk.documents.not_this_order(TENANT, USER, left.id, first.order_id)
    with pytest.raises(ConflictError, match="no longer waiting"):
        await desk.documents.not_this_order(TENANT, USER, item.id, first.order_id)
    # The same question waits, without that order, and keeps when it was first asked.
    assert world.open_item(second).id == left.id and left.created_at == item.created_at


# ---- "What is waiting" -----------------------------------------------------------------


async def test_what_is_waiting_names_the_doctor_since_when_and_the_next_reminder() -> None:
    world = World()
    case = await world.one(FIRST_PAGE)
    view = await _desk(world).documents.view(TENANT, case.id)
    [line] = view.waiting
    assert line.what.startswith("Documents from the doctor: ")
    assert "sleep study" in line.what.casefold()
    assert line.waits_on.startswith("The doctor's office")
    assert line.since is not None and line.next_at == world.case(case).wait_until
    assert line.next_action  # the next reminder in words


def test_an_open_item_waits_on_its_person_and_nothing_waits_on_a_working_order() -> None:
    case = Case(
        id=UUID(int=1),
        tenant_id=TENANT,
        fax_id=UUID(int=2),
        number="IN-1",
        part=1,
        kind="new_order",
        documents=(),
        stage="eligibility",
        state="needs_person",
        created_at=NOW,
        updated_at=NOW,
    )
    item = NeedsYou(
        id=UUID(int=3),
        tenant_id=TENANT,
        case_id=case.id,
        reason="insurance_problem",
        sub="eligibility_checker",
        stage="eligibility",
        detail="Coverage not found.",
        choices=(),
        created_at=NOW,
        assigned_to=MEMBER_ID,
    )
    [line] = waiting_lines(case, [item], names={MEMBER_ID: "Sample Member"})
    assert line.waits_on == "Sample Member" and line.since == NOW
    assert line.what.endswith("Coverage not found.") and line.next_at is None
    assert waiting_lines(replace(case, state="running"), []) == ()
