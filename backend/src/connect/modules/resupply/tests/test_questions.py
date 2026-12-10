"""Resupply's question sets, answers by a person or by text reply, item bundles, bulk
enrolment and the summary counts, with the records in memory. All names are invented.

- A question set is for some items (or all) and one payer (or all); a cycle asks every
  active set that applies, in order.
- An answer is cleaned by the question's kind; one answer can leave its item out of the
  order, or hold the order until a person has looked and released it.
- No confirmation while a required question has no answer.
- A text reply to the ask: 1 sends (after the questions), 2 waits, 3 needs nothing; any
  other reply goes to a person. A reply to a question records its answer and asks the
  next.
- Items of one bundle share the latest of their dates.
- Bulk enrolment enrols each contact it can and says why for the rest.
"""

from __future__ import annotations

from datetime import date, timedelta
from uuid import UUID, uuid4

import pytest

from connect.modules.resupply.application.ports import ContactState
from connect.modules.resupply.application.service import (
    ANSWER_REVIEW,
    ASK,
    REPLY_UNCLEAR,
    ProgramDraft,
    question_asks,
)
from connect.modules.resupply.domain.cycles import Confirmation
from connect.modules.resupply.domain.due import DueItem, bundled
from connect.modules.resupply.domain.programs import ProgramItem
from connect.modules.resupply.domain.questions import (
    Question,
    QuestionSet,
    ask_reply,
    check_question,
    clean_answer,
    prompt,
)
from connect.modules.resupply.tests.fakes import MemoryQuestionStore
from connect.modules.resupply.tests.test_resupply import (
    CONTACT,
    NOW,
    OTHER,
    TENANT,
    TODAY,
    USER,
    Rig,
)
from connect.platform.common.errors import ValidationError

FITS = Question(
    key="mask_fits",
    text="Does your mask still fit well?",
    kind="yes_no",
    person_on="no",
)
WANT_CUSHION = Question(
    key="want_cushion",
    text="Do you need new cushions?",
    kind="yes_no",
    item_code="A7032",
    skip_on="no",
)


def draft(*questions: Question, codes: tuple[str, ...] = (), payer: str = "") -> QuestionSet:
    return QuestionSet(
        id=uuid4(),
        tenant_id=uuid4(),
        name="Before we send",
        questions=questions,
        created_at=NOW,
        updated_at=NOW,
        codes=codes,
        payer_id=payer,
    )


class QuestionRig(Rig):
    def __init__(self) -> None:
        super().__init__()
        self.questions = MemoryQuestionStore()
        self.service._questions = self.questions  # pyright: ignore[reportPrivateUsage]

    async def asking(self) -> UUID:
        self.delivered("A7032", TODAY - timedelta(days=28))
        self.delivered("A7038", TODAY - timedelta(days=29))
        enrolment_id = await self.enrolled()
        await self.service.run(TENANT)
        (cycle,), _ = await self.service.cycles(TENANT, enrolment_id=enrolment_id)
        return cycle.id


# ---- the rules of a question ---------------------------------------------------------------


def test_an_answer_is_cleaned_by_its_kind() -> None:
    assert clean_answer(FITS, " Yes. ") == "yes"
    assert clean_answer(FITS, "2") == "no"
    with pytest.raises(ValidationError, match="yes or no"):
        clean_answer(FITS, "perhaps")
    size = Question(key="size", text="Which size?", kind="choice", choices=("Small", "Large"))
    assert clean_answer(size, "2") == "Large" and clean_answer(size, "small") == "Small"
    count = Question(key="count", text="How many?", kind="number")
    assert clean_answer(count, "03") == "3"
    with pytest.raises(ValidationError):
        clean_answer(count, "three")
    assert prompt(size) == "Which size? Reply 1 for Small, 2 for Large."


def test_a_question_is_checked() -> None:
    with pytest.raises(ValidationError, match="key"):
        check_question(Question(key="Bad Key", text="x"), ())
    with pytest.raises(ValidationError, match="name the item"):
        check_question(Question(key="a", text="x", skip_on="no"), ())
    with pytest.raises(ValidationError, match="one of the set's items"):
        check_question(Question(key="a", text="x", item_code="A9999", skip_on="no"), ("A7032",))
    with pytest.raises(ValidationError, match="choices"):
        check_question(Question(key="a", text="x", kind="choice", choices=("Only",)), ())


def test_a_reply_to_the_ask_is_one_of_three_numbers() -> None:
    assert [ask_reply(t) for t in ("1", " yes ", "2", "3", "what?")] == [
        "send",
        "send",
        "not_now",
        "none",
        None,
    ]


async def test_a_question_set_is_kept_and_another_organization_sees_nothing() -> None:
    rig = QuestionRig()
    made = await rig.service.save_question_set(TENANT, USER, draft(FITS, codes=("a7032",)))
    assert made.codes == ("A7032",) and made.tenant_id == TENANT
    assert [s.id for s in await rig.service.question_sets(TENANT)] == [made.id]
    assert await rig.service.question_sets(OTHER) == []
    with pytest.raises(ValidationError, match="same key"):
        await rig.service.save_question_set(TENANT, USER, draft(FITS, FITS))
    changed = await rig.service.save_question_set(
        TENANT, USER, draft(FITS, WANT_CUSHION), set_id=made.id
    )
    assert len(changed.questions) == 2 and changed.created_at == made.created_at


# ---- answers on a cycle --------------------------------------------------------------------


async def test_a_set_applies_by_item_and_payer() -> None:
    rig = QuestionRig()
    await rig.service.save_question_set(TENANT, USER, draft(FITS, codes=("A7032",)))
    await rig.service.save_question_set(TENANT, USER, draft(FITS, payer="ANOTHER-PAYER"))
    await rig.service.save_question_set(TENANT, USER, draft(FITS, codes=("E0601",)))
    cycle_id = await rig.asking()
    asked = await rig.service.cycle_questions(TENANT, cycle_id)
    assert len(asked.sets) == 1
    assert asked.next is not None and asked.next[1].key == "mask_fits"


async def test_no_confirmation_until_the_questions_are_answered() -> None:
    rig = QuestionRig()
    found = await rig.service.save_question_set(TENANT, USER, draft(FITS))
    cycle_id = await rig.asking()
    with pytest.raises(ValidationError, match="answer the question first"):
        await rig.service.confirm(
            TENANT, cycle_id, Confirmation("person", (("A7032", 2),)), by=USER
        )
    done = await rig.service.confirm(
        TENANT,
        cycle_id,
        Confirmation("person", (("A7032", 2),), answers=((found.id, "mask_fits", "yes"),)),
        by=USER,
    )
    assert done.status == "ordered"
    asked = await rig.service.cycle_questions(TENANT, cycle_id)
    (answer,) = asked.answers
    assert (answer.answer, answer.effect, answer.by_user) == ("yes", "none", USER)


async def test_an_answer_can_leave_its_item_out() -> None:
    rig = QuestionRig()
    found = await rig.service.save_question_set(TENANT, USER, draft(WANT_CUSHION))
    cycle_id = await rig.asking()
    await rig.service.answer(
        TENANT, cycle_id, set_id=found.id, key="want_cushion", value="no", by="person", by_user=USER
    )
    done = await rig.service.confirm(
        TENANT, cycle_id, Confirmation("person", (("A7032", 2), ("A7038", 2))), by=USER
    )
    (made,) = rig.orders.made
    assert done.status == "ordered" and made.items == (("A7038", 2),)


async def test_a_contacts_answer_that_needs_a_person_holds_the_order_until_released() -> None:
    rig = QuestionRig()
    found = await rig.service.save_question_set(TENANT, USER, draft(FITS))
    cycle_id = await rig.asking()
    first = await rig.service.text_reply(TENANT, cycle_id, asks=ASK, text="1", reference="m1")
    assert first.kind == "question" and first.question == found.questions[0]
    held = await rig.service.text_reply(
        TENANT, cycle_id, asks=question_asks(found.id, "mask_fits"), text="no", reference="m2"
    )
    assert held.kind == "held"
    cycle = await rig.service.cycle(TENANT, cycle_id)
    assert cycle.status == "confirmed" and cycle.order_id is None
    assert "Does your mask still fit well?" in cycle.review_reason
    assert ANSWER_REVIEW in [kind for _, kind, _ in rig.items.raised]
    assert rig.orders.made == []
    summary = await rig.service.summary(TENANT)
    assert (summary.waiting_order, summary.review) == (1, 1)
    released = await rig.service.release(TENANT, cycle_id, by=USER)
    assert released.status == "ordered" and len(rig.orders.made) == 1


async def test_text_replies_wait_decline_or_go_to_a_person() -> None:
    rig = QuestionRig()
    cycle_id = await rig.asking()
    unclear = await rig.service.text_reply(
        TENANT, cycle_id, asks=ASK, text="call me", reference="m1"
    )
    assert unclear.kind == "not_understood"
    assert REPLY_UNCLEAR in [kind for _, kind, _ in rig.items.raised]
    wait = await rig.service.text_reply(TENANT, cycle_id, asks=ASK, text="2", reference="m2")
    assert wait.kind == "not_now"
    closed = await rig.service.text_reply(TENANT, cycle_id, asks=ASK, text="1", reference="m3")
    assert closed.kind == "closed"


async def test_a_text_reply_of_1_with_no_questions_makes_the_order() -> None:
    rig = QuestionRig()
    cycle_id = await rig.asking()
    done = await rig.service.text_reply(TENANT, cycle_id, asks=ASK, text="1", reference="m1")
    assert done.kind == "confirmed" and len(rig.orders.made) == 1
    cycle = await rig.service.cycle(TENANT, cycle_id)
    assert cycle.confirmed_by == "contact" and "m1" in cycle.confirmed_reference


async def test_a_wrong_answer_by_text_asks_the_same_question_again() -> None:
    rig = QuestionRig()
    found = await rig.service.save_question_set(TENANT, USER, draft(FITS))
    cycle_id = await rig.asking()
    again = await rig.service.text_reply(
        TENANT, cycle_id, asks=question_asks(found.id, "mask_fits"), text="hmm", reference="m1"
    )
    assert again.kind == "question" and again.question is not None
    assert again.question.key == "mask_fits"


# ---- bundles, bulk and counts --------------------------------------------------------------


def test_items_of_a_bundle_share_the_latest_date() -> None:
    day = date(2026, 12, 1)

    def item(code: str, due: date | None, bundle: str) -> DueItem:
        return DueItem(
            code=code,
            label=code,
            last_delivered=None,
            every_days=30,
            eligible_on=due,
            due_on=due,
            quantity=1,
            max_quantity=1,
            payer_rule=False,
            bundle=bundle,
        )

    found = bundled(
        [
            item("A", day, "humid"),
            item("B", day + timedelta(days=10), "humid"),
            item("C", day, ""),
            item("D", None, "humid"),
        ]
    )
    assert [i.due_on for i in found] == [day + timedelta(days=10)] * 2 + [day, None]


async def test_a_bundle_needs_two_items() -> None:
    rig = QuestionRig()
    lone = ProgramItem(
        code="A7032", label="Cushion", every_days=30, quantity=1, max_quantity=1, bundle="Mask"
    )
    with pytest.raises(ValidationError, match="bundle"):
        await rig.service.add_program(TENANT, USER, ProgramDraft("Lone", (lone,)))


async def test_bulk_enrolment_enrols_who_it_can_and_says_why_for_the_rest() -> None:
    rig = QuestionRig()
    program_id = await rig.program()
    merged = uuid4()
    rig.contacts.states[merged] = ContactState(found=True, merged=True)
    stranger = uuid4()
    results = await rig.service.enrol_many(
        TENANT, USER, program_id=program_id, contact_ids=[CONTACT, merged, stranger, CONTACT]
    )
    assert [r.target for r in results] == [CONTACT, merged, stranger]
    enrolled = results[0].done
    assert enrolled is not None and results[1].problem and results[2].problem
    again = await rig.service.enrol_many(TENANT, USER, program_id=program_id, contact_ids=[CONTACT])
    assert again[0].done is None and again[0].problem
    paused = await rig.service.move_many(
        TENANT, USER, enrolment_ids=[enrolled, uuid4()], to="paused", reason="travelling"
    )
    assert paused[0].done is not None and paused[1].problem
    summary = await rig.service.summary(TENANT)
    assert summary.enrolments == {"paused": 1}
    with pytest.raises(ValidationError):
        await rig.service.enrol_many(TENANT, USER, program_id=program_id, contact_ids=[])
