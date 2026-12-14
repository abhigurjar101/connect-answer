"""The answer to a "Needs you" item goes back to the module that raised it. Invented data."""

from dataclasses import replace
from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from connect.composition.workqueue.item_responders import NOTE_MODULES, choice_for, responders_for
from connect.modules.workqueue.application.service import WorkQueueService
from connect.modules.workqueue.domain.lists import DEFAULT_LISTS
from connect.modules.workqueue.domain.work import Item
from connect.modules.workqueue.tests.fakes import FixedLists, FixedMembers, MemoryWorkStore
from connect.platform.common.errors import ValidationError

TENANT = UUID("11111111-1111-4111-8111-111111111111")
PERSON = UUID("33333333-3333-4333-8333-333333333333")
AT = datetime(2026, 12, 3, 9, tzinfo=UTC)


def _item(**changes: object) -> Item:
    item = Item(
        id=uuid4(),
        tenant_id=TENANT,
        kind="pick_doctor",
        record_type="intake_case",
        record_id=uuid4(),
        summary="Which doctor?",
        raised_by="intake_reader",
        raised_by_module="intake",
        opened_at=AT,
        details=[["use_found", "Use the doctor found", 0.9, "", []], ["skip", "Skip", 0, "", []]],
        actions=("answer",),
        response="answer",
        answer="use_found",
    )
    return replace(item, **changes)  # type: ignore[arg-type]


def test_an_answer_names_one_of_the_choices() -> None:
    assert choice_for(_item()) == "use_found"
    with pytest.raises(ValidationError):
        choice_for(_item(answer="something_else"))


def test_approve_and_reject_map_to_a_yes_or_no_choice() -> None:
    assert choice_for(_item(response="approve", answer="")) == "use_found"
    assert choice_for(_item(response="reject", answer="no")) == "skip"


def test_every_module_that_raises_items_has_a_responder() -> None:
    found = responders_for(object())  # type: ignore[arg-type]
    for module in NOTE_MODULES:
        assert module in found


async def test_a_module_with_a_responder_gets_a_review_action() -> None:
    store = MemoryWorkStore()
    told: list[Item] = []

    class Told:
        async def item_answered(self, item: Item) -> None:
            told.append(item)

    work = WorkQueueService(
        store,
        FixedLists(DEFAULT_LISTS),
        FixedMembers({PERSON: "admin"}),
        responders={"crm": Told()},
        now=lambda: AT,
    )
    item = _item(raised_by_module="crm", actions=(), response=None, answer="", details={})
    await work.raise_item(item)
    assert store.item_rows[item.id].actions == ("review",)
    done = await work.respond_item(TENANT, PERSON, item.id, "review")
    assert done.item.state == "resolved"
    assert told[0].response == "review"
