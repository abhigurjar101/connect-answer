"""Resupply, final parity round, with the records in memory. All names are invented.

- An enrolment's primary mask and tubing: a person sets or clears it, with history; the
  next cycle takes only the primary's item of the role, with its product and size, and the
  order is made for it.
- Question sets per order type.
- An audience from a filter: a preview count, then pause, stop or resume them all only
  when the count is still the one the person saw; a draft broadcast to them; enrolling the
  contacts whose orders fit.
- The contact's own answer by secure link: the ask carries a link; the page shows the
  items and the questions one at a time; the contact confirms, waits or declines; the link
  is then used.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.resupply.application.ports import (
    Candidate,
    CandidateFilter,
    ContactState,
    EnrolmentFilter,
    OriginalOrder,
    PolicyState,
)
from connect.modules.resupply.application.service import ProgramDraft, link_days
from connect.modules.resupply.domain.cycles import Confirmation
from connect.modules.resupply.domain.primary import PrimaryLine, chosen_items, clean_primary
from connect.modules.resupply.domain.programs import Program, ProgramItem, check_item
from connect.modules.resupply.domain.questions import Question, applies
from connect.modules.resupply.tests.fakes import (
    DraftBroadcasts,
    FixedCandidates,
    MemoryLinks,
)
from connect.modules.resupply.tests.test_questions import FITS, QuestionRig, draft
from connect.modules.resupply.tests.test_resupply import CONTACT, NOW, ORDER, TENANT, TODAY, USER
from connect.platform.common.errors import ConflictError, NotFoundError, ValidationError

FULL_FACE = ProgramItem(code="A7030", label="Full face mask", every_days=90, role="mask")
NASAL = ProgramItem(code="A7034", label="Nasal mask", every_days=90, role="mask")
TUBING = ProgramItem(code="A7037", label="Tubing", every_days=90, role="tubing")
HEATED = ProgramItem(code="A4604", label="Heated tubing", every_days=90, role="tubing")
CUSHION = ProgramItem(code="A7032", label="Mask cushion", every_days=30, quantity=2, max_quantity=2)
SECOND = UUID("77777777-7777-4777-8777-777777777777")
THIRD = UUID("88888888-8888-4888-8888-888888888888")
BRANCH = UUID("99999999-9999-4999-8999-999999999999")


class FinalRig(QuestionRig):
    def __init__(self) -> None:
        super().__init__()
        self.links = MemoryLinks()
        self.broadcasts = DraftBroadcasts()
        self.candidates = FixedCandidates()
        service = self.service
        service._links = self.links  # pyright: ignore[reportPrivateUsage]
        service._broadcasts = self.broadcasts  # pyright: ignore[reportPrivateUsage]
        service._candidates = self.candidates  # pyright: ignore[reportPrivateUsage]

    async def masks(self) -> UUID:
        program = await self.service.add_program(
            TENANT,
            USER,
            ProgramDraft(
                name="Masks and tubing", items=(FULL_FACE, NASAL, TUBING, HEATED, CUSHION)
            ),
        )
        enrolment = await self.service.enrol(
            TENANT, USER, program_id=program.id, contact_id=CONTACT, order_id=ORDER
        )
        for item in (FULL_FACE, NASAL, TUBING, HEATED):
            self.delivered(item.code, TODAY - timedelta(days=88))
        self.delivered("A7032", TODAY - timedelta(days=28))
        return enrolment.id


# ---- the primary mask and tubing ------------------------------------------------------------


def test_an_item_role_is_checked() -> None:
    assert check_item(NASAL).role == "mask"
    with pytest.raises(ValidationError, match="role"):
        check_item(ProgramItem(code="A7030", label="x", every_days=30, role="hose"))  # type: ignore[arg-type]


def test_a_primary_names_an_item_of_its_role() -> None:
    items = (FULL_FACE, NASAL, TUBING)
    codes = ("A7030", "A7034", "A7037")
    line = clean_primary(
        "mask", " a7034 ", product=" Nasal  N1 ", size="M", items=items, codes=codes
    )
    assert line.code == "A7034" and line.text == "Nasal N1, M"
    with pytest.raises(ValidationError, match="not a mask"):
        clean_primary("mask", "A7037", product="", size="", items=items, codes=codes)
    with pytest.raises(ValidationError, match="not an item of this enrolment"):
        clean_primary("tubing", "A4604", product="", size="", items=items, codes=codes)
    kept = chosen_items(items, (PrimaryLine(role="mask", code="A7034"),))
    assert [i.code for i in kept] == ["A7034", "A7037"]


async def test_the_primary_fills_the_cycle_and_the_order() -> None:
    rig = FinalRig()
    enrolment_id = await rig.masks()
    changed = await rig.service.set_primary(
        TENANT, USER, enrolment_id, "mask", code="A7034", product="Nasal N1", size="Medium"
    )
    assert changed.primary_of("mask") is not None
    await rig.service.set_primary(
        TENANT, USER, enrolment_id, "tubing", code="A4604", product="Heated", reason="new machine"
    )
    await rig.service.run(TENANT)
    (cycle,), _ = await rig.service.cycles(TENANT, enrolment_id=enrolment_id)
    assert {i.code for i in cycle.items} == {"A7034", "A4604", "A7032"}
    assert next(i for i in cycle.items if i.code == "A7034").product == "Nasal N1, Medium"

    await rig.service.confirm(
        TENANT,
        cycle.id,
        Confirmation(by="person", quantities=(("A7034", 1), ("A4604", 1))),
        by=USER,
    )
    assert {code for code, _q in rig.orders.made[0].items} == {"A7034", "A4604"}


async def test_a_primary_change_is_kept_and_can_be_cleared() -> None:
    rig = FinalRig()
    enrolment_id = await rig.masks()
    await rig.service.set_primary(TENANT, USER, enrolment_id, "mask", code="A7030")
    await rig.service.set_primary(TENANT, USER, enrolment_id, "mask", code="A7034", reason="fit")
    # The same again changes nothing.
    await rig.service.set_primary(TENANT, USER, enrolment_id, "mask", code="A7034")
    cleared = await rig.service.set_primary(TENANT, USER, enrolment_id, "mask", code="")
    assert cleared.primary == ()
    history = await rig.service.primary_history(TENANT, enrolment_id)
    assert [(c.before and c.before.code, c.after and c.after.code) for c in history] == [
        (None, "A7030"),
        ("A7030", "A7034"),
        ("A7034", None),
    ]
    assert history[1].reason == "fit" and history[1].by_user == USER
    with pytest.raises(ValidationError, match="no primary"):
        await rig.service.set_primary(TENANT, USER, enrolment_id, "mask", code="")
    with pytest.raises(NotFoundError):
        await rig.service.primary_history(uuid4(), enrolment_id)


# ---- question sets per order type ------------------------------------------------------------


def test_a_set_for_order_types_applies_only_to_them() -> None:
    found = draft(FITS)
    typed = replace(found, order_types=("RESUPPLY",))
    assert applies(found, ("A7032",), "P1", "") and applies(found, ("A7032",), "P1", "NEW")
    assert applies(typed, ("A7032",), "P1", "resupply")
    assert not applies(typed, ("A7032",), "P1", "NEW") and not applies(typed, ("A7032",), "P1", "")


async def test_a_cycle_asks_the_sets_of_its_order_type() -> None:
    rig = FinalRig()
    rig.orders.originals[ORDER] = OriginalOrder(
        id=ORDER, contact_id=CONTACT, codes=frozenset({"E0601"}), order_type="RESUPPLY"
    )

    await rig.service.save_question_set(
        TENANT, USER, replace(draft(FITS), order_types=("resupply",))
    )
    other = Question(key="other", text="Only for rentals?", kind="yes_no")
    await rig.service.save_question_set(
        TENANT, USER, replace(draft(other), order_types=("RENTAL",))
    )
    cycle_id = await rig.asking()
    asked = await rig.service.cycle_questions(TENANT, cycle_id)
    assert [q.key for s in asked.sets for q in s.questions] == ["mask_fits"]
    assert asked.sets[0].order_types == ("RESUPPLY",)


# ---- an audience from a filter ---------------------------------------------------------------


async def _three(rig: FinalRig) -> UUID:
    for contact in (SECOND, THIRD):
        rig.contacts.states[contact] = ContactState(found=True)
    program_id = await rig.program()
    for contact in (CONTACT, SECOND, THIRD):
        await rig.service.enrol(
            TENANT,
            USER,
            program_id=program_id,
            contact_id=contact,
            branch_id=BRANCH if contact != THIRD else None,
        )
    return program_id


async def test_an_audience_is_counted_then_moved_when_the_count_holds() -> None:
    rig = FinalRig()
    program_id = await _three(rig)
    where = EnrolmentFilter(program_id=program_id, branch_id=BRANCH, statuses=("active",))
    seen = await rig.service.audience(TENANT, where)
    assert seen.count == 2 and not seen.too_many
    with pytest.raises(ConflictError, match="now matches 2, not 3"):
        await rig.service.move_audience(
            TENANT, USER, where, to="paused", reason="Machine recall", expected=3
        )
    results = await rig.service.move_audience(
        TENANT, USER, where, to="paused", reason="Machine recall", expected=2
    )
    assert all(r.done for r in results) and len(results) == 2
    paused = await rig.service.audience(TENANT, EnrolmentFilter(statuses=("paused",)))
    assert paused.count == 2
    # A payer filter is asked of coverage.
    rig.coverage.state = PolicyState(in_force=True, payer_id="P9")
    assert (await rig.service.audience(TENANT, EnrolmentFilter(payer_id="P1"))).count == 0
    assert (await rig.service.audience(TENANT, EnrolmentFilter(payer_id="P9"))).count == 3


async def test_a_broadcast_to_an_audience_is_a_draft() -> None:
    rig = FinalRig()
    program_id = await _three(rig)
    where = EnrolmentFilter(program_id=program_id)
    made, contacts = await rig.service.broadcast_audience(
        TENANT,
        USER,
        where,
        name="Holiday hours",
        body="We are closed Friday. Reply STOP to opt out.",
        purpose="care",
        expected=3,
    )
    assert made and contacts == 3
    assert set(rig.broadcasts.drafts[0][1]) == {CONTACT, SECOND, THIRD}


async def test_contacts_with_fitting_orders_are_enrolled() -> None:
    rig = FinalRig()
    rig.contacts.states[SECOND] = ContactState(found=True)
    program_id = await rig.program()
    await rig.service.enrol(TENANT, USER, program_id=program_id, contact_id=CONTACT)
    second_order = uuid4()
    rig.orders.originals[second_order] = OriginalOrder(
        id=second_order, contact_id=SECOND, codes=frozenset({"E0601"})
    )
    rig.candidates.lines = [
        (Candidate(contact_id=CONTACT, order_id=ORDER), "CPAP", "E0601"),
        (Candidate(contact_id=SECOND, order_id=second_order, branch_id=BRANCH), "CPAP", "E0601"),
        (Candidate(contact_id=THIRD, order_id=uuid4()), "WALKER", "E0130"),
    ]
    where = CandidateFilter(order_type="cpap")
    seen = await rig.service.enrol_audience(TENANT, program_id, where)
    assert seen.count == 1 and seen.already == 1
    with pytest.raises(ConflictError):
        await rig.service.enrol_matching(TENANT, USER, program_id, where, expected=2)
    (result,) = await rig.service.enrol_matching(TENANT, USER, program_id, where, expected=1)
    made = await rig.service.enrolment(TENANT, result.done or uuid4())
    assert made.contact_id == SECOND and made.order_id == second_order and made.branch_id == BRANCH


# ---- the contact's own answer by secure link -------------------------------------------------


async def test_the_ask_carries_a_link_and_the_contact_answers_step_by_step() -> None:
    rig = FinalRig()
    await rig.service.save_question_set(TENANT, USER, draft(FITS))
    cycle_id = await rig.asking()
    assert rig.asks.links[0].startswith("https://example.test/p/resupply/")
    assert rig.links.days == [max(7, 3 * 2 + 7 + 2)]
    token = rig.links.token_of(cycle_id)
    page = await rig.service.link_page(TENANT, token)
    assert page.state == "open" and page.cycle is not None and page.questions is not None
    assert page.questions.next is not None and page.questions.next[1].key == "mask_fits"
    with pytest.raises(ValidationError, match="answer the question first"):
        await rig.service.link_confirm(TENANT, token, quantities=(("A7032", 2),))
    set_id = page.questions.next[0].id
    after = await rig.service.link_answer(
        TENANT, token, set_id=set_id, key="mask_fits", value="yes"
    )
    assert after.questions is not None and after.questions.next is None
    answer = after.questions.answers[0]
    assert answer.answered_by == "contact" and answer.reference.startswith("secure link ")
    outcome = await rig.service.link_confirm(TENANT, token, quantities=(("A7032", 2), ("A7038", 0)))
    assert outcome == "confirmed" and rig.orders.made
    cycle = await rig.service.cycle(TENANT, cycle_id)
    assert cycle.confirmed_by == "contact" and cycle.confirmed_reference.startswith("secure link")
    again = await rig.service.link_page(TENANT, token)
    assert again.state == "used" and again.cycle is None
    with pytest.raises(ConflictError):
        await rig.service.link_decline(TENANT, token)


async def test_a_link_says_not_now_or_declines() -> None:
    rig = FinalRig()
    cycle_id = await rig.asking()
    token = rig.links.token_of(cycle_id)
    assert (
        await rig.service.link_not_now(TENANT, token, day=TODAY + timedelta(days=20)) == "not_now"
    )
    cycle = await rig.service.cycle(TENANT, cycle_id)
    assert cycle.status == "not_now" and cycle.next_on == TODAY + timedelta(days=20)

    rig2 = FinalRig()
    cycle2 = await rig2.asking()
    token2 = rig2.links.token_of(cycle2)
    assert await rig2.service.link_decline(TENANT, token2) == "declined"
    assert (await rig2.service.cycle(TENANT, cycle2)).status == "declined"


async def test_a_link_that_no_longer_works_or_a_closed_cycle_says_so() -> None:
    rig = FinalRig()
    cycle_id = await rig.asking()
    token = rig.links.token_of(cycle_id)
    with pytest.raises(NotFoundError):
        await rig.service.link_page(TENANT, "not-a-token-at-all-000000")
    rig.links.expired.add(token)
    assert (await rig.service.link_page(TENANT, token)).state == "expired"
    rig.links.expired.clear()
    await rig.service.cancel(TENANT, cycle_id, by=USER, reason="Called the office")
    closed = await rig.service.link_page(TENANT, token)
    assert closed.state == "answered" and "already answered" in closed.message


def test_a_link_works_until_the_last_ask_has_had_its_time() -> None:
    program = Program(
        id=uuid4(),
        tenant_id=TENANT,
        name="x",
        items=(CUSHION,),
        created_at=NOW,
        updated_at=NOW,
        attempts=10,
        attempt_gap_days=30,
    )
    assert link_days(program) == 90
